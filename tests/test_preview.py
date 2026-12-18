"""Pre-send preview: inspect/edit before the first model call.

The stub client counts calls and captures frame pixels + prompt at
call time, proving: preview creation and cancel make zero model
calls, confirm applies the edited boxes/text, and a bad confirm
payload is a 400 before any call with the preview kept alive.
"""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from PIL import Image

from rec2sop import web
from rec2sop.pipeline import generate_from_prepared, prepare_send

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo.mp4"


class _StubClient:
    calls = 0
    prompts: list = []
    seen_top: list = []
    seen_bottom: list = []
    usage = {}

    def __init__(self, lang="zh"):
        pass

    def chat_with_images(self, paths, prompt, max_tokens=3000):
        type(self).calls += 1
        type(self).prompts.append(prompt)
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
class TestPreviewFlow(unittest.TestCase):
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
        _StubClient.prompts = []
        _StubClient.seen_top = []
        _StubClient.seen_bottom = []

    def _req(self, method, path, body=None, ctype=None, csrf=True):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=body,
            method=method)
        if csrf:
            req.add_header("X-Rec2SOP-Request", "1")
            req.add_header("Origin", f"http://127.0.0.1:{self.port}")
        if ctype:
            req.add_header("Content-Type", ctype)
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def _demo_preview(self, extra=""):
        status, body = self._req(
            "POST", "/api/demo/preview?lang=zh" + extra, body=b"")
        self.assertEqual(status, 200, body[:300])
        return json.loads(body)

    def test_preview_then_cancel_zero_model_calls(self):
        data = self._demo_preview("&pre_redact_top=0.08")
        self.assertEqual(data["model_calls"], 0)
        self.assertEqual(_StubClient.calls, 0)
        self.assertTrue(data["frames"])
        self.assertEqual(len(data["boxes"]), 1)
        pid = data["preview_id"]
        # frame image is served for the preview UI
        status, body = self._req("GET", data["frames"][0]["url"])
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith(b"\xff\xd8"))  # JPEG
        with web._jobs_lock:
            work = web._previews[pid]["dir"]
        self.assertTrue(work.is_dir())
        status, body = self._req("DELETE", f"/api/previews/{pid}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["model_calls"], 0)
        self.assertEqual(_StubClient.calls, 0)
        self.assertFalse(work.exists())  # recording + frames removed
        # confirm after cancel is a 404, still zero calls
        status, _ = self._req(
            "POST", f"/api/previews/{pid}/confirm",
            body=b'{"boxes": []}', ctype="application/json")
        self.assertEqual(status, 404)
        self.assertEqual(_StubClient.calls, 0)

    def test_confirm_applies_edited_boxes(self):
        data = self._demo_preview()
        pid = data["preview_id"]
        self.assertEqual(_StubClient.calls, 0)
        payload = {"boxes": [{"x": 0, "y": 0, "w": 1, "h": 0.08},
                             {"x": 0, "y": 0.9, "w": 1, "h": 0.1}],
                   "cue_texts": [c["text"] for c in data["cues"]]}
        status, body = self._req(
            "POST", f"/api/previews/{pid}/confirm",
            body=json.dumps(payload).encode(),
            ctype="application/json")
        self.assertEqual(status, 200, body[:300])
        job = json.loads(body)
        self.assertTrue(job["steps"])
        self.assertEqual(_StubClient.calls, 1)
        # the model saw the edited masking, top and bottom
        self.assertTrue(_StubClient.seen_top)
        self.assertTrue(all(px == (0, 0, 0)
                            for px in _StubClient.seen_top))
        self.assertTrue(all(px == (0, 0, 0)
                            for px in _StubClient.seen_bottom))
        self.assertEqual(len(job["pre_redaction"]["boxes"]), 2)
        # preview consumed
        status, _ = self._req("GET", f"/api/previews/{pid}")
        self.assertEqual(status, 404)

    def test_bad_confirm_400_zero_calls_preview_kept(self):
        data = self._demo_preview()
        pid = data["preview_id"]
        for payload in ({"boxes": [{"x": 2, "y": 0, "w": 1, "h": 1}]},
                        {"boxes": "nope"},
                        {"boxes": [], "cue_texts": ["x"] * 999}):
            status, body = self._req(
                "POST", f"/api/previews/{pid}/confirm",
                body=json.dumps(payload).encode(),
                ctype="application/json")
            self.assertEqual(status, 400, body[:200])
            self.assertEqual(_StubClient.calls, 0)
            # canary: no absolute paths / media filenames in errors
            self.assertNotIn(b"/tmp/", body)
            self.assertNotIn(b"input.mp4", body)
        status, _ = self._req("GET", f"/api/previews/{pid}")
        self.assertEqual(status, 200)  # still alive for correction
        status, _ = self._req("DELETE", f"/api/previews/{pid}")
        self.assertEqual(status, 200)
        self.assertEqual(_StubClient.calls, 0)

    def test_csrf_guard_covers_preview_endpoints(self):
        status, _ = self._req("POST", "/api/demo/preview?lang=zh",
                              body=b"", csrf=False)
        self.assertEqual(status, 403)
        data = self._demo_preview()
        pid = data["preview_id"]
        status, _ = self._req("POST", f"/api/previews/{pid}/confirm",
                              body=b'{"boxes": []}',
                              ctype="application/json", csrf=False)
        self.assertEqual(status, 403)
        status, _ = self._req("DELETE", f"/api/previews/{pid}",
                              csrf=False)
        self.assertEqual(status, 403)
        self.assertEqual(_StubClient.calls, 0)
        status, _ = self._req("DELETE", f"/api/previews/{pid}")
        self.assertEqual(status, 200)

    def test_preview_payload_has_no_paths_or_filenames(self):
        status, body = self._req(
            "POST", "/api/preview?filename=secret-recording.mp4"
                    "&mock=1&lang=zh",
            body=DEMO.read_bytes())
        self.assertEqual(status, 200, body[:300])
        self.assertNotIn(b"/tmp/", body)
        self.assertNotIn(b"secret-recording", body)
        self.assertNotIn(b"input.mp4", body)
        pid = json.loads(body)["preview_id"]
        self._req("DELETE", f"/api/previews/{pid}")
        self.assertEqual(_StubClient.calls, 0)

    def test_ui_has_preview_controls(self):
        html = web.INDEX_HTML
        self.assertIn('id="preview-on" checked', html)
        self.assertIn("renderPreview", html)
        self.assertIn("pv-confirm", html)
        self.assertIn("pv-cancel", html)
        self.assertIn("/api/demo/preview", html)
        self.assertIn("/api/preview?", html)


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestPreviewTextEditing(unittest.TestCase):
    def test_masked_cues_shown_and_edits_reach_prompt(self):
        with tempfile.TemporaryDirectory() as d:
            td = Path(d)
            srt = td / "rec.srt"
            srt.write_text(
                "1\n00:00:00,500 --> 00:00:02,000\n"
                "登录账号 alice@example.com 然后点保存\n\n"
                "2\n00:00:02,500 --> 00:00:04,000\n"
                "密码是 hunter2secret 输入后确认\n",
                encoding="utf-8")
            prepared = prepare_send(DEMO, td / "work",
                                    subtitles=srt, lang="zh")
            texts = [c.text for c in prepared["cues"]]
            self.assertTrue(any("[email]" in t for t in texts), texts)
            self.assertFalse(any("alice@example.com" in t
                                 for t in texts))
            self.assertGreater(prepared["text_redaction"]["total"], 0)
            stub = _StubClient()
            _StubClient.calls = 0
            _StubClient.prompts = []
            edited = ["改过的字幕：点保存按钮"] + texts[1:]
            gen = generate_from_prepared(
                prepared, td / "work", client=stub, lang="zh",
                cue_texts=edited)
            self.assertTrue(gen["steps"])
            prompt = _StubClient.prompts[-1]
            self.assertIn("改过的字幕", prompt)
            self.assertNotIn("alice@example.com", prompt)
            self.assertNotIn("hunter2secret", prompt)


if __name__ == "__main__":
    unittest.main()


def tearDownModule():
    # Web jobs live in %TEMP%/rec2sop-job-*; without this the suite
    # leaves dozens of job dirs behind (78 observed in /tmp).
    from rec2sop import web
    web.cleanup_all_jobs()
