import unittest

from rec2sop.pipeline import PROMPTS

LANGS = ("zh", "en", "ja", "ko", "es")


class StepSelectionPromptTests(unittest.TestCase):
    def test_rule_3f_coverage_in_all_languages(self):
        for lang in LANGS:
            self.assertIn("3f.", PROMPTS[lang], lang)
            self.assertIn("15", PROMPTS[lang], lang)

    def test_rule_3g_dialog_exemption_in_all_languages(self):
        for lang in LANGS:
            self.assertIn("3g.", PROMPTS[lang], lang)
            self.assertIn("UAC", PROMPTS[lang], lang)

    def test_rule_3h_budget_in_all_languages(self):
        for lang in LANGS:
            self.assertIn("3h.", PROMPTS[lang], lang)
            self.assertIn("slug", PROMPTS[lang], lang)

    def test_rules_after_3e(self):
        for lang in LANGS:
            text = PROMPTS[lang]
            self.assertLess(text.index("3e."), text.index("3f."), lang)
            self.assertLess(text.index("3f."), text.index("3g."), lang)
            self.assertLess(text.index("3g."), text.index("3h."), lang)

    def test_zh_wording(self):
        zh = PROMPTS["zh"]
        self.assertIn("时间轴覆盖自检", zh)
        self.assertIn("瞬态弹窗豁免合并", zh)
        self.assertIn("步数预算", zh)


if __name__ == "__main__":
    unittest.main()
