"""RapidOCR optional backend selection (no real OCR in unit tests)."""
import unittest
from pathlib import Path
from unittest import mock

from rec2sop import ocr


class TestBackendSelection(unittest.TestCase):
    def test_tesseract_preferred(self):
        with mock.patch.object(ocr.shutil, "which",
                               return_value="/usr/bin/tesseract"):
            self.assertEqual(ocr.ocr_backend(), "tesseract")

    def test_rapidocr_fallback(self):
        with mock.patch.object(ocr.shutil, "which", return_value=None), \
             mock.patch.object(ocr, "_rapidocr_engine",
                               return_value=object()):
            self.assertEqual(ocr.ocr_backend(), "rapidocr")
            self.assertTrue(ocr.ocr_available())

    def test_none_when_absent(self):
        with mock.patch.object(ocr.shutil, "which", return_value=None), \
             mock.patch.object(ocr, "_rapidocr_engine",
                               return_value=None):
            self.assertIsNone(ocr.ocr_backend())
            self.assertEqual(ocr.ocr_frame(Path("x.jpg")), "")

    def test_rapid_frame_parses_lines(self):
        engine = lambda p: ([[None, "会议室 2号"], [None, "提交"]], None)
        with mock.patch.object(ocr, "_rapidocr_engine",
                               return_value=engine):
            self.assertEqual(ocr._ocr_frame_rapid(Path("x.jpg")),
                             "会议室 2号\n提交")


if __name__ == "__main__":
    unittest.main()
