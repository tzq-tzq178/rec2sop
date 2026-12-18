"""Output-path diagnostics: fail before extraction / model call.

Real-user probes (2026-12-18 guard round): ``-o afile``,
``-o afile/sub.md`` and a ``screenshots`` file blocking the output
dir all failed only at write time -- after extraction and, in a
real run, a paid model call -- with a raw English errno naming an
internal staging dir. ``export -o afile/x.html`` raised a traceback.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "rec2sop" / "assets" / "demo.mp4"


def run_cli(*argv, cwd):
    # Inherit the ambient environment (Windows: system PATH carries
    # ffmpeg, SystemRoot etc. -- a stripped POSIX-only PATH/env made
    # the child emit cp936 while the parent decoded UTF-8, and hid
    # ffmpeg; Windows acceptance report G1/G2). Pin UTF-8 both sides
    # and drop ambient REC2SOP_* config so runs stay hermetic.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("REC2SOP_")}
    env.update({"PYTHONPATH": str(ROOT), "HOME": str(cwd),
                "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    return subprocess.run([sys.executable, "-m", "rec2sop", *argv],
                          cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          timeout=120, env=env)


class OutputDiagnostics(unittest.TestCase):
    def test_out_is_existing_file_zh_before_extraction(self):
        with tempfile.TemporaryDirectory() as td:
            Path(td, "afile").write_text("x", encoding="utf-8")
            r = run_cli(str(DEMO), "--mock", "-o", "afile", cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("输出路径不可用", r.stderr)
            self.assertIn("afile", r.stderr)
            self.assertNotIn("extracting", r.stderr)
            self.assertNotIn("Errno", r.stderr)

    def test_out_under_existing_file_named_not_staging(self):
        with tempfile.TemporaryDirectory() as td:
            Path(td, "afile").write_text("x", encoding="utf-8")
            r = run_cli(str(DEMO), "--mock", "-o", "afile/sub.md",
                        cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("afile", r.stderr)
            self.assertNotIn(".rec2sop", r.stderr)
            self.assertNotIn("extracting", r.stderr)

    def test_screenshots_blocked_by_file(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td, "blocked")
            out.mkdir()
            (out / "screenshots").write_text("x", encoding="utf-8")
            r = run_cli(str(DEMO), "--mock", "-o", "blocked", cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("screenshots", r.stderr)
            self.assertNotIn("extracting", r.stderr)

    def test_sop_md_is_directory(self):
        with tempfile.TemporaryDirectory() as td:
            Path(td, "out", "sop.md").mkdir(parents=True)
            r = run_cli(str(DEMO), "--mock", "-o", "out", cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("sop.md", r.stderr)

    def test_batch_out_is_existing_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "recs").mkdir()
            (root / "recs" / "a.mp4").write_bytes(DEMO.read_bytes())
            (root / "afile").write_text("x", encoding="utf-8")
            r = run_cli("recs", "--mock", "-o", "afile", cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("输出路径不可用", r.stderr)

    def test_demo_out_is_existing_file_en(self):
        with tempfile.TemporaryDirectory() as td:
            Path(td, "afile").write_text("x", encoding="utf-8")
            r = run_cli("demo", "--quiet", "--lang", "en",
                        "-o", "afile", cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("output path unusable", r.stderr)
            self.assertNotIn("Errno", r.stderr)

    def test_export_out_under_file_no_traceback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sop = root / "sop"
            (sop / "frames").mkdir(parents=True)
            from PIL import Image
            Image.new("RGB", (64, 48)).save(
                sop / "frames" / "frame_0001.jpg")
            (sop / "steps.json").write_text(json.dumps({
                "steps": [{"title": "Step", "detail": "Do it",
                           "frame_index": 1}],
                "frames": 0, "lang": "zh"}), encoding="utf-8")
            (root / "afile").write_text("x", encoding="utf-8")
            r = run_cli("export", "sop", "-o", "afile/x.html", cwd=td)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("输出路径不可用", r.stderr)
            self.assertNotIn("Traceback", r.stderr)

    def test_normal_out_still_works(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_cli("demo", "--quiet", "-o", "demo-out", cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(Path(td, "demo-out", "sop.md").is_file())


if __name__ == "__main__":
    unittest.main()
