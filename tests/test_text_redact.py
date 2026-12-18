"""Pre-send text redaction: subtitle/OCR values masked before prompt.

Frame-region masking alone leaked narrated/OCR'd secrets: subtitle
and OCR text reached the model verbatim and the sensitive scan only
warned after generation. Now the same shapes are masked with
semantic placeholders before the prompt is built (on by default,
--no-text-redact opts out), counts recorded, values never echoed.
"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rec2sop.__main__ import main
from rec2sop.pipeline import generate_steps
from rec2sop.preflight import (redact_sensitive_text,
                               redact_sensitive_texts,
                               scan_sensitive_text)
from rec2sop.vision import privacy_notice

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo.mp4"
FAKE_KEY = "sk-" + "a" * 24
SECRET_TEXT = (
    f"登录邮箱 bob@example.com 手机 13812345678 "
    f"password=hunter2secret key {FAKE_KEY} "
    f"内网 192.168.1.5 地址 https://user:pass123@example.com/x")


class TestRedactUnit(unittest.TestCase):
    def test_placeholders_keep_semantics_values_gone(self):
        masked, findings = redact_sensitive_text(SECRET_TEXT)
        for value in ("bob@example.com", "13812345678",
                      "hunter2secret", FAKE_KEY, "192.168.1.5",
                      "pass123"):
            self.assertNotIn(value, masked)
        for placeholder in ("[email]", "[mobile]", "[api-key]",
                            "[private-ip]", "[redacted]"):
            self.assertIn(placeholder, masked)
        kinds = {f["kind"] for f in findings}
        self.assertTrue({"email", "cn_mobile", "password_assignment",
                         "api_key", "private_ip",
                         "url_credentials"} <= kinds)

    def test_idempotent_and_scan_clean_after(self):
        masked, _ = redact_sensitive_text(SECRET_TEXT)
        again, findings = redact_sensitive_text(masked)
        self.assertEqual(again, masked)
        self.assertEqual(findings, [])
        self.assertEqual(scan_sensitive_text([masked]), [])

    def test_normal_text_untouched(self):
        text = "点击保存按钮，等待页面跳转后确认结果"
        masked, findings = redact_sensitive_text(text)
        self.assertEqual(masked, text)
        self.assertEqual(findings, [])

    def test_batch_merge_counts(self):
        masked, findings = redact_sensitive_texts(
            ["a@b.com", "c@d.com 和 13812345678", ""])
        self.assertEqual(masked[2], "")
        by_kind = {f["kind"]: f["count"] for f in findings}
        self.assertEqual(by_kind, {"cn_mobile": 1, "email": 2})

    def test_notice_discloses_count(self):
        class C:
            provider, model = "bailian", "qwen3-vl-plus"
            base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
        note = privacy_notice(C(), 8, transcript=True, text_redacted=3)
        self.assertIn("3 sensitive-looking text value(s) pre-masked",
                      note)
        self.assertNotIn("pre-masked",
                         privacy_notice(C(), 8, transcript=True))


def _stub(prompts):
    class Stub:
        usage = {}

        def chat_with_images(self, paths, prompt, max_tokens=3000):
            prompts.append(prompt)
            return json.dumps([{"title": "登录", "detail": "输入邮箱",
                                "frame_index": 1, "click": None}])
    return Stub()


def _srt(path: Path):
    path.write_text(
        "1\n00:00:00,000 --> 00:00:05,000\n" + SECRET_TEXT + "\n",
        encoding="utf-8")
    return path


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestMaskedBeforePrompt(unittest.TestCase):
    def test_subtitle_secrets_never_reach_prompt_or_transcript(self):
        prompts = []
        with tempfile.TemporaryDirectory() as d:
            gen = generate_steps(DEMO, Path(d) / "work",
                                 client=_stub(prompts),
                                 subtitles=_srt(Path(d) / "n.srt"))
            joined = "\n".join(prompts)
            self.assertIn("[email]", joined)
            for value in ("bob@example.com", "hunter2secret",
                          FAKE_KEY, "13812345678"):
                self.assertNotIn(value, joined)
                self.assertNotIn(
                    value, json.dumps(gen["transcript"]))
            self.assertGreaterEqual(gen["text_redaction"]["total"], 5)
            self.assertTrue(any("pre-send text redaction" in w
                                for w in gen["warnings"]))
            # Masked transcript must not re-trigger the post scan.
            self.assertEqual(gen["sensitive_findings"], [])

    def test_opt_out_sends_verbatim_and_records_disabled(self):
        prompts = []
        with tempfile.TemporaryDirectory() as d:
            gen = generate_steps(DEMO, Path(d) / "work",
                                 client=_stub(prompts),
                                 subtitles=_srt(Path(d) / "n.srt"),
                                 redact_text=False)
            self.assertIn("bob@example.com", "\n".join(prompts))
            self.assertEqual(gen["text_redaction"],
                             {"enabled": False, "findings": [],
                              "total": 0})

    def test_ocr_text_masked_before_prompt(self):
        prompts = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch("rec2sop.ocr.ocr_available",
                           return_value=True), \
                mock.patch("rec2sop.ocr.ocr_frames",
                           return_value=[SECRET_TEXT] * 30):
            gen = generate_steps(DEMO, Path(d) / "work",
                                 client=_stub(prompts), use_ocr=True,
                                 use_subtitles=False)
            joined = "\n".join(prompts)
            self.assertIn("OCR", joined)
            self.assertNotIn("bob@example.com", joined)
            self.assertNotIn(FAKE_KEY, joined)
            self.assertGreater(gen["text_redaction"]["total"], 0)


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestCliEndToEnd(unittest.TestCase):
    def test_mock_run_json_and_output_masked(self):
        with tempfile.TemporaryDirectory() as d:
            out_dir = Path(d) / "out"
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), \
                    contextlib.redirect_stderr(stderr):
                code = main([str(DEMO), "--mock", "--quiet",
                             "--subtitles", str(_srt(Path(d) / "n.srt")),
                             "-o", str(out_dir)])
            self.assertEqual(code, 0, stderr.getvalue())
            data = json.loads(stdout.getvalue())
            self.assertGreaterEqual(data["text_redaction"]["total"], 5)
            for path in out_dir.rglob("*"):
                if path.is_file() and path.suffix in (".md", ".json"):
                    body = path.read_text(encoding="utf-8",
                                          errors="ignore")
                    self.assertNotIn("bob@example.com", body, path)
                    self.assertNotIn("hunter2secret", body, path)


if __name__ == "__main__":
    unittest.main()
