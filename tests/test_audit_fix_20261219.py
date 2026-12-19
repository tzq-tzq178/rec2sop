"""Audit-fix regressions (2026-12-19 verdict): F-02, preview race,
R-01/F-03 pre-redaction chain, PDF pagination.

Linux equivalents of WKBD's repro_f02_frames.py (good run -> broken
video into same dir -> export still works) and repro_preview_race.py
(two concurrent confirms -> exactly one job / one model call).
"""
import io
import json
import re
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image

from rec2sop import web
from rec2sop.export import export_markdown_zip, export_pdf, load_sop
from rec2sop.pipeline import run
from rec2sop.preflight import parse_pre_redact_boxes

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo.mp4"


class _Stub:
    usage = {}

    def __init__(self, fail=False, delay=0.0):
        self.fail = fail
        self.delay = delay
        self.calls = 0

    def chat_with_images(self, paths, prompt, max_tokens=3000):
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("model exploded")
        return json.dumps([{"title": "操作", "detail": "明确操作",
                            "frame_index": 1, "click": None}])


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestF02FailedRunKeepsGoodOutput(unittest.TestCase):
    def test_broken_video_same_dir_then_export_still_works(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "out"
            run(DEMO, out, client=_Stub())
            frames_before = {p.name: p.read_bytes()
                             for p in (out / "frames").glob("frame_*.jpg")}
            self.assertTrue(frames_before)
            sop_before = (out / "sop.md").read_bytes()
            broken = Path(d) / "broken.mp4"
            broken.write_bytes(b"this is not a video\n")
            with self.assertRaises(RuntimeError):
                run(broken, out, client=_Stub())
            frames_after = {p.name: p.read_bytes()
                            for p in (out / "frames").glob("frame_*.jpg")}
            self.assertEqual(frames_before, frames_after)
            self.assertEqual((out / "sop.md").read_bytes(), sop_before)
            loaded = load_sop(out)  # WKBD step 3: export still runs
            self.assertEqual(len(loaded["frames"]), len(frames_before))

    def test_model_failure_rolls_back_frames(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "out"
            run(DEMO, out, client=_Stub())
            before = {p.name: p.read_bytes()
                      for p in (out / "frames").glob("frame_*.jpg")}
            with self.assertRaises(RuntimeError):
                run(DEMO, out, client=_Stub(fail=True))
            after = {p.name: p.read_bytes()
                     for p in (out / "frames").glob("frame_*.jpg")}
            self.assertEqual(before, after)


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestPreviewConfirmRace(unittest.TestCase):
    def setUp(self):
        web._previews.clear()
        web._jobs.clear()

    def tearDown(self):
        web._previews.clear()
        web._jobs.clear()

    def _preview(self, d):
        work = Path(d) / "work"
        work.mkdir()
        video = work / "input.mp4"
        video.write_bytes(DEMO.read_bytes())
        return web._create_preview(video, work, "demo.mp4",
                                   mock=True, lang="zh")["preview_id"]

    def test_double_confirm_one_job_one_call(self):
        stub = _Stub(delay=0.3)
        with tempfile.TemporaryDirectory() as d:
            pid = self._preview(d)
            barrier = threading.Barrier(2)
            results, errors = [], []

            def confirm():
                barrier.wait()
                try:
                    results.append(web._confirm_preview(pid, {}))
                except Exception as e:  # noqa: BLE001 - asserted below
                    errors.append(e)

            with mock.patch.object(
                    web, "MockVisionClient",
                    lambda lang="zh": stub):
                threads = [threading.Thread(target=confirm)
                           for _ in range(2)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            self.assertEqual(len(results), 1)
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], web.PreviewConflict)
            self.assertEqual(stub.calls, 1)
            self.assertEqual(len(web._jobs), 1)
            self.assertNotIn(pid, web._previews)

    def test_failure_releases_claim_and_evict_skips_confirming(self):
        with tempfile.TemporaryDirectory() as d:
            pid = self._preview(d)
            with mock.patch.object(
                    web, "MockVisionClient",
                    lambda lang="zh": _Stub(fail=True)):
                with self.assertRaises(RuntimeError):
                    web._confirm_preview(pid, {})
            self.assertIn(pid, web._previews)
            self.assertFalse(web._previews[pid].get("confirming"))
            # Expiry must not delete a claimed preview mid-confirm.
            web._previews[pid]["confirming"] = True
            web._previews[pid]["created"] = 0
            with web._jobs_lock:
                web._evict_previews(now=10 ** 10)
            self.assertIn(pid, web._previews)
            web._previews[pid]["confirming"] = False
            web._previews[pid]["created"] = time.time()
            with mock.patch.object(
                    web, "MockVisionClient",
                    lambda lang="zh": _Stub()):
                job = web._confirm_preview(pid, {})
            self.assertIn("job_id", job)


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestPreRedactChain(unittest.TestCase):
    def test_frames_dir_holds_only_masked_and_export_inherits(self):
        boxes = parse_pre_redact_boxes(["0,0,1,0.08"])
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "out"
            result = run(DEMO, out, client=_Stub(),
                         pre_redact_boxes=boxes)
            frames = sorted((out / "frames").glob("frame_*.jpg"))
            self.assertTrue(frames)
            for p in frames:  # no unmasked original left to share
                with Image.open(p) as img:
                    rgb = img.convert("RGB")
                    px = rgb.getpixel(
                        (rgb.width // 2, max(0, int(rgb.height * 0.02))))
                self.assertLess(sum(px), 60, (p, px))
            self.assertFalse((out / "send_frames").exists())
            self.assertFalse((out / "ocr_frames").exists())
            self.assertEqual(
                result["pre_redaction"]["frames_masked"], len(frames))
            loaded = load_sop(out)
            self.assertEqual(len(loaded["frames"]), len(frames))
            blob = export_markdown_zip(loaded["frames"],
                                       loaded["steps"])
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                shot = next(n for n in z.namelist()
                            if n.endswith(".jpg"))
                with Image.open(io.BytesIO(z.read(shot))) as img:
                    rgb = img.convert("RGB")
                    px = rgb.getpixel(
                        (rgb.width // 2, max(0, int(rgb.height * 0.02))))
            self.assertLess(sum(px), 60, px)

    def test_legacy_dir_export_applies_recorded_boxes(self):
        # Pre-fix layout: originals in frames/, boxes only in
        # steps.json. Offline export must still mask.
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "legacy"
            (out / "frames").mkdir(parents=True)
            Image.new("RGB", (200, 100), (255, 255, 255)).save(
                out / "frames" / "frame_0001.jpg")
            (out / "steps.json").write_text(json.dumps({
                "steps": [{"title": "操作", "detail": "明确操作",
                           "frame_index": 1, "click": None}],
                "frames": 1, "lang": "zh",
                "pre_redaction": {
                    "boxes": [{"x": 0, "y": 0, "w": 1, "h": 0.1}],
                    "frames_masked": 1}}), encoding="utf-8")
            loaded = load_sop(out)
            blob = export_markdown_zip(loaded["frames"],
                                       loaded["steps"])
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                shot = next(n for n in z.namelist()
                            if n.endswith(".jpg"))
                with Image.open(io.BytesIO(z.read(shot))) as img:
                    px = img.convert("RGB").getpixel((100, 5))
            self.assertLess(sum(px), 60, px)


class TestPdfPagination(unittest.TestCase):
    def _page_images(self, pdf: bytes):
        pages = []
        for m in re.finditer(rb"\xff\xd8.*?\xff\xd9", pdf, re.S):
            try:
                img = Image.open(io.BytesIO(m.group(0)))
                img.load()
            except Exception:
                continue
            if img.width > 500:  # page raster, not a thumbnail
                pages.append(img.convert("L"))
        return pages

    def test_heading_not_stranded_from_screenshot(self):
        with tempfile.TemporaryDirectory() as d:
            frame = Path(d) / "frame_0001.jpg"
            Image.new("RGB", (1060, 500), (200, 200, 200)).save(frame)
            steps = [{"title": f"步骤{i}", "detail": "明确操作",
                      "frame_index": 1, "click": None}
                     for i in range(1, 5)]
            pdf = export_pdf([frame], steps, lang="zh")
            pages = self._page_images(pdf)
            self.assertEqual(len(pages), 2)
            # Page 1 holds two whole steps; its bottom strip must be
            # blank — a stranded third heading would ink it.
            strip = pages[0].crop((90, 1560, 1150, 1664))
            self.assertGreater(min(strip.tobytes()), 250)

    def test_warning_emoji_heading_renders(self):
        with tempfile.TemporaryDirectory() as d:
            frame = Path(d) / "frame_0001.jpg"
            Image.new("RGB", (640, 360), (200, 200, 200)).save(frame)
            steps = [{"title": "⚠️ 注意", "detail": "明确操作",
                      "frame_index": 1, "click": None,
                      "status": "warning"}]
            pdf = export_pdf([frame], steps, lang="zh")
            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertEqual(len(self._page_images(pdf)), 1)


if __name__ == "__main__":
    unittest.main()
