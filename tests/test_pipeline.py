"""Core pipeline tests. Runs under pytest and plain unittest."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from rec2sop.frames import Frame, dedup, enforce_min_interval
from rec2sop.pipeline import merge_steps, parse_steps, resolve_output, run
from rec2sop.vision import MockVisionClient

ROOT = Path(__file__).resolve().parent.parent


class TestParseAndMerge(unittest.TestCase):
    def test_parse_steps_extracts_json(self):
        steps = parse_steps('前言 [{"title":"a","detail":"b","frame_index":2}] 后记')
        self.assertEqual(steps[0]["frame_index"], 2)

    def test_parse_steps_drops_empty_titles(self):
        steps = parse_steps('[{"title":"","detail":"x","frame_index":1},'
                            '{"title":"ok","detail":"y","frame_index":2}]')
        self.assertEqual([s["title"] for s in steps], ["ok"])

    def test_merge_duplicate_titles_and_sorts(self):
        steps = [
            {"title": "保存", "detail": "点保存", "frame_index": 3},
            {"title": "输入标题", "detail": "输入项目周会", "frame_index": 1},
            {"title": "保存。", "detail": "点击右上角保存按钮", "frame_index": 4},
        ]
        merged = merge_steps(steps)
        self.assertEqual([s["frame_index"] for s in merged], [1, 3])
        self.assertEqual(merged[1]["detail"], "点击右上角保存按钮")


class TestFrames(unittest.TestCase):
    def test_dedup_sequential(self):
        with tempfile.TemporaryDirectory() as td:
            paths = []
            for i, flip in enumerate([False, False, True, False]):
                p = Path(td) / f"f{i}.jpg"
                img = Image.new("L", (64, 64))
                img.putdata([x * 4 if not flip else 255 - x * 4
                             for _ in range(64) for x in range(64)])
                img.convert("RGB").save(p)
                paths.append(Frame(p, float(i)))
            kept = dedup(paths)
            # duplicate dropped, returning to white after black is kept
            self.assertEqual([k.timestamp for k in kept], [0.0, 2.0, 3.0])

    def test_enforce_min_interval_keeps_last(self):
        frames = [Frame(Path(f"{i}.jpg"), t)
                  for i, t in enumerate([0.0, 0.3, 0.9, 1.1, 5.0])]
        kept = enforce_min_interval(frames, 0.8)
        self.assertEqual([f.timestamp for f in kept], [0.0, 0.9, 5.0])


class TestOutputLayout(unittest.TestCase):
    def test_md_file_output(self):
        sop, shots, work = resolve_output(Path("/tmp/x/sop.md"))
        self.assertEqual(sop, Path("/tmp/x/sop.md"))
        self.assertEqual(shots, Path("/tmp/x/sop_screenshots"))
        self.assertEqual(work, Path("/tmp/x/.sop.rec2sop"))

    def test_dir_output(self):
        sop, shots, work = resolve_output(Path("/tmp/x/out"))
        self.assertEqual(sop, Path("/tmp/x/out/sop.md"))
        self.assertEqual(shots, Path("/tmp/x/out/screenshots"))


class TestMockPipeline(unittest.TestCase):
    def test_mock_end_to_end_on_demo(self):
        demo = ROOT / "examples" / "demo.mp4"
        if not demo.is_file():
            self.skipTest("demo.mp4 missing")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "sop.md"
            result = run(demo, out, client=MockVisionClient())
            self.assertTrue(out.is_file())
            self.assertGreaterEqual(result["frames"], 3)
            self.assertEqual(len(result["steps"]), result["frames"])
            shots = list((Path(td) / "sop_screenshots").glob("step-*.jpg"))
            self.assertEqual(len(shots), len(result["steps"]))

    def test_cli_no_key_suggests_mock(self):
        from rec2sop.__main__ import main
        demo = ROOT / "examples" / "demo.mp4"
        with mock.patch.dict(os.environ, {}, clear=True):
            code = main([str(demo), "-o", "/tmp/never-written"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
