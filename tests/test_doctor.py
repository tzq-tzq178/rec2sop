import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rec2sop import doctor
from rec2sop.__main__ import main

_PROVIDER_ENVS = (
    "REC2SOP_PROVIDER", "REC2SOP_API_KEY", "REC2SOP_BASE_URL",
    "REC2SOP_MODEL", "REC2SOP_AUTH_HOOK", "DASHSCOPE_API_KEY",
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
    "GOOGLE_API_KEY", "OPENROUTER_API_KEY",
)


@contextlib.contextmanager
def clean_env(**overrides):
    """No provider env leaks in from the developer/CI machine."""
    with mock.patch.dict(os.environ):
        for name in _PROVIDER_ENVS:
            os.environ.pop(name, None)
        os.environ.update(overrides)
        yield


def tools_ok():
    return mock.patch.object(
        doctor, "_probe_tool",
        side_effect=lambda n: (f"/usr/bin/{n}", f"{n} version 6.1"))


def by_name(checks):
    return {c.name: c for c in checks}


class DoctorSecrets(unittest.TestCase):
    def test_key_and_url_credentials_never_echoed(self):
        env = {
            "REC2SOP_API_KEY": "fake-secret-key-12345",
            "REC2SOP_BASE_URL":
                "https://user:p4ssw0rd@example.com:8443/v1"
                "?token=tok-secret",
            "REC2SOP_MODEL": "some-vision-model",
        }
        with clean_env(**env), tools_ok():
            checks = doctor.run_checks(provider="custom")
            blob = doctor.render_text(checks, "0.0.0") + json.dumps(
                doctor.render_json(checks, "0.0.0"))
        for secret in ("fake-secret-key-12345", "p4ssw0rd",
                       "tok-secret", "user:"):
            self.assertNotIn(secret, blob)
        # Names and host are reported instead.
        self.assertIn("REC2SOP_API_KEY is set", blob)
        self.assertIn("https://example.com:8443", blob)
        self.assertIn("some-vision-model", blob)

    def test_unknown_provider_value_not_echoed(self):
        with clean_env(REC2SOP_PROVIDER="fake-secret-key-12345"), \
                tools_ok():
            checks = doctor.run_checks()
        blob = doctor.render_text(checks, "0.0.0")
        self.assertNotIn("fake-secret-key-12345", blob)
        self.assertEqual(by_name(checks)["provider"].status, "fail")
        self.assertEqual(doctor.exit_code(checks), 1)

    def test_auth_hook_spec_not_echoed(self):
        with clean_env(REC2SOP_AUTH_HOOK="mysecretmodule:sign"), \
                tools_ok():
            checks = doctor.run_checks()
        blob = doctor.render_text(checks, "0.0.0")
        self.assertNotIn("mysecretmodule", blob)
        self.assertEqual(by_name(checks)["credentials"].status, "ok")


class DoctorChecks(unittest.TestCase):
    def test_missing_ffmpeg_fails(self):
        with clean_env(), mock.patch.object(
                doctor.shutil, "which", return_value=None):
            checks = doctor.run_checks()
        found = by_name(checks)
        self.assertEqual(found["ffmpeg"].status, "fail")
        self.assertEqual(found["ffprobe"].status, "fail")
        self.assertIn("install ffmpeg", found["ffmpeg"].fix)
        # Mock removes the key requirement, not the ffmpeg one.
        self.assertEqual(found["mock"].status, "warn")
        self.assertEqual(doctor.exit_code(checks), 1)

    def test_missing_key_is_warn_not_fail(self):
        # Zero-key --mock is a supported first run, so a missing key
        # must not make doctor exit non-zero.
        with clean_env(), tools_ok():
            checks = doctor.run_checks()
        found = by_name(checks)
        self.assertEqual(found["credentials"].status, "warn")
        self.assertIn("REC2SOP_API_KEY", found["credentials"].detail)
        self.assertIn("DASHSCOPE_API_KEY", found["credentials"].detail)
        self.assertEqual(found["mock"].status, "ok")
        self.assertEqual(doctor.exit_code(checks), 0)

    def test_whitespace_key_counts_as_missing(self):
        with clean_env(REC2SOP_API_KEY="   "), tools_ok():
            checks = doctor.run_checks()
        self.assertEqual(by_name(checks)["credentials"].status, "warn")

    def test_provider_specific_key_env(self):
        with clean_env(OPENAI_API_KEY="fake"), tools_ok():
            checks = doctor.run_checks(provider="openai")
        creds = by_name(checks)["credentials"]
        self.assertEqual(creds.status, "ok")
        self.assertIn("OPENAI_API_KEY", creds.detail)

    def test_ollama_needs_no_key(self):
        with clean_env(), tools_ok():
            checks = doctor.run_checks(provider="ollama")
        self.assertEqual(by_name(checks)["credentials"].status, "ok")
        self.assertEqual(doctor.exit_code(checks), 0)

    def test_plain_http_with_key_fails(self):
        env = {"REC2SOP_API_KEY": "fake",
               "REC2SOP_BASE_URL": "http://example.com/v1",
               "REC2SOP_MODEL": "m"}
        with clean_env(**env), tools_ok():
            checks = doctor.run_checks(provider="custom")
        self.assertEqual(by_name(checks)["provider"].status, "fail")
        self.assertEqual(doctor.exit_code(checks), 1)

    def test_plain_http_loopback_with_key_ok(self):
        env = {"REC2SOP_API_KEY": "fake",
               "REC2SOP_BASE_URL": "http://127.0.0.1:11434/v1",
               "REC2SOP_MODEL": "m"}
        with clean_env(**env), tools_ok():
            checks = doctor.run_checks(provider="custom")
        self.assertEqual(by_name(checks)["provider"].status, "ok")

    def test_malformed_auth_hook_fails(self):
        with clean_env(REC2SOP_AUTH_HOOK="no-colon-here"), tools_ok():
            checks = doctor.run_checks()
        self.assertEqual(by_name(checks)["credentials"].status, "fail")

    def test_custom_without_env_warns(self):
        # A2: custom without REC2SOP_BASE_URL is now a hard error
        # (no silent DashScope fallback), so doctor reports fail.
        with clean_env(REC2SOP_API_KEY="fake"), tools_ok():
            checks = doctor.run_checks(provider="custom")
        provider = by_name(checks)["provider"]
        self.assertEqual(provider.status, "fail")
        self.assertIn("custom", provider.detail)

    def test_old_python_fails(self):
        self.assertEqual(doctor._check_python((3, 9, 18)).status,
                         "fail")
        self.assertEqual(doctor._check_python((3, 10, 0)).status,
                         "ok")

    def test_output_dir_checks(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with clean_env(), tools_ok():
                ok = doctor.run_checks(out=root / "new" / "sop-out")
                self.assertEqual(by_name(ok)["output"].status, "ok")
                a_file = root / "a-file"
                a_file.write_text("x", encoding="utf-8")
                bad = doctor.run_checks(out=a_file)
                self.assertEqual(by_name(bad)["output"].status,
                                 "fail")
                under_file = doctor.run_checks(out=a_file / "sub")
                self.assertEqual(
                    by_name(under_file)["output"].status, "fail")
            # The writability probe leaves nothing behind.
            self.assertEqual(
                sorted(p.name for p in root.iterdir()), ["a-file"])


class DoctorCli(unittest.TestCase):
    def run_cli(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(argv)
        return code, buf.getvalue()

    def test_cli_exit_zero_with_only_warn(self):
        with clean_env(), tools_ok():
            code, out = self.run_cli(["doctor"])
        self.assertEqual(code, 0)
        self.assertIn("[warn] credentials", out)
        self.assertIn("summary:", out)

    def test_cli_exit_one_on_fail(self):
        with clean_env(), mock.patch.object(
                doctor.shutil, "which", return_value=None):
            code, out = self.run_cli(["doctor"])
        self.assertEqual(code, 1)
        self.assertIn("[fail] ffmpeg", out)

    def test_cli_json(self):
        with clean_env(REC2SOP_API_KEY="fake-secret"), tools_ok():
            code, out = self.run_cli(
                ["doctor", "--provider", "openai", "--json"])
        self.assertEqual(code, 0)
        self.assertNotIn("fake-secret", out)
        report = json.loads(out)
        self.assertTrue(report["ok"])
        statuses = {c["name"]: c["status"]
                    for c in report["checks"]}
        self.assertEqual(statuses["credentials"], "ok")
        self.assertEqual(statuses["ffmpeg"], "ok")


if __name__ == "__main__":
    unittest.main()
