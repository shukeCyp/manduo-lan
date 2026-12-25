"""离线端到端测试。所有请求均发往临时回环服务器。"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
MODEL = "eleven_v4_exp_baseref_pi"
PNG = b"\x89PNG\r\n\x1a\nfixture"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def handle_request(self):
        url = urlsplit(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.calls.append((self.command, url.path, parse_qs(url.query), body))
        routes = {
            "/api/voices": {"voices": [{"name": "Voice A", "voice_id": "test-voice"}]},
            "/api/models": {
                "default_model": MODEL,
                "models": [{"id": MODEL, "name": "V4"}],
                "languages": [{"code": "", "label": "自动"}],
                "output_formats": [{"id": "mp3_44100_128", "label": "MP3"}],
            },
            "/v1/pool": {
                "nodes": [
                    {"gpu": "T4", "kinds": ["blender"], "busy": False},
                    {"gpu": "LOCAL", "kinds": ["blender"], "busy": False},
                ],
                "queue": 0,
            },
            "/v1/check": {"ok": True, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()},
            "/v1/jobs": {"id": "job-1"} if body else [{"id": "job-1"}],
            "/v1/jobs/job-1": {"status": "succeeded", "assigned_gpu": "T4", "result_bytes": len(PNG)},
        }
        if url.path == "/api/tts":
            content, kind = b"ID3fixture", "audio/mpeg"
        elif url.path == "/v1/jobs/job-1/result":
            content, kind = self.server.png, "image/png"
        elif url.path in routes:
            content, kind = json.dumps(routes[url.path]).encode(), "application/json"
        else:
            self.send_error(404)
            return
        self.send_response(202 if body and url.path == "/v1/jobs" else 200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    do_GET = do_POST = do_DELETE = handle_request


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.calls = []
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.script = self.home / "codex/skills/manduo-lan/scripts/manduo.py"
        self.config = self.home / ".config/manduo-lan/config.json"
        self.server.png = PNG
        self.call(
            "--tts-url",
            self.url + "/docs",
            "--farm-url",
            self.url,
            install=True,
            stdin="1\n1\n\n\n0.42\n0.65\n",
        )
        self.server.calls.clear()
        (self.home / "测试.blend").write_bytes(b"BLENDER-test")

    def call(self, *args, install=False, stdin="", fail=False):
        env = dict(
            os.environ,
            HOME=str(self.home),
            USERPROFILE=str(self.home),
            CODEX_HOME=str(self.home / "codex"),
            HTTP_PROXY="http://127.0.0.1:1",
        )
        cmd = [sys.executable, "-X", "utf8", str(ROOT / "install.py" if install else self.script), *args]
        result = subprocess.run(
            cmd,
            check=False,
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            cwd=self.home,
            env=env,
            timeout=10,
        )
        self.assertEqual(result.returncode != 0, fail, result.stdout + result.stderr)
        return result.stdout

    def test_wizard_and_voice(self):
        original = self.config.read_bytes()
        self.assertEqual(json.loads(original)["tts"]["voice_id"], "test-voice")
        self.call("tts", "--text", "中文", "--stability", "0.33", "-o", "a.mp3")
        self.assertEqual((self.home / "a.mp3").read_bytes(), b"ID3fixture")
        self.assertEqual(
            json.loads(self.server.calls[-1][-1]),
            {
                "text": "中文",
                "voice_id": "test-voice",
                "model_id": MODEL,
                "output_format": "mp3_44100_128",
                "stability": 0.33,
                "similarity_boost": 0.65,
                "endpoint_mode": "auto",
                "response_format": "audio",
            },
        )
        self.assertEqual(original, self.config.read_bytes())
        self.call("tts", "--text", "中文", "-o", "a.mp3", fail=True)
        self.call("tts", "--text", "中文", "--speed", "1.1", "-o", "b.mp3", fail=True)
        self.assertEqual(len(self.server.calls), 1)

    def test_render(self):
        self.call(
            "render",
            "测试.blend",
            "--width",
            "640",
            "--height",
            "480",
            "--denoise",
            "--no-transparent",
            "-o",
            "render.png",
        )
        self.assertEqual((self.home / "render.png").read_bytes(), PNG)
        _, path, params, body = self.server.calls[1]
        self.assertEqual((path, body), ("/v1/jobs", b"BLENDER-test"))
        self.assertEqual(params["name"], ["测试.blend"])
        self.assertEqual(params["transparent"], ["false"])
        self.assertEqual(params["denoise"], ["true"])
        self.assertEqual(json.loads(self.call("jobs")), [{"id": "job-1"}])

    def test_recovery(self):
        self.call("render", "测试.blend", "--no-wait")
        self.server.png = PNG[:-1]
        self.call("result", "job-1", "-o", "a.png", fail=True)
        self.assertFalse((self.home / "a.png").exists())
        self.server.png = PNG
        self.call("result", "job-1", "-o", "a.png")
        self.assertEqual(sum(c[0] == "POST" for c in self.server.calls), 1)

    def test_validation(self):
        self.call("render", "测试.blend", "--width", "22", "--no-wait", fail=True)
        self.call("render", "测试.blend", "--engine", "eevee", "--denoise", "--no-wait", fail=True)
        self.call("models", "--tts-url", "http://203.0.113.1", fail=True)
        self.call("tts", "--text", "test", "--dry-run", "-o", "x.mp3")
        self.assertFalse(self.server.calls)
        self.call("render", "测试.blend", "--gpu", "L4", "--no-wait", fail=True)
        self.assertEqual([c[0] for c in self.server.calls], ["GET"])

    def test_ask_urls_override(self):
        self.call(
            "--ask-urls",
            "--tts-url",
            self.url,
            "--farm-url",
            self.url,
            install=True,
            stdin=f"{self.url}/docs\n{self.url}\n1\n1\n\n\n0.5\n0.75\n",
        )
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(cfg["tts"]["url"], self.url)
        self.assertEqual(cfg["render"]["url"], self.url)

    def test_local_gpu_and_default_model(self):
        self.call("render", "测试.blend", "--gpu", "LOCAL", "-o", "local.png")
        self.assertEqual((self.home / "local.png").read_bytes(), PNG)
        self.config.unlink()
        self.call(
            "--non-interactive",
            "--tts-url",
            self.url,
            "--farm-url",
            self.url,
            "--voice",
            "Voice A",
            install=True,
        )
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(cfg["tts"]["model_id"], MODEL)
        self.assertEqual(cfg["tts"]["voice_id"], "test-voice")


if __name__ == "__main__":
    unittest.main()
