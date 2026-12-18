"""Config whitespace: forgive copy-paste padding, reject blanks early.

Real-user probes (2026-12-19 guard round): --model "   " and
REC2SOP_MODEL="   " passed the pre-extraction client probe, extracted
frames, and only failed at the paid model call; a base URL with a
space in the host failed the same late way with a raw urllib error;
REC2SOP_PROVIDER=" bailian " was reported as an unknown provider.
"""
import os
import unittest
from unittest import mock

from rec2sop.doctor import _check_provider
from rec2sop.vision import VisionClient, resolve_provider

CLEAN = {k: v for k, v in os.environ.items()
         if not k.startswith("REC2SOP_")
         and k not in ("DASHSCOPE_API_KEY", "OPENAI_API_KEY",
                       "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
                       "GOOGLE_API_KEY", "OPENROUTER_API_KEY")}


def client(**kw):
    with mock.patch.dict(os.environ, CLEAN, clear=True):
        return VisionClient(**kw)


class ConfigWhitespace(unittest.TestCase):
    def test_provider_padding_forgiven(self):
        self.assertEqual(resolve_provider(" Bailian ").name, "bailian")
        with mock.patch.dict(os.environ,
                             {**CLEAN, "REC2SOP_PROVIDER": " openai "},
                             clear=True):
            self.assertEqual(resolve_provider(None).name, "openai")

    def test_whitespace_model_rejected_before_extraction(self):
        with self.assertRaisesRegex(ValueError, "model name is empty"):
            client(model="   ")
        with mock.patch.dict(os.environ,
                             {**CLEAN, "REC2SOP_MODEL": "  "},
                             clear=True):
            with self.assertRaisesRegex(ValueError,
                                        "model name is empty"):
                VisionClient()

    def test_model_and_key_padding_stripped(self):
        c = client(model=" qwen3-vl-plus ", api_key=" dummy-key ")
        self.assertEqual(c.model, "qwen3-vl-plus")
        self.assertEqual(c.api_key, "dummy-key")

    def test_base_url_inner_whitespace_rejected_no_echo(self):
        with self.assertRaises(ValueError) as cm:
            client(base_url="https://exa mple.com/v1?token=secret123")
        self.assertNotIn("secret123", str(cm.exception))
        self.assertNotIn("exa mple", str(cm.exception))

    def test_base_url_padding_stripped(self):
        c = client(base_url=" https://example.com/v1/ ")
        self.assertEqual(c.base_url, "https://example.com/v1")

    def test_doctor_flags_whitespace_model_and_url(self):
        with mock.patch.dict(os.environ,
                             {**CLEAN, "REC2SOP_MODEL": "   "},
                             clear=True):
            checks = _check_provider(None)
        self.assertEqual(checks[0].status, "fail")
        self.assertIn("REC2SOP_MODEL", checks[0].fix)
        with mock.patch.dict(
                os.environ,
                {**CLEAN,
                 "REC2SOP_BASE_URL": "https://exa mple.com/v1"},
                clear=True):
            checks = _check_provider(None)
        self.assertEqual(checks[0].status, "fail")
        self.assertNotIn("exa mple", checks[0].detail)


if __name__ == "__main__":
    unittest.main()
