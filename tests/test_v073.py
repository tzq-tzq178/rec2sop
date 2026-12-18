"""Multi-perspective review round: user/maintainer/attacker/contributor.

Each test pins a failure found by probing edge cases the happy path
never hits: corrupt inputs, portrait video, model truncation,
malformed client payloads, markdown injection, PDF overflow.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from rec2sop.batch import _unique_dir  # noqa: E402
from rec2sop.evaluate import evaluate, load_steps, render_markdown  # noqa: E402
from rec2sop.export import (export_html, export_pdf, redact_image,  # noqa: E402
                            valid_click)
from rec2sop.frames import cap_frames, extract_frames, probe_duration, Frame  # noqa: E402
from rec2sop.i18n import normalize_lang  # noqa: E402
from rec2sop.pipeline import parse_steps  # noqa: E402
from rec2sop.quality import evaluate_quality  # noqa: E402
from rec2sop.subtitles import Cue, find_sidecar, format_for_prompt  # noqa: E402
from rec2sop.templates import render_template  # noqa: E402
from rec2sop.vision import VisionClient  # noqa: E402


def _frame(tmp: Path, size=(1280, 720)) -> Path:
    p = tmp / "frame.jpg"
    Image.new("RGB", size, "white").save(p)
    return p


class CorruptInputTest(unittest.TestCase):
    def test_probe_corrupt_is_clean_runtime_error(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.mp4"
            bad.write_bytes(b"not a video")
            with self.assertRaises(RuntimeError) as cm:
                probe_duration(bad)
            self.assertIn("cannot read", str(cm.exception))

    def test_cli_corrupt_no_traceback(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.mp4"
            bad.write_bytes(b"not a video")
            proc = subprocess.run(
                [sys.executable, "-m", "rec2sop", str(bad),
                 "-o", str(Path(td) / "out"), "--mock"],
                capture_output=True, text=True, encoding="utf-8", cwd=ROOT)
            self.assertEqual(proc.returncode, 1)
            self.assertNotIn("Traceback", proc.stderr)

    def test_cap_frames_rejects_zero(self):
        with self.assertRaises(ValueError):
            cap_frames([Frame(Path("x.jpg"), 0.0)], 0)


class PortraitVideoTest(unittest.TestCase):
    def test_portrait_capped_both_dimensions_no_upscale(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            video = td / "portrait.mp4"
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                 "testsrc=size=720x1600:rate=5:duration=1",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
                check=True)
            frames = extract_frames(video, td / "frames")
            self.assertTrue(frames)
            with Image.open(frames[0].path) as img:
                self.assertLessEqual(max(img.size), 1280)
                self.assertLess(img.width, img.height)  # still portrait


class ModelOutputTest(unittest.TestCase):
    def test_trailing_prose_brackets_do_not_break_parse(self):
        steps = parse_steps(
            'Here you go: [{"title": "A [x]", "detail": "d",'
            ' "frame_index": "2.0"}] hope that helps [note]')
        self.assertEqual(steps[0]["frame_index"], 2)

    def test_container_title_detail_not_repr(self):
        steps = parse_steps(
            '[{"title": "A", "detail": ["x"]},'
            ' {"title": {"x": 1}, "detail": "d"}]')
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["detail"], "")

    def test_truncation_is_named(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            client = VisionClient(provider="openai", api_key="sk-test")
        with self.assertRaises(RuntimeError) as cm:
            client.parse_response({"choices": [{
                "message": {"content": '[{"title": "A"'},
                "finish_reason": "length"}]})
        self.assertIn("truncated", str(cm.exception))

    def test_content_parts_and_empty(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            client = VisionClient(provider="openai", api_key="sk-test")
        text = client.parse_response({"choices": [{"message": {
            "content": [{"type": "text", "text": "[]"}]}}]})
        self.assertEqual(text, "[]")
        with self.assertRaises(RuntimeError):
            client.parse_response({"choices": [{"message": {
                "content": None}}]})


class ExportRobustnessTest(unittest.TestCase):
    def test_click_inf_and_bool_rejected(self):
        self.assertIsNone(valid_click({"x": float("inf"), "y": 0.5}))
        self.assertIsNone(valid_click({"x": True, "y": 0.5}))

    def test_redact_inf_nan_and_negative_box(self):
        img = Image.new("RGB", (100, 100), "white")
        out = redact_image(img, [
            {"x": 0.1, "y": 0.1, "w": float("inf"), "h": 0.2},
            {"x": 0.1, "y": 0.1, "w": float("nan"), "h": 0.2},
            {"x": 0.8, "y": 0.8, "w": -0.5, "h": -0.5}])
        self.assertEqual(out.size, (100, 100))

    def test_html_detail_line_breaks(self):
        with tempfile.TemporaryDirectory() as td:
            frame = _frame(Path(td))
            html = export_html([frame], [{
                "title": "T", "detail": "line1\nline2",
                "frame_index": 1}]).decode()
            self.assertIn("line1<br>line2", html)

    def test_pdf_long_detail_paginates(self):
        with tempfile.TemporaryDirectory() as td:
            frame = _frame(Path(td))
            pdf = export_pdf([frame], [
                {"title": "T", "detail": "长" * 5000, "frame_index": 1},
                {"title": "T2", "detail": "second step detail",
                 "frame_index": 1}])
            pages = pdf.count(b"/Type /Page") - pdf.count(b"/Type /Pages")
            self.assertGreaterEqual(pages, 3)


class InjectionTest(unittest.TestCase):
    def test_template_title_source_single_line(self):
        out = render_template("sop", {
            "title": "T\n# Injected", "source": "a`b`.mp4",
            "frame_count": 1, "step_count": 1, "steps": "S",
            "checklist": "", "transcript": "", "date": "2026-01-01"})
        self.assertNotIn("\n# Injected", out)
        self.assertIn("a'b'.mp4", out)

    def test_eval_markdown_escapes_pipes(self):
        result = evaluate(
            [{"title": "a|b\n# hi", "detail": "click save now"}],
            [{"title": "a|b", "detail": "click save now"}])
        md = render_markdown("x|y", result)
        self.assertIn("a\\|b # hi", md)
        self.assertNotIn("\n# hi", md)

    def test_batch_index_names_case_insensitive(self):
        taken = set()
        a = _unique_dir(Path("/tmp"), "Demo", taken)
        b = _unique_dir(Path("/tmp"), "demo", taken)
        self.assertNotEqual(a.name.lower(), b.name.lower())
        c = _unique_dir(Path("/tmp"), "CON", taken)
        self.assertNotEqual(c.name.upper(), "CON")


class MalformedDataTest(unittest.TestCase):
    def test_quality_sanitizes_numeric_inputs(self):
        report = evaluate_quality(
            [{"title": "a", "detail": "12345678", "frame_index": True,
              "click": {"x": True, "y": 0}}],
            frame_count="3", frame_timestamps=["x"])
        self.assertIn("score", report)

    def test_normalize_lang_non_string_and_locale(self):
        self.assertEqual(normalize_lang(["zh"]), "zh")
        self.assertEqual(normalize_lang("en-US"), "en")
        self.assertEqual(normalize_lang("zh_CN"), "zh")

    def test_load_steps_rejects_non_list(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "steps.json"
            p.write_text(json.dumps({"steps": "nope"}))
            with self.assertRaises(ValueError):
                load_steps(p)

    def test_sidecar_bracket_stem_and_huge_cue(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            video = td / "rec [1].mp4"
            video.write_bytes(b"x")
            (td / "rec [1].zh.srt").write_text(
                "1\n00:00:00,000 --> 00:00:01,000\nhi\n")
            self.assertIsNotNone(find_sidecar(video))
        text = format_for_prompt([Cue(0, 1, "x" * 10000)])
        self.assertIn("truncated", text)
        self.assertGreater(len(text), 1000)


class CliPreflightTest(unittest.TestCase):
    def test_bad_template_fails_before_work(self):
        proc = subprocess.run(
            [sys.executable, "-m", "rec2sop", "examples/demo.mp4",
             "-o", "/tmp/never.md", "--mock", "--template", "nope-xyz"],
            capture_output=True, text=True, encoding="utf-8", cwd=ROOT)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unknown template", proc.stderr)

    def test_bad_provider_env_clean_exit_2(self):
        env = {**os.environ, "REC2SOP_PROVIDER": "bogus"}
        proc = subprocess.run(
            [sys.executable, "-m", "rec2sop", "examples/demo.mp4",
             "-o", "/tmp/never.md"],
            capture_output=True, text=True, encoding="utf-8", cwd=ROOT, env=env)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("bogus", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)


class WebMalformedPayloadTest(unittest.TestCase):
    """Attacker/buggy-client payloads: 400 JSON, never 500/crash."""

    @classmethod
    def setUpClass(cls):
        import threading
        from http.server import ThreadingHTTPServer
        from rec2sop import web
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()
        # seed a job directly (no upload needed)
        with tempfile.TemporaryDirectory() as td:
            frame = _frame(Path(td))
            import shutil
            work = Path(tempfile.mkdtemp(prefix="rec2sop-test-"))
            kept = work / "frame_0001.jpg"
            shutil.copy(frame, kept)
            cls.job_id = "a" * 16
            with web._jobs_lock:
                web._jobs[cls.job_id] = {
                    "dir": work, "frames": [kept], "timestamps": [0.0],
                    "steps": [{"title": "A", "detail": "do it now",
                               "frame_index": 1}],
                    "lang": "zh", "quality": None, "usage": {},
                    "warnings": [], "created": __import__("time").time()}

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _post(self, path, body: bytes):
        import urllib.error
        import urllib.request
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=body,
            method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("X-Rec2SOP-Request", "1")
        req.add_header("Origin", f"http://127.0.0.1:{self.port}")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_malformed_payloads_are_400(self):
        export = f"/api/jobs/{self.job_id}/export"
        quality = f"/api/jobs/{self.job_id}/quality"
        cases = [
            (export, b"[1,2]"),                       # not an object
            (export, b"{not json"),                   # broken JSON
            (export, json.dumps({"format": "md", "steps": []}).encode()),
            (export, json.dumps({"format": "md", "title": ["x"],
                                 "steps": [{"title": "A"}]}).encode()),
            (export, json.dumps({"format": "md", "annotate": "yes",
                                 "steps": [{"title": "A"}]}).encode()),
            (export, json.dumps({"format": "md", "steps": [
                {"title": "A", "redactions": [{"x": "inf"}]}]}).encode()),
            (export, json.dumps({"format": "md", "steps": [
                {"title": "A", "click": {"x": True, "y": 0}}]}).encode()),
            (quality, b"[1]"),
            (quality, json.dumps({"steps": []}).encode()),
        ]
        for path, body in cases:
            self.assertEqual(self._post(path, body), 400, (path, body))


if __name__ == "__main__":
    unittest.main()


def tearDownModule():
    # Web jobs live in %TEMP%/rec2sop-job-*; without this the suite
    # leaves dozens of job dirs behind (78 observed in /tmp).
    from rec2sop import web
    web.cleanup_all_jobs()
