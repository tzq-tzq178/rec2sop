"""Web pre-send redaction parity: masked before OCR/model, not export.

The stub client captures frame pixels at call time (the moment a real
model would receive them), proving the web upload path reuses the
CLI pre-redact pipeline instead of only masking at export.
"""
import io
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from PIL import Image

from rec2sop import web

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo.mp4"


class TestParseParams(unittest.TestCase):
    def test_top_plus_repeatable_and_semicolon(self):
        boxes = web._parse_pre_redact_params({
            "pre_redact_top": ["0.08"],
            "pre_redact": ["0.8,0,0.2,0.1", "0,0.9,1,0.1;0,0,0.1,1"]})
        self.assertEqual(len(boxes), 4)
        self.assertEqual(boxes[0], {"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.08})

    def test_none_is_empty(self):
        self.assertEqual(web._parse_pre_redact_params({}), [])
        self.assertEqual(
            web._parse_pre_redact_params({"pre_redact_top": ["0"]}), [])

    def test_bad_params_rejected(self):
        for qs in ({"pre_redact_top": ["abc"]},
                   {"pre_redact_top": ["0.9"]},
                   {"pre_redact_top": ["nan"]},
                   {"pre_redact_top": ["-0.1"]},
                   {"pre_redact": ["1,2,3"]},
                   {"pre_redact": ["-0.1,0,0.5,0.5"]},
                   {"pre_redact": ["0,0,0,0.5"]},
                   {"pre_redact": [""]},
                   {"pre_redact": ["0,0,0.1,0.1"] * 21},
                   {"pre_redact_top": ["0.08"],
                    "pre_redact": ["0,0,0.1,0.1"] * 20}):
            with self.assertRaises(ValueError, msg=str(qs)):
                web._parse_pre_redact_params(qs)

    def test_error_names_web_param_not_cli_flag(self):
        with self.assertRaises(ValueError) as ctx:
            web._parse_pre_redact_params({"pre_redact": ["x"]})
        self.assertIn("pre_redact", str(ctx.exception))
        self.assertNotIn("--pre-redact", str(ctx.exception))


class _StubClient:
    """Stands in for the model; records pixels seen at call time."""
    calls = 0
    seen_top: list = []
    seen_bottom: list = []
    usage = {}

    def __init__(self, lang="zh"):
        pass

    def chat_with_images(self, paths, prompt, max_tokens=3000):
        type(self).calls += 1
        for path in paths:
            with Image.open(path) as img:
                rgb = img.convert("RGB")
                w, h = rgb.size
                type(self).seen_top.append(
                    rgb.getpixel((w // 2, max(0, int(h * 0.02)))))
                type(self).seen_bottom.append(
                    rgb.getpixel((w // 2, min(h - 1, int(h * 0.98)))))
        return json.dumps([{"title": "操作", "detail": "明确操作",
                            "frame_index": 1, "click": None}])


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestWebPreRedactFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever,
                         daemon=True).start()
        cls.real_mock = web.MockVisionClient
        web.MockVisionClient = _StubClient

    @classmethod
    def tearDownClass(cls):
        web.MockVisionClient = cls.real_mock
        cls.httpd.shutdown()

    def setUp(self):
        _StubClient.calls = 0
        _StubClient.seen_top = []
        _StubClient.seen_bottom = []

    def _req(self, method, path, body=None, ctype=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=body,
            method=method)
        req.add_header("X-Rec2SOP-Request", "1")
        req.add_header("Origin", f"http://127.0.0.1:{self.port}")
        if ctype:
            req.add_header("Content-Type", ctype)
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, resp.read()

    def test_stub_sees_masked_frames_and_export_inherits(self):
        status, body = self._req(
            "POST",
            "/api/jobs?filename=demo.mp4&mock=1&lang=zh"
            "&pre_redact_top=0.08&pre_redact=0,0.9,1,0.1",
            body=DEMO.read_bytes())
        self.assertEqual(status, 200)
        job = json.loads(body)
        # Masked at model-call time, top and bottom regions alike.
        self.assertGreaterEqual(_StubClient.calls, 1)
        self.assertTrue(_StubClient.seen_top)
        for px in _StubClient.seen_top + _StubClient.seen_bottom:
            self.assertLess(sum(px), 60, px)
        # Recorded on the job, frames masked = all keyframes.
        pre = job["pre_redaction"]
        self.assertEqual(len(pre["boxes"]), 2)
        self.assertEqual(pre["frames_masked"], len(job["frames"]))
        # Steps/frames served afterwards inherit the masking (the
        # frame file itself was painted, not an export overlay).
        _, img = self._req("GET", job["frames"][0]["url"])
        with Image.open(io.BytesIO(img)) as frame:
            w, h = frame.size
            px = frame.convert("RGB").getpixel((w // 2, int(h * 0.02)))
        self.assertLess(sum(px), 60, px)
        # Export still works off the masked frames.
        status, data = self._req(
            "POST", f"/api/jobs/{job['job_id']}/export",
            body=json.dumps({"format": "html",
                             "steps": job["steps"]}).encode(),
            ctype="application/json")
        self.assertEqual(status, 200)
        self.assertTrue(data.startswith(b"<!DOCTYPE"))

    def test_bad_params_400_before_model_call(self):
        for qs in ("pre_redact=1,2,3", "pre_redact_top=0.9",
                   "pre_redact_top=abc", "pre_redact=-0.1,0,0.5,0.5"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._req(
                    "POST",
                    f"/api/jobs?filename=demo.mp4&mock=1&{qs}",
                    body=DEMO.read_bytes())
            self.assertEqual(ctx.exception.code, 400, qs)
        self.assertEqual(_StubClient.calls, 0)

    def test_mock_flow_without_params_unchanged(self):
        status, body = self._req(
            "POST", "/api/jobs?filename=demo.mp4&mock=1&lang=zh",
            body=DEMO.read_bytes())
        self.assertEqual(status, 200)
        job = json.loads(body)
        self.assertEqual(job["pre_redaction"],
                         {"boxes": [], "frames_masked": 0})
        self.assertTrue(job["steps"])

    def test_demo_endpoint_accepts_pre_redact(self):
        status, body = self._req(
            "POST", "/api/demo?lang=zh&pre_redact_top=0.08", body=b"")
        self.assertEqual(status, 200)
        job = json.loads(body)
        self.assertEqual(len(job["pre_redaction"]["boxes"]), 1)
        for px in _StubClient.seen_top:
            self.assertLess(sum(px), 60, px)


class TestUiCopy(unittest.TestCase):
    def test_two_kinds_of_redaction_distinguished(self):
        html = web.INDEX_HTML
        self.assertIn("发送前打码", html)
        self.assertIn("OCR/模型调用前涂黑", html)
        self.assertIn("导出打码只在导出时生效", html)
        self.assertIn("pre_redact_top", html)
        self.assertIn("pre_redact", html)


if __name__ == "__main__":
    unittest.main()


def tearDownModule():
    # Web jobs live in %TEMP%/rec2sop-job-*; without this the suite
    # leaves dozens of job dirs behind (78 observed in /tmp).
    from rec2sop import web
    web.cleanup_all_jobs()
