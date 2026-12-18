"""v0.7.1: JSON comment repair + expanded corpus gold files."""
import json
import unittest
from pathlib import Path

from rec2sop.pipeline import _strip_json_comments, parse_steps

ROOT = Path(__file__).resolve().parent.parent


class TestJsonComments(unittest.TestCase):
    def test_hash_comment_in_click(self):
        # Exact failure from the inventory corpus run (qwen3-vl-plus).
        text = ('[{"title": "输入搜索关键词", "detail": "输入无线",'
                ' "frame_index": 3,'
                ' "click": {"x": 0.49,  # 输入框中心\n "y": 0.14}}]')
        steps = parse_steps(text)
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["click"], {"x": 0.49, "y": 0.14})

    def test_slash_comment(self):
        text = ('[{"title": "查询", "detail": "点查询", // 触发搜索\n'
                ' "frame_index": 2, "click": null}]')
        self.assertEqual(parse_steps(text)[0]["title"], "查询")

    def test_hash_inside_string_survives(self):
        text = ('[{"title": "打开 #频道", "detail": "访问 https://x.test/#a",'
                ' "frame_index": 1, "click": null}]')
        step = parse_steps(text)[0]
        self.assertEqual(step["title"], "打开 #频道")
        self.assertIn("https://x.test/#a", step["detail"])

    def test_strip_is_noop_on_clean_json(self):
        clean = '[{"a": "b#c", "d": "e//f"}]'
        self.assertEqual(_strip_json_comments(clean), clean)


class TestCorpusGold(unittest.TestCase):
    def test_all_segments_have_gold_and_video(self):
        corpus = ROOT / "evaluation" / "corpus"
        for name in ("expense", "meeting", "settings",
                     "leave", "inventory", "todo"):
            gold = json.loads(
                (corpus / f"{name}.gold.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(gold["steps"]), 3, name)
            self.assertTrue((corpus / f"{name}.mp4").exists(), name)
            for step in gold["steps"]:
                self.assertTrue(step["title"] and step["detail"], name)


if __name__ == "__main__":
    unittest.main()
