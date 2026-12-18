"""Preflight warning localization + demo/--ocr wording backlog.

Seed reverify (Windows) left three wording items: outdated --ocr
help (tesseract-only), unlocalized no-audio prompt, and `demo`
rejecting --ocr. These tests pin all three fixes.
"""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rec2sop.preflight import assess_recording

ROOT = Path(__file__).resolve().parent.parent
META = {"width": 640, "height": 360, "duration_s": 3,
        "fps": 5, "has_audio": False}


class AssessRecordingLang(unittest.TestCase):
    def test_zh_warnings_localized(self):
        w = assess_recording(META, lang="zh")
        joined = " ".join(w)
        self.assertIn("无音轨", joined)
        self.assertIn("分辨率偏低", joined)
        self.assertIn("录制太短", joined)
        self.assertIn("帧率偏低", joined)
        self.assertNotIn("no audio track", joined)

    def test_default_stays_english(self):
        w = assess_recording(META)
        self.assertTrue(any("no audio track" in x for x in w))

    def test_zh_good_recording_quiet(self):
        self.assertEqual(assess_recording(
            {"width": 1920, "height": 1080, "duration_s": 90,
             "fps": 30, "has_audio": True}, lang="zh"), [])


class OcrWording(unittest.TestCase):
    def _help(self, *argv):
        r = subprocess.run([sys.executable, "-m", "rec2sop", *argv,
                            "--help"], cwd=ROOT, capture_output=True,
                           text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_main_ocr_help_mentions_rapidocr(self):
        self.assertIn("rapidocr-onnxruntime", self._help())

    def test_demo_accepts_ocr_flag(self):
        self.assertIn("--ocr", self._help("demo"))


if __name__ == "__main__":
    unittest.main()
