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
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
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
            "/v1/pool": {
                "nodes": [
                    {"gpu": "LOCAL", "kinds": ["blender"], "busy": False},
                    {"gpu": "LOCAL", "kinds": ["blender"], "busy": True},
                ],
                "queue": 0,
            },
            "/v1/check": {"ok": True, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()},
            "/v1/jobs": {"id": "job-1"} if body else [{"id": "job-1"}],
            "/v1/jobs/job-1": {
                "status": "succeeded",
                "assigned_gpu": "LOCAL",
                "result_bytes": len(self.server.zip_data),
            },
        }
        if url.path == "/v1/jobs/job-1/result":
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
        self.server.calls.clear()
        self.call("--farm-url", self.url, install=True)
        self.install_calls = self.server.calls.copy()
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

    def test_render_only_install(self):
        self.assertEqual(
            json.loads(self.config.read_bytes()),
            {"render": {"url": self.url, "engine": "cycles", "samples": 32}},
        )
        self.assertEqual(
            self.install_calls,
            [("GET", "/v1/pool", {}, b""), ("POST", "/v1/check", {}, b"render-farm-probe-v1")],
        )

    def test_install_help_has_no_side_effects(self):
        self.script.unlink()
        original = self.config.read_bytes()
        help_text = self.call("--help", install=True)
        self.assertIn("--farm-url", help_text)
        self.assertFalse(self.script.exists())
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse(self.server.calls)

    def test_install_environment(self):
        self.call("setup", "--farm-url", "http://127.0.0.1:1")
        with patch.dict(os.environ, MANDUO_FARM_URL=self.url, MANDUO_TTS_URL=self.url):
            self.call(install=True)
        self.assertEqual(self.server.calls, self.install_calls)
        with patch.dict(os.environ, MANDUO_FARM_URL="http://127.0.0.1:1"):
            self.call(f"--farm-url={self.url}", install=True)
        self.assertEqual(json.loads(self.config.read_bytes())["render"]["url"], self.url)

    def test_legacy_config(self):
        render = {"url": self.url, "engine": "eevee", "samples": 24}
        original = json.dumps({"tts": {"url": self.url}, "render": render}).encode()
        self.config.write_bytes(original)
        report = json.loads(self.call("doctor"))
        self.assertEqual(set(report), {"render"})
        self.assertTrue(report["render"]["ok"])
        self.assertEqual(report["render"]["probe_bytes"], 20)
        self.assertEqual(self.server.calls, self.install_calls)
        self.assertEqual(self.config.read_bytes(), original)

        self.server.calls.clear()
        self.call("setup", "--non-interactive")
        self.assertEqual(json.loads(self.config.read_bytes()), {"render": render})
        self.assertFalse(self.server.calls)

    def test_removed_commands(self):
        for command in ("tts", "voices", "models"):
            with self.subTest(command=command):
                self.call(command, "--help", fail=True)
        self.call("setup", "--tts-url", self.url, fail=True)
        self.assertFalse(self.server.calls)

    def test_no_config_preview_and_setup(self):
        self.config.unlink()
        preview = json.loads(self.call("render", "测试.blend", "--dry-run"))
        self.assertFalse(self.config.exists())
        self.call("setup")
        config = json.loads(self.config.read_bytes())
        self.assertEqual(set(config), {"render"})
        self.assertEqual(config["render"]["engine"], preview["params"]["engine"])
        self.assertEqual(config["render"]["samples"], preview["params"]["samples"])
        self.assertTrue(config["render"]["url"])
        self.assertFalse(self.server.calls)

    def test_pool_and_cancel(self):
        self.assertEqual(len(json.loads(self.call("pool"))["nodes"]), 2)
        self.call("cancel", "job-1")
        self.assertEqual(
            self.server.calls,
            [("GET", "/v1/pool", {}, b""), ("DELETE", "/v1/jobs/job-1", {}, b"")],
        )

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
        self.call(
            "render", "测试.blend", "--frame", "1", "--frame-end", "10", "--frame-step", "2", "--no-wait"
        )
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
        self.call("setup", "--farm-url", "http://203.0.113.1", fail=True)
        self.call("render", "测试.blend", "--gpu", "L4", "--no-wait", fail=True)
        self.call("render", "测试.blend", "--gpu", "LOCAL", "--no-wait", fail=True)
        self.assertFalse(self.server.calls)

    def test_ask_urls_override(self):
        self.call(
            "--ask-urls",
            "--farm-url",
            "http://127.0.0.1:1",
            install=True,
            stdin=f"{self.url}/docs\n",
        )
        cfg = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(cfg["render"]["url"], self.url)

    def test_coordinator_managed_dispatch(self):
        self.call("render", "测试.blend", "-o", "local.zip")
        self.assertEqual((self.home / "local.zip").read_bytes(), ZIP)
        _, _, params, _ = self.server.calls[1]
        self.assertNotIn("gpu", params)


if __name__ == "__main__":
    unittest.main()
