"""v0.7.0: eval metrics, tile-aware dedup, click-JSON repair, golden."""
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from rec2sop.evaluate import evaluate, similarity
from rec2sop.frames import Frame, dedup
from rec2sop.pipeline import parse_steps

ROOT = Path(__file__).resolve().parent.parent


class TestEval(unittest.TestCase):
    GOLD = [
        {"title": "填写申请人姓名", "detail": "在申请人输入框填写张小明"},
        {"title": "选择费用类别为餐饮", "detail": "打开下拉菜单选择餐饮"},
        {"title": "点击提交申请", "detail": "点击提交按钮确认成功"},
    ]

    def test_perfect(self):
        r = evaluate(self.GOLD, self.GOLD)
        self.assertEqual(r["recall"], 1.0)
        self.assertEqual(r["precision"], 1.0)
        self.assertEqual(r["order_accuracy"], 1.0)

    def test_miss_and_extra(self):
        gen = [self.GOLD[0],
               {"title": "打开页面", "detail": "查看表单"},
               self.GOLD[2]]
        r = evaluate(self.GOLD, gen)
        self.assertAlmostEqual(r["recall"], 2 / 3, places=3)
        self.assertAlmostEqual(r["miss_rate"], 1 / 3, places=3)
        self.assertEqual(r["missed_gold"], [1])
        self.assertEqual(r["extra_generated"], [1])

    def test_out_of_order_penalised(self):
        gen = [self.GOLD[2], self.GOLD[0], self.GOLD[1]]
        r = evaluate(self.GOLD, gen)
        self.assertLess(r["order_accuracy"], 1.0)
        self.assertLess(r["recall"], 1.0)  # order-preserving match

    def test_similarity_unrelated_low(self):
        self.assertLess(similarity(self.GOLD[0],
                                   {"title": "导出报表", "detail": "下载文件"}),
                        0.35)


class TestTileDedup(unittest.TestCase):
    def _frame(self, d: Path, name: str, text: str | None) -> Frame:
        img = Image.new("RGB", (1280, 720), (220, 220, 220))
        dr = ImageDraw.Draw(img)
        dr.rectangle([340, 100, 900, 160], fill=(255, 255, 255),
                     outline=(0, 0, 0))
        if text:
            dr.rectangle([360, 115, 760, 145], fill=(30, 30, 30))  # typed-text block
        p = d / name
        img.save(p)
        return Frame(p, 0.0, "sample")

    def test_small_local_change_kept_idle_dropped(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            frames = [self._frame(d, "a.jpg", None),
                      self._frame(d, "b.jpg", None),          # idle
                      self._frame(d, "c.jpg", "Zhang Xiaoming typed here"),
                      self._frame(d, "d.jpg", "Zhang Xiaoming typed here")]
            for i, fr in enumerate(frames):
                fr.timestamp = float(i)
            kept = dedup(frames)
            self.assertEqual([f.path.name for f in kept], ["a.jpg", "c.jpg"])


class TestClickJsonRepair(unittest.TestCase):
    def test_bare_pixel_y(self):
        steps = parse_steps(
            '[{"title":"输入姓名","detail":"填写","frame_index":1,'
            '"click":{"x":0.49, 142}}]')
        self.assertEqual(steps[0]["title"], "输入姓名")
        self.assertIsNone(steps[0]["click"])

    def test_expression_y(self):
        steps = parse_steps(
            '[{"title":"输入姓名","detail":"填写","frame_index":1,'
            '"click":{"x":0.49, 142 / 500}}]')
        self.assertIsNone(steps[0]["click"])

    def test_valid_click_untouched(self):
        steps = parse_steps(
            '[{"title":"提交","detail":"点击","frame_index":2,'
            '"click":{"x":0.5,"y":0.6}}]')
        self.assertEqual(steps[0]["click"], {"x": 0.5, "y": 0.6})


class TestGoldenMock(unittest.TestCase):
    def test_demo_mock_structure(self):
        demo = ROOT / "examples" / "demo.mp4"
        if not demo.is_file():
            self.skipTest("demo.mp4 missing")
        from rec2sop.pipeline import run
        from rec2sop.vision import MockVisionClient
        with tempfile.TemporaryDirectory() as td:
            result = run(demo, Path(td) / "out", MockVisionClient())
            data = json.loads(
                (Path(td) / "out" / "steps.json").read_text("utf-8"))
            self.assertGreaterEqual(len(data["steps"]), 3)
            for s in data["steps"]:
                self.assertTrue(s["title"])
                self.assertIn("frame_index", s)
            self.assertTrue((Path(td) / "out" / "sop.md").is_file())
            self.assertEqual(len(result["steps"]), len(data["steps"]))


if __name__ == "__main__":
    unittest.main()
