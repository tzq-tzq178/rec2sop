"""Newbie retest 2026-12-21: web error humanization, status/quality
Chinese wording, README Windows PATH hint."""
import unittest
from pathlib import Path

from rec2sop import web
from rec2sop.quality import evaluate_quality
from rec2sop.status import classify_step

ROOT = Path(__file__).resolve().parent.parent


class TestWebErrorHumanize(unittest.TestCase):
    def test_bad_video_no_path_placeholder_chinese_next_step(self):
        raw = (r"cannot read bad.mp4 as a video: "
               r"C:\Users\tzq\AppData\Local\Temp\rec2sop-job-x\input.mp4: "
               r"Invalid data found when processing input")
        msg = web._humanize_error(raw)
        self.assertNotIn("<path>", msg)
        self.assertIn("bad.mp4", msg)
        self.assertIn("有效视频", msg)  # next-step guidance

    def test_unsupported_type_chinese_full_format_list(self):
        msg = web._humanize_error(
            "unsupported file type (use mp4/mov/webm/mkv/avi/m4v)")
        self.assertIn("不支持", msg)
        for ext in ("mp4", "mov", "webm", "mkv", "avi", "m4v"):
            self.assertIn(ext, msg)

    def test_upload_copy_lists_all_formats(self):
        html = web.INDEX_HTML if hasattr(web, "INDEX_HTML") else ""
        if not html:
            src = Path(web.__file__).read_text(encoding="utf-8")
            html = src
        self.assertIn("mp4 / mov / webm / mkv / avi / m4v", html)


class TestChineseWording(unittest.TestCase):
    def test_status_reasons_chinese(self):
        r = classify_step({"title": "打开页面", "detail": "点击按钮",
                           "frame_index": 1, "timestamp": 1.0},
                          frame_count=3,
                          frame_timestamps=[0.0, 1.0, 2.0])
        self.assertNotIn("bound to keyframe", r["reasons"][0])
        self.assertIn("关键帧", r["reasons"][0])
        r2 = classify_step({"title": "x", "detail": "y"},
                           frame_count=3)
        self.assertIn("关键帧", r2["reasons"][0])

    def test_quality_messages_chinese(self):
        rep = evaluate_quality(
            [{"title": "", "detail": "", "frame_index": 99}],
            frame_count=3)
        msgs = " ".join(i["message"] for i in rep["issues"])
        self.assertNotIn("step has no title", msgs)
        self.assertNotIn("outside", msgs)
        self.assertIn("结构自检", rep["disclaimer"])


class TestReadmeWindowsPath(unittest.TestCase):
    def test_readme_windows_path_hint(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("python -m rec2sop", readme)
        self.assertIn("Scripts", readme)


if __name__ == "__main__":
    unittest.main()
