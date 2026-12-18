"""Input-path diagnostics: name the bad path, never silently drop it.

Real-user probes (2026-12-18 guard round): a typo'd path next to a
valid recording was silently ignored (exit 0); a missing path or
empty directory got a generic English error naming nothing; a .txt
file reached ffmpeg and failed with its raw English message.
"""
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


class InputDiagnostics(unittest.TestCase):
    def test_missing_path_named_zh(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_cli("typo-missing.mp4", "--mock", cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("typo-missing.mp4", r.stderr)
            self.assertIn("路径不存在", r.stderr)

    def test_missing_path_named_en(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_cli("typo-missing.mp4", "--mock", "--lang", "en",
                        cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("path does not exist: typo-missing.mp4",
                          r.stderr)

    def test_empty_dir_named_with_recursive_hint(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "recs" / "sub").mkdir(parents=True)
            (root / "recs" / "sub" / "a.mp4").write_bytes(b"x")
            r = run_cli("recs", "--mock", cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("recs", r.stderr)
            self.assertIn("--recursive", r.stderr)

    def test_typo_next_to_valid_warns_not_silent(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_cli(str(DEMO), "typo-missing.mp4", "--mock",
                        "--quiet", "-o", "out", cwd=td)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("typo-missing.mp4", r.stderr)
            self.assertIn("已跳过", r.stderr)

    def test_non_video_file_clear_error(self):
        with tempfile.TemporaryDirectory() as td:
            Path(td, "notes.txt").write_text("hi", encoding="utf-8")
            r = run_cli("notes.txt", "--mock", cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("notes.txt", r.stderr)
            self.assertIn("不是录屏文件", r.stderr)
            self.assertNotIn("Invalid data", r.stderr)

    def test_subtitle_missing_named(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_cli(str(DEMO), "--mock",
                        "--subtitles", "nope.srt", cwd=td)
            self.assertEqual(r.returncode, 2)
            self.assertIn("nope.srt", r.stderr)


if __name__ == "__main__":
    unittest.main()
