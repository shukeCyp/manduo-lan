"""离线端到端测试。所有请求均发往临时回环服务器。"""

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
MODEL = "eleven_v4_exp_baseref_pi"
PNG = b"\x89PNG\r\n\x1a\nfixture"


def make_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("0001.png", PNG)
        zf.writestr("0002.png", PNG + b"2")
    return buf.getvalue()


ZIP = make_zip()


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
                    {"gpu": "LOCAL", "kinds": ["blender"], "busy": False},
                    {"gpu": "LOCAL", "kinds": ["blender"], "busy": True},
                ],
                "queue": 0,
            },
            "/v1/check": {"ok": True, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()},
            "/v1/jobs": {"id": "job-1"} if body else [{"id": "job-1"}],
            "/v1/jobs/job-1": {"status": "succeeded", "assigned_gpu": "LOCAL", "result_bytes": len(self.server.zip_data)},
        }
        if url.path == "/api/tts":
            content, kind = b"ID3fixture", "audio/mpeg"
        elif url.path == "/v1/jobs/job-1/result":
            content, kind = self.server.zip_data, "application/octet-stream"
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
        self.server.zip_data = ZIP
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
        # Even if legacy config.json still has "frame": 1, default render submits whole-scene all_frames=true.
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        cfg["render"]["frame"] = 1
        self.config.write_text(json.dumps(cfg), encoding="utf-8")

        out_dir = self.home / "frames"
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
            "render.zip",
            "--extract-dir",
            str(out_dir),
        )
        self.assertEqual((self.home / "render.zip").read_bytes(), ZIP)
        self.assertEqual((out_dir / "0001.png").read_bytes(), PNG)
        self.assertEqual((out_dir / "0002.png").read_bytes(), PNG + b"2")
        _, path, params, body = self.server.calls[1]
        self.assertEqual((path, body), ("/v1/jobs", b"BLENDER-test"))
        self.assertEqual(params["name"], ["测试.blend"])
        self.assertEqual(params["all_frames"], ["true"])
        self.assertNotIn("frame", params)
        self.assertEqual(params["transparent"], ["false"])
        self.assertEqual(params["denoise"], ["true"])
        self.assertEqual(json.loads(self.call("jobs")), [{"id": "job-1"}])

        # Frame-range rendering requires both --frame and --frame-end
        self.call("render", "测试.blend", "--frame", "1", "--frame-end", "10", "--frame-step", "2", "--no-wait")
        _, _, range_params, _ = self.server.calls[-1]
        self.assertEqual(range_params["frame"], ["1"])
        self.assertEqual(range_params["frame_end"], ["10"])
        self.assertEqual(range_params["frame_step"], ["2"])
        self.assertNotIn("all_frames", range_params)

    def test_one_scene_one_upload(self):
        # A project can contain a master timeline and several exported shot files.
        for n in range(8):
            (self.home / f"shot-{n}.blend").write_bytes(b"unused")
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        cfg["render"].update(camera="Old", frame=5, frame_end=9, frame_step=2, gpu="L4", samples=8)
        self.config.write_text(json.dumps(cfg), encoding="utf-8")
        args = ["render", "测试.blend", "--width", "1920", "--height", "1080"]
        preview = json.loads(self.call(*args, "--dry-run"))
        self.assertFalse(self.server.calls)
        self.assertEqual(preview["jobs"], 1)
        self.assertEqual(
            preview["params"],
            {
                "engine": "cycles",
                "samples": 8,
                "width": 1920,
                "height": 1080,
                "all_frames": "true",
                "name": "测试.blend",
            },
        )
        job = json.loads(self.call(*args, "--no-wait"))
        self.call("status", job["id"])
        self.call("result", job["id"], "-o", "scene.zip", "--extract-dir", "sequence")
        self.assertEqual((self.home / "scene.zip").read_bytes(), ZIP)
        posts = [c for c in self.server.calls if c[0] == "POST"]
        expected = {k: [str(v)] for k, v in preview["params"].items()}
        self.assertEqual(posts, [("POST", "/v1/jobs", expected, b"BLENDER-test")])

    def test_explicit_camera_and_range(self):
        self.call(
            "render", "测试.blend", "--camera", "CloseUp", "--frame", "191", "--frame-end", "194", "--no-wait"
        )
        posts = [c for c in self.server.calls if c[0] == "POST"]
        self.assertEqual(len(posts), 1)
        params = posts[0][2]
        self.assertEqual(params["camera"], ["CloseUp"])
        self.assertEqual(params["frame"], ["191"])
        self.assertEqual(params["frame_end"], ["194"])
        self.assertNotIn("all_frames", params)

    def test_no_effective_single_frame(self):
        args = ["render", "测试.blend", "--frame", "10", "--frame-end"]
        self.call(*args, "10", "--no-wait", fail=True)
        self.call(*args, "11", "--frame-step", "2", "--no-wait", fail=True)
        self.call(*args, "10", "--dry-run", fail=True)
        self.assertFalse(self.server.calls)

    def test_recovery(self):
        self.call("render", "测试.blend", "--no-wait")
        self.server.zip_data = b"not-a-zip"
        self.call("result", "job-1", "-o", "a.zip", fail=True)
        self.assertFalse((self.home / "a.zip").exists())
        self.server.zip_data = ZIP
        self.call("result", "job-1", "-o", "a.zip")
        self.assertEqual(sum(c[0] == "POST" for c in self.server.calls), 1)

    def test_validation(self):
        # Single-frame submission and .png output are rejected before calling server
        self.call("render", "测试.blend", "--frame", "3", "--no-wait", fail=True)
        self.call("render", "测试.blend", "--frame-end", "10", "--no-wait", fail=True)
        self.call("render", "测试.blend", "--frame", "10", "--frame-end", "5", "--no-wait", fail=True)
        self.call("render", "测试.blend", "-o", "single.png", fail=True)
        self.call("render", "测试.blend", "--width", "22", "--no-wait", fail=True)
        self.call("render", "测试.blend", "--engine", "eevee", "--denoise", "--no-wait", fail=True)
        self.call("models", "--tts-url", "http://203.0.113.1", fail=True)
        self.call("tts", "--text", "test", "--dry-run", "-o", "x.mp3")
        self.assertFalse(self.server.calls)
        self.call("render", "测试.blend", "--gpu", "L4", "--no-wait", fail=True)
        self.call("render", "测试.blend", "--gpu", "LOCAL", "--no-wait", fail=True)
        self.assertFalse(self.server.calls)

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

    def test_coordinator_managed_dispatch_and_default_model(self):
        self.call("render", "测试.blend", "-o", "local.zip")
        self.assertEqual((self.home / "local.zip").read_bytes(), ZIP)
        _, _, params, _ = self.server.calls[1]
        self.assertNotIn("gpu", params)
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
