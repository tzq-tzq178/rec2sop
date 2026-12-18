import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rec2sop.preflight import assess_recording, scan_sensitive_text, sensitive_warnings

class Preflight(unittest.TestCase):
    def test_low_res_short_no_audio(self):
        w = assess_recording({"width":640,"height":360,"duration_s":3,"fps":30,"has_audio":False})
        self.assertTrue(any("low resolution" in x for x in w))
        self.assertTrue(any("very short" in x for x in w))
        self.assertTrue(any("no audio" in x for x in w))
    def test_good_recording_quiet(self):
        self.assertEqual(assess_recording({"width":1920,"height":1080,"duration_s":90,"fps":30,"has_audio":True}), [])
    def test_long_low_fps_portrait(self):
        w = assess_recording({"width":720,"height":1280,"duration_s":900,"fps":5,"has_audio":True})
        self.assertTrue(any("long recording" in x for x in w))
        self.assertTrue(any("low frame rate" in x for x in w))
        self.assertTrue(any("portrait" in x for x in w))
    def test_empty_meta(self):
        self.assertEqual(assess_recording({}), [])

class Sensitive(unittest.TestCase):
    def test_kinds_masked(self):
        f = scan_sensitive_text(["key sk-abcdefghijklmnop1234 mail a@b.com phone 13812345678 host 192.168.1.5"])
        kinds = {x["kind"] for x in f}
        self.assertTrue({"api_key","email","cn_mobile","private_ip"} <= kinds)
        blob = str(f)
        self.assertNotIn("sk-abcdefghijklmnop1234", blob)
        self.assertNotIn("13812345678", blob)
    def test_clean_text(self):
        self.assertEqual(scan_sensitive_text(["点击保存按钮", ""]), [])
    def test_warnings_mention_redact(self):
        w = sensitive_warnings(scan_sensitive_text(["password=hunter2secret"]))
        self.assertTrue(w and "redact" in w[0] and "hunter2secret" not in w[0])

if __name__ == "__main__":
    unittest.main()
