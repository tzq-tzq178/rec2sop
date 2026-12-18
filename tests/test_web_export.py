"""Stage 2 tests: exporters, redaction, web API. unittest + pytest."""
import io
import json
import threading
import unittest
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile

from PIL import Image

from rec2sop.export import (export_html, export_markdown_zip, export_pdf,
                            redact_image)
from rec2sop import web

ROOT = Path(__file__).resolve().parent.parent


def _frames(td: str, n: int = 3) -> list[Path]:
    paths = []
    for i in range(n):
        p = Path(td) / f"frame_{i + 1}.jpg"
        img = Image.new("RGB", (640, 400), (240, 240, 240))
        # a "secret" black bar + text-like stripes in the top-left
        for x in range(20, 300, 8):
            for y in range(20, 60):
                img.putpixel((x, y), (0, 0, 0))
        img.save(p)
        paths.append(p)
    return paths


STEPS = [
    {"title": "打开设置", "detail": "点击右上角齿轮图标。", "frame_index": 1,
     "timestamp": 0.0,
     "redactions": [{"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.2}]},
    {"title": "Save <b>now</b>", "detail": "Click & confirm.", "frame_index": 2,
     "timestamp": 5.0},
]


class TestRedaction(unittest.TestCase):
    def test_redact_changes_region_only(self):
        img = Image.new("RGB", (200, 100), (255, 255, 255))
        for x in range(0, 100, 4):
            for y in range(0, 50):
                img.putpixel((x, y), (0, 0, 0))
        out = redact_image(img, [{"x": 0, "y": 0, "w": 0.5, "h": 0.5}])
        # inside box: stripes destroyed (no pure black/white pattern left)
        region = [out.getpixel((x, 25)) for x in range(0, 100)]
        self.assertTrue(all(30 < px[0] < 230 for px in region))
        # outside box untouched
        self.assertEqual(out.getpixel((150, 75)), (255, 255, 255))
        # original untouched
        self.assertEqual(img.getpixel((0, 25)), (0, 0, 0))

    def test_redact_bad_box_ignored(self):
        img = Image.new("RGB", (50, 50), (10, 20, 30))
        out = redact_image(img, [{"x": "oops"}, None, {}])
        self.assertEqual(out.getpixel((25, 25)), (10, 20, 30))


class TestExporters(unittest.TestCase):
    def test_markdown_zip(self):
        with tempfile.TemporaryDirectory() as td:
            data = export_markdown_zip(_frames(td), STEPS, title="我的 SOP")
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = zf.namelist()
                self.assertIn("sop.md", names)
                self.assertIn("screenshots/step-01.jpg", names)
                self.assertIn("screenshots/step-02.jpg", names)
                md = zf.read("sop.md").decode()
                self.assertIn("# 我的 SOP", md)
                self.assertIn("打开设置", md)
                shot = zf.read("screenshots/step-01.jpg")
                self.assertTrue(shot.startswith(b"\xff\xd8"))  # JPEG

    def test_html_standalone_and_escaped(self):
        with tempfile.TemporaryDirectory() as td:
            data = export_html(_frames(td), STEPS).decode()
            self.assertIn("data:image/jpeg;base64,", data)
            self.assertIn("打开设置", data)
            self.assertIn("Save &lt;b&gt;now&lt;/b&gt;", data)  # escaped
            self.assertNotIn("<b>now</b>", data)

    def test_pdf_magic_and_pages(self):
        with tempfile.TemporaryDirectory() as td:
            data = export_pdf(_frames(td), STEPS)
            self.assertTrue(data.startswith(b"%PDF"))
            self.assertGreater(len(data), 5000)


class TestWebAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def _req(self, method, path, body=None, ctype=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=body, method=method)
        req.add_header("X-Rec2SOP-Request", "1")
        req.add_header("Origin", f"http://127.0.0.1:{self.port}")
        if ctype:
            req.add_header("Content-Type", ctype)
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, resp.headers, resp.read()

    def test_index_and_config(self):
        status, _, body = self._req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("rec2sop", body.decode())
        status, _, body = self._req("GET", "/api/config")
        cfg = json.loads(body)
        self.assertIn("has_key", cfg)
        self.assertNotIn("api_key", json.dumps(cfg).lower().replace("has_key", ""))

    def test_upload_edit_export_flow(self):
        demo = ROOT / "examples" / "demo.mp4"
        if not demo.is_file():
            self.skipTest("demo.mp4 missing")
        status, _, body = self._req(
            "POST", "/api/jobs?filename=demo.mp4&mock=1&lang=zh",
            body=demo.read_bytes())
        self.assertEqual(status, 200)
        job = json.loads(body)
        self.assertGreaterEqual(len(job["steps"]), 3)
        self.assertEqual(len(job["frames"]), len(job["steps"]))  # mock 1:1

        # frame image served
        status, headers, img = self._req("GET", job["frames"][0]["url"])
        self.assertEqual(status, 200)
        self.assertTrue(img.startswith(b"\xff\xd8"))

        # user edits: rename step 1, redact a corner, drop last step
        steps = job["steps"][:-1]
        steps[0]["title"] = "改过的标题"
        steps[0]["redactions"] = [{"x": 0, "y": 0, "w": 0.4, "h": 0.15}]
        for fmt, magic in (("md", b"PK"), ("html", b"<!DOCTYPE"),
                           ("pdf", b"%PDF")):
            status, headers, data = self._req(
                "POST", f"/api/jobs/{job['job_id']}/export",
                body=json.dumps({"format": fmt, "title": "测试 SOP",
                                 "lang": "zh", "steps": steps}).encode(),
                ctype="application/json")
            self.assertEqual(status, 200, fmt)
            self.assertTrue(data.startswith(magic), fmt)
            self.assertIn("attachment", headers.get("Content-Disposition", ""))

    def _exported_md(self, job_id):
        status, _, data = self._req(
            "POST", f"/api/jobs/{job_id}/export",
            body=json.dumps({"format": "md", "lang": "zh"}).encode(),
            ctype="application/json")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return zf.read("sop.md").decode("utf-8")

    def test_export_md_names_source_video(self):
        # B-01: web export left the source-video name empty because
        # the handler never passed source= to the exporter.
        demo = ROOT / "examples" / "demo.mp4"
        if not demo.is_file():
            self.skipTest("demo.mp4 missing")
        status, _, body = self._req(
            "POST", "/api/jobs?filename=my-recording.mp4&mock=1"
                    "&lang=zh",
            body=demo.read_bytes())
        self.assertEqual(status, 200)
        job = json.loads(body)
        md = self._exported_md(job["job_id"])
        self.assertIn("来源视频：`my-recording.mp4`", md)

    def test_preview_confirm_export_md_names_source_video(self):
        # B-01, preview chain: the upload name must survive
        # preview -> confirm -> job -> export.
        demo = ROOT / "examples" / "demo.mp4"
        if not demo.is_file():
            self.skipTest("demo.mp4 missing")
        status, _, body = self._req(
            "POST", "/api/preview?filename=preview-rec.mp4&mock=1"
                    "&lang=zh",
            body=demo.read_bytes())
        self.assertEqual(status, 200, body[:300])
        pid = json.loads(body)["preview_id"]
        status, _, body = self._req(
            "POST", f"/api/previews/{pid}/confirm",
            body=b'{"boxes": []}', ctype="application/json")
        self.assertEqual(status, 200, body[:300])
        job = json.loads(body)
        md = self._exported_md(job["job_id"])
        self.assertIn("来源视频：`preview-rec.mp4`", md)

    def test_bad_upload_rejected(self):
        try:
            self._req("POST", "/api/jobs?filename=evil.exe&mock=1",
                      body=b"MZ....")
            self.fail("expected HTTP error")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 400)

    def test_unknown_job_404(self):
        try:
            self._req("POST", "/api/jobs/deadbeef/export",
                      body=b'{"format":"md","steps":[{}]}',
                      ctype="application/json")
            self.fail("expected HTTP error")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 404)


if __name__ == "__main__":
    unittest.main()


def tearDownModule():
    # Web jobs live in %TEMP%/rec2sop-job-*; without this the suite
    # leaves dozens of job dirs behind (78 observed in /tmp).
    from rec2sop import web
    web.cleanup_all_jobs()
