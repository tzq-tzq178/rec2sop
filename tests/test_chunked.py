"""Chunked model calls for long recordings (--chunk-frames)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from rec2sop.pipeline import _sum_usage, chunk_windows, generate_steps

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo.mp4"


class TestChunkWindows(unittest.TestCase):
    def test_single_call_default(self):
        self.assertEqual(chunk_windows(10, 0), [(0, 10)])
        self.assertEqual(chunk_windows(10, 24), [(0, 10)])

    def test_overlap_windows_cover_all(self):
        windows = chunk_windows(25, 12)
        self.assertEqual(windows, [(0, 12), (11, 23), (22, 25)])
        covered = set()
        for start, end in windows:
            covered.update(range(start, end))
        self.assertEqual(covered, set(range(25)))

    def test_exact_multiple_no_trailing_stub(self):
        self.assertEqual(chunk_windows(23, 12), [(0, 12), (11, 23)])


class TestSumUsage(unittest.TestCase):
    def test_numeric_and_nested_summed(self):
        total = _sum_usage({}, {"total_tokens": 10,
                                "details": {"image": 5}, "mock": True})
        total = _sum_usage(total, {"total_tokens": 7,
                                   "details": {"image": 3}})
        self.assertEqual(total["total_tokens"], 17)
        self.assertEqual(total["details"]["image"], 8)
        self.assertTrue(total["mock"])


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestChunkedGenerate(unittest.TestCase):
    def test_chunks_remap_global_frames_and_sum_usage(self):
        calls = []

        class Stub:
            usage = {}

            def chat_with_images(self, paths, prompt, max_tokens=3000):
                calls.append((len(paths), prompt))
                self.usage = {"total_tokens": 100}
                # One step on the chunk's last frame, one hallucinated
                # index that must clamp inside the chunk.
                return json.dumps([
                    {"title": f"段{len(calls)}操作",
                     "detail": f"第{len(calls)}段的明确操作内容",
                     "frame_index": len(paths), "click": None},
                    {"title": f"段{len(calls)}越界",
                     "detail": "越界帧号应被钳制在本段内",
                     "frame_index": 999, "click": None}])

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            shutil.copy(DEMO, td / "rec.mp4")
            gen = generate_steps(td / "rec.mp4", td / "work",
                                 client=Stub(), chunk_frames=3)
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(gen["model_calls"], len(calls))
        self.assertEqual(gen["usage"]["total_tokens"],
                         100 * len(calls))
        frames = gen["frames"]
        for step in gen["steps"]:
            self.assertGreaterEqual(step["frame_index"], 1)
            self.assertLessEqual(step["frame_index"], len(frames))
            self.assertEqual(step["evidence"]["frame_index"],
                             step["frame_index"])
        # Chunk note present, global timestamps in stamps.
        self.assertIn("段", calls[0][1])
        self.assertIn(f"1/{len(calls)}", calls[0][1])

    def test_boundary_navigation_restatement_dropped(self):
        # Long-video validation: models restate the overlap frame
        # as "进入X页面" at each chunk start. Those drop; the same
        # title in chunk 1 and real actions on frame 1 stay.
        calls = []

        class Stub:
            usage = {}

            def chat_with_images(self, paths, prompt, max_tokens=3000):
                calls.append(len(paths))
                n = len(calls)
                return json.dumps([
                    {"title": "进入费用报销页面",
                     "detail": "进入费用报销申请页面准备填写",
                     "frame_index": 1, "click": None},
                    {"title": f"填写第{n}段金额",
                     "detail": f"在金额输入框填写第{n}段的金额数值",
                     "frame_index": min(2, len(paths)),
                     "click": None},
                    {"title": "打开费用类别下拉菜单",
                     "detail": "打开下拉菜单选择费用类别",
                     "frame_index": 1, "click": None}])

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            shutil.copy(DEMO, td / "rec.mp4")
            gen = generate_steps(td / "rec.mp4", td / "work",
                                 client=Stub(), chunk_frames=3)
        self.assertGreaterEqual(len(calls), 2)
        titles = [s["title"] for s in gen["steps"]]
        # Navigation restatement survives only from chunk 1.
        self.assertEqual(titles.count("进入费用报销页面"), 1)
        # 打开…下拉菜单 is a real action, never filtered.
        self.assertGreaterEqual(
            titles.count("打开费用类别下拉菜单"), 1)
        # Every chunk's real step survives.
        for n in range(1, len(calls) + 1):
            self.assertIn(f"填写第{n}段金额", titles)


if __name__ == "__main__":
    unittest.main()
