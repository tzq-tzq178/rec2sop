"""Batch same-name recordings must stay distinguishable.

Probe (guard 2026-12-19): a/demo.mp4 + b/demo.mp4 produced an
index.md with two identical "demo.mp4" lines and identical warning
prefixes -- the user could not tell which SOP/warning was which.
Labels now add just enough parent directories to disambiguate,
never the full path.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from rec2sop.batch import display_labels  # noqa: E402

DEMO = ROOT / "examples" / "demo.mp4"


class TestDisplayLabels(unittest.TestCase):
    def test_unique_names_stay_bare(self):
        self.assertEqual(
            display_labels([Path("a/one.mp4"), Path("b/two.mp4")]),
            ["one.mp4", "two.mp4"])

    def test_same_name_gets_parent(self):
        self.assertEqual(
            display_labels([Path("a/demo.mp4"), Path("b/demo.mp4")]),
            ["a/demo.mp4", "b/demo.mp4"])

    def test_same_parent_name_walks_up(self):
        self.assertEqual(
            display_labels([Path("x/a/demo.mp4"),
                            Path("y/a/demo.mp4")]),
            ["x/a/demo.mp4", "y/a/demo.mp4"])

    def test_case_insensitive_collision(self):
        labels = display_labels([Path("a/Demo.mp4"),
                                 Path("b/demo.mp4")])
        self.assertEqual(labels, ["a/Demo.mp4", "b/demo.mp4"])

    def test_bare_vs_nested(self):
        self.assertEqual(
            display_labels([Path("demo.mp4"), Path("a/demo.mp4")]),
            ["demo.mp4", "a/demo.mp4"])


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestBatchSameNameCli(unittest.TestCase):
    def test_index_and_warnings_distinguish_same_name(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            for sub in ("a", "b"):
                (td / sub).mkdir()
                shutil.copy(DEMO, td / sub / "demo.mp4")
            proc = subprocess.run(
                [sys.executable, "-m", "rec2sop",
                 str(td / "a" / "demo.mp4"),
                 str(td / "b" / "demo.mp4"),
                 "--mock", "--quiet", "-o", str(td / "out")],
                capture_output=True, text=True, encoding="utf-8", cwd=ROOT, timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            index = (td / "out" / "index.md").read_text(
                encoding="utf-8")
            self.assertIn("[a/demo.mp4](demo/sop.md)", index)
            self.assertIn("[b/demo.mp4](demo-2/sop.md)", index)
            # No full temp path leaks into the shareable index.
            self.assertNotIn(str(td), index)
            payload = json.loads(proc.stdout)
            prefixes = {w.split(":")[0] for w in payload["warnings"]}
            self.assertEqual(prefixes, {"a/demo.mp4", "b/demo.mp4"})


if __name__ == "__main__":
    unittest.main()
