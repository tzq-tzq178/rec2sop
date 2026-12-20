"""A1-A3 trust fixes: explicit provider wins over env, custom never
silently falls back to DashScope, mock is not quality-scored."""
import os
import unittest
from unittest import mock

from rec2sop.quality import evaluate_quality
from rec2sop.vision import VisionClient

BAILIAN_ENV = {
    "REC2SOP_API_KEY": "bailian-key-123456",
    "REC2SOP_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "REC2SOP_MODEL": "qwen3-vl-plus",
}
CLEAN = {k: v for k, v in os.environ.items()
         if not k.startswith(("REC2SOP_", "DASHSCOPE_", "OPENAI_",
                              "ANTHROPIC_", "GEMINI_", "GOOGLE_",
                              "OPENROUTER_"))}


class TestExplicitProviderWins(unittest.TestCase):
    def test_ollama_ignores_bailian_env(self):
        with mock.patch.dict(os.environ, {**CLEAN, **BAILIAN_ENV},
                             clear=True):
            c = VisionClient(provider="ollama")
        self.assertEqual(c.base_url, "http://localhost:11434/v1")
        self.assertEqual(c.model, "qwen2.5-vl")
        self.assertEqual(c.api_key, "")

    def test_openai_ignores_bailian_env_uses_own_key_env(self):
        env = {**CLEAN, **BAILIAN_ENV, "OPENAI_API_KEY": "sk-openai-123"}
        with mock.patch.dict(os.environ, env, clear=True):
            c = VisionClient(provider="openai")
        self.assertEqual(c.base_url, "https://api.openai.com/v1")
        self.assertEqual(c.model, "gpt-4o")
        self.assertEqual(c.api_key, "sk-openai-123")

    def test_explicit_args_still_win_over_preset(self):
        with mock.patch.dict(os.environ, {**CLEAN, **BAILIAN_ENV},
                             clear=True):
            c = VisionClient(provider="ollama", model="my-vl",
                             base_url="http://127.0.0.1:9999/v1")
        self.assertEqual(c.model, "my-vl")
        self.assertEqual(c.base_url, "http://127.0.0.1:9999/v1")

    def test_no_explicit_provider_env_still_applies(self):
        with mock.patch.dict(os.environ, {**CLEAN, **BAILIAN_ENV},
                             clear=True):
            c = VisionClient()
        self.assertEqual(c.base_url, BAILIAN_ENV["REC2SOP_BASE_URL"])
        self.assertEqual(c.api_key, "bailian-key-123456")


class TestCustomNoSilentFallback(unittest.TestCase):
    def test_custom_without_base_url_errors(self):
        env = {**CLEAN, "REC2SOP_API_KEY": "some-key-123456"}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ValueError) as cm:
                VisionClient(provider="custom")
        self.assertIn("REC2SOP_BASE_URL", str(cm.exception))

    def test_custom_with_env_base_url_ok(self):
        env = {**CLEAN, "REC2SOP_API_KEY": "some-key-123456",
               "REC2SOP_BASE_URL": "https://example.com/v1",
               "REC2SOP_MODEL": "m1"}
        with mock.patch.dict(os.environ, env, clear=True):
            c = VisionClient(provider="custom")
        self.assertEqual(c.base_url, "https://example.com/v1")

    def test_custom_with_explicit_base_url_ok(self):
        env = {**CLEAN, "REC2SOP_API_KEY": "some-key-123456"}
        with mock.patch.dict(os.environ, env, clear=True):
            c = VisionClient(provider="custom",
                             base_url="https://example.com/v1",
                             model="m1")
        self.assertEqual(c.base_url, "https://example.com/v1")


def _steps(detail="点击保存按钮，页面显示保存成功提示"):
    return [{"title": f"步骤{i}标题", "detail": detail,
             "frame_index": i, "timestamp": float(i),
             "click": {"x": 0.5, "y": 0.5}}
            for i in range(1, 11)]


class TestMockNotScored(unittest.TestCase):
    def test_mock_score_zero_not_graded(self):
        r = evaluate_quality(_steps(), frame_count=10, mock=True)
        self.assertEqual(r["score"], 0)
        self.assertNotIn(r["grade"], "ABCDF")
        self.assertTrue(r.get("mock"))
        self.assertIn("占位", r["disclaimer"])

    def test_duplicate_detail_deducted(self):
        r = evaluate_quality(_steps(), frame_count=10)
        codes = [i["code"] for i in r["issues"]]
        self.assertIn("duplicate_details", codes)
        self.assertLess(r["score"], 100)

    def test_distinct_details_no_duplicate_issue(self):
        steps = _steps()
        for i, s in enumerate(steps, 1):
            s["detail"] = f"点击第{i}个按钮，页面显示第{i}项结果"
        r = evaluate_quality(steps, frame_count=10)
        codes = [i["code"] for i in r["issues"]]
        self.assertNotIn("duplicate_details", codes)


if __name__ == "__main__":
    unittest.main()
