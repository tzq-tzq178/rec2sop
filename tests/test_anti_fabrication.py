import unittest

from rec2sop.pipeline import PROMPTS


class AntiFabricationPromptTests(unittest.TestCase):
    def test_rule_3e_in_all_languages(self):
        markers = {
            "zh": "防编造",
            "en": "No fabrication",
            "ja": "捏造禁止",
            "ko": "지어내기 금지",
            "es": "Sin invención",
        }
        for lang, marker in markers.items():
            self.assertIn("3e.", PROMPTS[lang], lang)
            self.assertIn(marker, PROMPTS[lang], lang)



if __name__ == "__main__":
    unittest.main()


class FfmpegVfrArgsTests(unittest.TestCase):
    def test_modern_ffmpeg_never_gets_vsync(self):
        from rec2sop.frames import vfr_args
        for version in [(5, 1), (8, 1), (9, 1), ()]:
            args = vfr_args(version)
            self.assertNotIn("-vsync", args, version)
            self.assertEqual(args, ["-fps_mode", "vfr"], version)

    def test_legacy_ffmpeg_falls_back(self):
        from rec2sop.frames import vfr_args
        self.assertEqual(vfr_args((4, 4)), ["-vsync", "vfr"])
