"""Step-granularity hardening (human blind test 2026-12-18):
over-splitting was the top defect (59 generated vs 38 gold)."""
import unittest

from rec2sop.pipeline import PROMPTS, merge_steps

MARKERS = {"zh": "一个用户意图一步", "en": "one user intent per step",
           "ja": "1ステップ＝1つのユーザー意図",
           "ko": "단계 하나는 사용자 의도 하나",
           "es": "un paso por intención del usuario"}


def step(title, detail, fi):
    return {"title": title, "detail": detail, "frame_index": fi,
            "click": None}


class TestPromptGranularity(unittest.TestCase):
    def test_all_languages_have_granularity_rule(self):
        for lang, marker in MARKERS.items():
            self.assertIn(marker, PROMPTS[lang], lang)
            self.assertIn("3d.", PROMPTS[lang], lang)


class TestOutcomeRestatementFold(unittest.TestCase):
    def test_view_result_folded(self):
        out = merge_steps([
            step("输入COUNTIF公式统计女性", "在单元格输入公式，结果为3", 5),
            step("查看女性员工统计结果", "女性数量为3人", 6)])
        self.assertEqual(len(out), 1)
        self.assertIn("女性数量为3人", out[0]["detail"])

    def test_wait_complete_folded(self):
        out = merge_steps([
            step("开始写入U盘", "点击开始，确认格式化后写入", 3),
            step("等待写入完成", "进度到达100%", 5)])
        self.assertEqual(len(out), 1)

    def test_decision_dialog_not_folded(self):
        out = merge_steps([
            step("选择要删除的任务", "勾选任务", 3),
            step("确认删除任务", "在弹窗点击确定", 4),
            step("确认格式化操作", "点击确定开始格式化", 5)])
        self.assertEqual(len(out), 3)

    def test_far_restatement_kept(self):
        out = merge_steps([
            step("输入公式", "输入COUNTIF", 1),
            step("查看统计结果", "结果为3", 20)])
        self.assertEqual(len(out), 2)


if __name__ == "__main__":
    unittest.main()
