"""Security round: crafted SOP folders, markdown injection, web
token/title/timestamp edges, endpoint credential hygiene, CLI
extreme values and overwrite guards, batch symlink output dirs."""
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image

from rec2sop import web
from rec2sop.batch import _unique_dir
from rec2sop.export import (export_markdown_zip, load_sop, md_escape,
                            screenshot_image)
from rec2sop.__main__ import main
from rec2sop.vision import VisionClient


def _frame(td, name="frame_001.jpg"):
    p = Path(td) / name
    Image.new("RGB", (64, 48), (240, 240, 240)).save(p)
    return p


def _sop_dir(td, steps, frames=1):
    sop = Path(td) / "sop"
    (sop / "frames").mkdir(parents=True)
    for i in range(frames):
        _frame(sop / "frames", f"frame_{i + 1:03d}.jpg")
    (sop / "steps.json").write_text(json.dumps({"steps": steps}))
    return sop



def _symlink_or_skip(test, link, target, **kw):
    """Windows without Developer Mode/admin: os.symlink raises
    OSError (WinError 1314) — that is an environment limit, not a
    product failure, so skip instead of erroring (Doubao Windows
    acceptance 2026-12-18: 3 such errors)."""
    try:
        link.symlink_to(target, **kw)
    except OSError as e:
        test.skipTest(f"symlink not permitted here: {e}")

class TestMarkdownInjection(unittest.TestCase):
    def test_step_text_defanged_in_zip(self):
        with tempfile.TemporaryDirectory() as td:
            steps = [{"title": "x ![t](https://evil.example/p.png)",
                      "detail": "hi <script>alert(1)</script>\n"
                                "![local](/etc/passwd) "
                                "[click](javascript:alert(1))\n"
                                "[ref][1]\n\n[1]: https://evil.example",
                      "frame_index": 1, "timestamp": float("inf")}]
            data = export_markdown_zip(
                [_frame(td)], steps,
                title="T ![t](https://evil.example/t.png)",
                transcript="- [00:01] <img src=x onerror=alert(1)>",
                source="rec ![s](https://evil.example/s.png).mp4")
            md = zipfile.ZipFile(io.BytesIO(data)).read("sop.md").decode()
            self.assertNotIn("<script>", md)
            self.assertNotIn("<img", md)
            self.assertNotIn("](https://evil.example", md)
            self.assertNotIn("](javascript:", md)
            self.assertNotIn("](/etc/passwd)", md)
            self.assertNotIn("\n[1]:", md)
            self.assertNotIn("infs", md)  # inf timestamp dropped
            self.assertIn("screenshots/step-01.jpg", md)  # real shot ok

    def test_md_escape_keeps_plain_formatting(self):
        self.assertEqual(md_escape("**bold** `code` - list"),
                         "**bold** `code` - list")


class TestLoadSopHardening(unittest.TestCase):
    def test_symlinked_frame_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            sop = _sop_dir(td, [{"title": "t", "detail": "d"}])
            secret = Path(td) / "secret.png"
            Image.new("RGB", (10, 10), (255, 0, 0)).save(secret)
            link = sop / "frames" / "frame_002.jpg"
            _symlink_or_skip(self, link, secret)
            with self.assertRaisesRegex(ValueError, "symlink"):
                load_sop(sop)

    def test_symlinked_frames_dir_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            sop = Path(td) / "sop"
            sop.mkdir()
            real = Path(td) / "real-frames"
            real.mkdir()
            _frame(real)
            _symlink_or_skip(self, sop / "frames", real,
                             target_is_directory=True)
            (sop / "steps.json").write_text(
                json.dumps({"steps": [{"title": "t"}]}))
            with self.assertRaisesRegex(ValueError, "symlink"):
                load_sop(sop)

    def test_step_and_detail_caps(self):
        with tempfile.TemporaryDirectory() as td:
            sop = _sop_dir(td, [{"title": "t"}] * 5001)
            with self.assertRaisesRegex(ValueError, "5000"):
                load_sop(sop)
        with tempfile.TemporaryDirectory() as td:
            sop = _sop_dir(td, [{"title": "t", "detail": "x" * 20001}])
            with self.assertRaisesRegex(ValueError, "20000"):
                load_sop(sop)

    def test_oversized_steps_json_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            sop = _sop_dir(td, [{"title": "t"}])
            (sop / "steps.json").write_bytes(b" " * (10 * 1024 * 1024 + 1))
            with self.assertRaisesRegex(ValueError, "10 MB"):
                load_sop(sop)

    def test_pixel_bomb_frame_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            frame = _frame(td)
            with mock.patch("rec2sop.export.MAX_FRAME_PIXELS", 100):
                with self.assertRaisesRegex(ValueError, "MP"):
                    screenshot_image(frame, {})


class TestWebEdges(unittest.TestCase):
    def test_non_ascii_token_does_not_crash(self):
        handler = object.__new__(web.Handler)
        handler.headers = {"Authorization": "Bearer tökén"}
        with mock.patch.object(web, "_api_token", "tökén"):
            from urllib.parse import urlparse
            self.assertTrue(handler._authorized(urlparse("/api/jobs")))
            handler.headers = {"Authorization": "Bearer wrong-é"}
            self.assertFalse(handler._authorized(urlparse("/api/jobs")))

    def test_payload_timestamp_must_be_finite(self):
        handler = object.__new__(web.Handler)
        errors = []
        handler._error = lambda code, msg: errors.append((code, msg))
        job = {"steps": [{"title": "t"}]}
        out = handler._payload_steps(
            {"steps": [{"title": "t", "timestamp": float("inf")}]}, job)
        self.assertIsNone(out)
        self.assertEqual(errors[0][0], 400)

    def test_handler_has_idle_timeout(self):
        self.assertGreater(web.Handler.timeout, 0)


class TestVisionCredentialHygiene(unittest.TestCase):
    def test_base_url_bad_port_scheme_rejected_unechoed(self):
        for url in ("https://api.example.com:99999/v1",
                    "https://api.example.com/v1#frag",
                    "ftp://user:p4ssw0rd@api.example.com/v1"):
            with self.assertRaises(ValueError) as cm:
                VisionClient(base_url=url, api_key="sk-t" + "estkey123456")
            self.assertNotIn("p4ssw0rd", str(cm.exception))

    def test_url_credentials_scrubbed_from_errors(self):
        # Userinfo/query credentials stay supported (some gateways)
        # but an endpoint echoing them must not reach stderr/logs.
        client = VisionClient(
            base_url="https://user:p4ssw0rd@api.example.com/v1"
                     "?api_key=QUERYSECRET",
            api_key="sk-t" + "estkey123456")
        scrubbed = client._scrub("p4ssw0rd QUERYSECRET sk-testkey123456")
        self.assertNotIn("p4ssw0rd", scrubbed)
        self.assertNotIn("QUERYSECRET", scrubbed)
        self.assertNotIn("sk-testkey123456", scrubbed)

    def test_http_error_body_bounded_and_key_scrubbed(self):
        import urllib.error
        client = VisionClient(base_url="https://api.example.com/v1",
                              api_key="sk-S" + "ECRETKEY123456")
        client.max_retries = 0
        read_sizes = []

        class Body(io.BytesIO):
            def read(self, n=-1):
                read_sizes.append(n)
                return super().read(n)

        class FakeOpener:
            def open(self, req, timeout=None):
                raise urllib.error.HTTPError(
                    req.full_url, 400, "bad", {},
                    Body(b"echo sk-SECRETKEY123456 " + b"A" * 5000))

        client._opener = lambda: FakeOpener()
        with self.assertRaises(RuntimeError) as cm:
            client._post_with_retries(
                "https://api.example.com/v1/chat/completions", b"{}", {})
        self.assertNotIn("sk-SECRETKEY123456", str(cm.exception))
        self.assertTrue(read_sizes and read_sizes[0] <= 65536)

    def test_doctor_private_endpoint_warns_not_fails(self):
        from rec2sop.doctor import run_checks
        with mock.patch.dict(os.environ, {
                "REC2SOP_BASE_URL": "https://169.254.169.254/latest"}):
            checks = {c.name: c for c in run_checks()}
        self.assertEqual(checks["provider"].status, "warn")
        self.assertIn("private/link-local", checks["provider"].detail)


class TestCliGuards(unittest.TestCase):
    def test_extreme_numeric_values_rejected(self):
        for argv in (["nope.mp4", "--min-interval", "nan"],
                     ["nope.mp4", "--min-interval", "inf"],
                     ["nope.mp4", "--jobs", "100000"],
                     ["nope.mp4", "--max-frames", "1000000000"],
                     ["nope.mp4", "--chunk-frames", "1000000000"],
                     ["eval", "a.json", "b.json",
                      "--screenshot-tolerance", "nan"]):
            with self.assertRaises(SystemExit) as cm:
                main(argv)
            self.assertEqual(cm.exception.code, 2, argv)

    def test_output_must_not_overwrite_input_recording(self):
        with tempfile.TemporaryDirectory() as td:
            vid = Path(td) / "vid.md"
            vid.write_bytes(b"not really a video")
            with self.assertRaises(SystemExit) as cm:
                main([str(vid), "-o", str(vid), "--mock", "--quiet"])
            self.assertEqual(cm.exception.code, 2)
            self.assertEqual(vid.read_bytes(), b"not really a video")

    def test_export_must_not_overwrite_template(self):
        with tempfile.TemporaryDirectory() as td:
            sop = _sop_dir(td, [{"title": "t", "detail": "d",
                                 "frame_index": 1}])
            tpl = Path(td) / "tpl.md"
            tpl.write_text("# $title\n$steps")
            with self.assertRaises(SystemExit) as cm:
                main(["export", str(sop), "--format", "md",
                      "--template", str(tpl), "-o", str(tpl)])
            self.assertEqual(cm.exception.code, 2)
            self.assertEqual(tpl.read_text(encoding="utf-8"), "# $title\n$steps")


class TestBatchSymlinkOutput(unittest.TestCase):
    def test_symlinked_output_dir_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "out"
            root.mkdir()
            elsewhere = Path(td) / "elsewhere"
            elsewhere.mkdir()
            _symlink_or_skip(self, root / "demo", elsewhere,
                             target_is_directory=True)
            chosen = _unique_dir(root, "demo", set())
            self.assertEqual(chosen, root / "demo-2")


if __name__ == "__main__":
    unittest.main()


def tearDownModule():
    # Web jobs live in %TEMP%/rec2sop-job-*; without this the suite
    # leaves dozens of job dirs behind (78 observed in /tmp).
    from rec2sop import web
    web.cleanup_all_jobs()
