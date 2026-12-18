"""Result-axis hardening: prompt asks for visible outcomes and
mandatory click points; quality check flags their absence."""
import unittest

from rec2sop.pipeline import PROMPTS
from rec2sop.quality import evaluate_quality

RESULT_MARKERS = {
    "zh": "可见结果", "en": "visible outcome",
    "ja": "目に見える結果", "ko": "눈에 보이는 결과",
    "es": "resultado visible",
}
NO_OUTCOME = {
    "zh": "画面未显示明确结果", "en": "no clear outcome visible",
    "ja": "明確な結果は表示されていない",
    "ko": "명확한 결과가 표시되지 않음",
    "es": "no se ve un resultado claro",
}


def step(title, detail, click=None, fi=1):
    return {"title": title, "detail": detail, "frame_index": fi,
            "click": click, "timestamp": float(fi)}


class TestPromptResultAxis(unittest.TestCase):
    def test_all_languages_ask_visible_outcome(self):
        for lang, marker in RESULT_MARKERS.items():
            self.assertIn(marker, PROMPTS[lang], lang)
            self.assertIn(NO_OUTCOME[lang], PROMPTS[lang], lang)

    def test_click_mandatory_for_action_steps(self):
        self.assertIn("click必填", PROMPTS["zh"])
        self.assertIn("must carry a click", PROMPTS["en"])


class TestQualityMissingResult(unittest.TestCase):
    def test_submit_without_outcome_flagged(self):
        r = evaluate_quality(
            [step("点击提交申请按钮", "点击‘提交申请’按钮，提交表单",
                  {"x": 0.5, "y": 0.5})], frame_count=1)
        codes = [i["code"] for i in r["issues"]]
        self.assertIn("missing_result", codes)
        self.assertEqual(r["metrics"]["missing_result_steps"], 1)
        self.assertEqual(
            r["error_categories"]["omission"]["count"], 1)

    def test_submit_with_outcome_not_flagged(self):
        r = evaluate_quality(
            [step("点击提交申请并确认成功",
                  "点击提交申请按钮，页面显示提交成功和单号 BX-1",
                  {"x": 0.5, "y": 0.5})], frame_count=1)
        codes = [i["code"] for i in r["issues"]]
        self.assertNotIn("missing_result", codes)

    def test_explicit_no_outcome_not_flagged(self):
        r = evaluate_quality(
            [step("点击查询按钮",
                  "点击‘查询’按钮，画面未显示明确结果",
                  {"x": 0.5, "y": 0.5})], frame_count=1)
        codes = [i["code"] for i in r["issues"]]
        self.assertNotIn("missing_result", codes)

    def test_action_step_without_click_counted(self):
        r = evaluate_quality(
            [step("点击查询按钮", "点击‘查询’按钮，列表显示2件商品")],
            frame_count=1)
        self.assertEqual(
            r["metrics"]["action_steps_without_click"], 1)
        codes = [i["code"] for i in r["issues"]]
        self.assertIn("missing_click_markers", codes)


if __name__ == "__main__":
    unittest.main()
