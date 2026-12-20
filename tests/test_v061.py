"""v0.6.1: security-audit fixes (round 4).

Covers: template file-read via HTTP export, query-token scope,
DNS-rebinding Host guard, JSON body cap, step validation, security
headers, plaintext-http key refusal, cross-host redirect credential
stripping, unknown-provider rejection, malformed-step export hardening.
"""
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rec2sop import web
from rec2sop.export import export_html
from rec2sop.vision import PROVIDER_NAMES, VisionClient, resolve_provider


class WebSecurityTest(unittest.TestCase):
    def setUp(self):
        web._api_token = "s3cret"
        web._cors_origin = None
        web._force_mock = True
        web._bind_host = "127.0.0.1"
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever,
                         daemon=True).start()
        code, _, body = self._req("/api/demo?lang=zh", method="POST",
                                  body=b"", token="s3cret")
        self.assertEqual(code, 200, body[:200])
        self.job = json.loads(body)

    def tearDown(self):
        self._req(f"/api/jobs/{self.job['job_id']}", method="DELETE",
                  token="s3cret")
        self.httpd.shutdown()
        web._api_token = None
        web._cors_origin = None
        web._force_mock = False
        web._bind_host = "127.0.0.1"

    def _req(self, path, method="GET", body=None, token=None, headers=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method,
            data=body)
        req.add_header("X-Rec2SOP-Request", "1")
        req.add_header("Origin", f"http://127.0.0.1:{self.port}")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_template_file_path_rejected_over_http(self):
        # CLI accepts a template file; HTTP must not (arbitrary read).
        code, _, body = self._req(
            f"/api/jobs/{self.job['job_id']}/export", method="POST",
            body=json.dumps({"format": "md",
                             "template": "/etc/hostname"}).encode(),
            token="s3cret")
        self.assertEqual(code, 400)
        code, _, _ = self._req(
            f"/api/jobs/{self.job['job_id']}/export", method="POST",
            body=json.dumps({"format": "md",
                             "template": "tutorial"}).encode(),
            token="s3cret")
        self.assertEqual(code, 200)

    def test_query_token_only_for_frames(self):
        self.assertEqual(
            self._req("/api/config?token=s3cret")[0], 401)
        code, _, body = self._req(
            f"/api/jobs/{self.job['job_id']}/frames/1.jpg?token=s3cret")
        self.assertEqual(code, 200)
        self.assertTrue(body.startswith(b"\xff\xd8"))  # JPEG

    def test_dns_rebinding_host_rejected(self):
        code, _, _ = self._req("/api/config", token="s3cret",
                               headers={"Host": "evil.example.com"})
        self.assertEqual(code, 403)
        code, _, _ = self._req("/", headers={"Host": "evil.example.com"})
        self.assertEqual(code, 403)

    def test_security_headers_and_csp(self):
        code, headers, _ = self._req("/")
        self.assertEqual(code, 200)
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'",
                      headers.get("Content-Security-Policy", ""))

    def test_malformed_steps_rejected_not_500(self):
        # ([] means "use the job's steps", by design)
        for steps in (["nope"], [{"title": 123}],
                      [{"title": "x" * 20001}]):
            code, _, _ = self._req(
                f"/api/jobs/{self.job['job_id']}/export", method="POST",
                body=json.dumps({"format": "html",
                                 "steps": steps}).encode(),
                token="s3cret")
            self.assertEqual(code, 400, steps if len(str(steps)) < 60
                             else "oversized")

    def test_json_body_cap(self):
        code, _, _ = self._req(
            f"/api/jobs/{self.job['job_id']}/quality", method="POST",
            body=b" " * (web.MAX_JSON_BODY + 1), token="s3cret")
        self.assertEqual(code, 413)


class VisionSecurityTest(unittest.TestCase):
    def test_plain_http_with_key_refused(self):
        with self.assertRaises(ValueError):
            VisionClient(provider="custom",
                         base_url="http://example.com/v1",
                         api_key="sk-test")
        # loopback http (Ollama) and https stay fine
        VisionClient(provider="ollama")
        VisionClient(provider="custom", model="m",
                     base_url="https://example.com/v1", api_key="sk-test")
        VisionClient(provider="custom", model="m",
                     base_url="http://127.0.0.1:9999/v1", api_key="sk-test")
        with self.assertRaises(ValueError):
            VisionClient(provider="custom", base_url="ftp://example.com")

    def test_unknown_provider_rejected(self):
        # Every preset is a public --provider choice; anything else
        # is rejected with the full list, never silently accepted.
        from rec2sop.vision import PROVIDERS
        self.assertEqual(set(PROVIDER_NAMES), set(PROVIDERS))
        with self.assertRaises(ValueError):
            resolve_provider("no-such-provider")

    def test_redirect_strips_credentials_cross_host(self):
        opener = VisionClient._opener()
        handler = next(h for h in opener.handlers
                       if isinstance(h, urllib.request.HTTPRedirectHandler))
        req = urllib.request.Request(
            "https://api.example.com/v1/chat/completions", method="POST",
            data=b"{}", headers={"Authorization": "Bearer sk-test",
                                 "X-Api-Key": "sk-test",
                                 "Content-Type": "application/json"})
        same = handler.redirect_request(
            req, None, 302, "Found", {},
            "https://api.example.com/v2/chat/completions")
        self.assertIn("Authorization", same.headers)
        cross = handler.redirect_request(
            req, None, 302, "Found", {},
            "https://evil.example.net/collect")
        lowered = {k.lower() for k in cross.headers}
        self.assertNotIn("authorization", lowered)
        self.assertNotIn("x-api-key", lowered)


class ExportHardeningTest(unittest.TestCase):
    def test_malformed_step_fields_do_not_crash(self):
        frames = sorted((ROOT / "examples" / "sop-out" / "frames")
                        .glob("*.jpg")) or \
            sorted((ROOT / "examples" / "sop-out" / "screenshots")
                   .glob("*.jpg"))
        if not frames:
            self.skipTest("no example frames")
        steps = [{"title": "t", "detail": "d", "frame_index": "junk",
                  "timestamp": "junk", "redactions": "junk",
                  "click": {"x": "junk", "y": 0}}]
        out = export_html(frames, steps)
        self.assertIn(b"<h2>", out)


if __name__ == "__main__":
    unittest.main()


def tearDownModule():
    # Web jobs live in %TEMP%/rec2sop-job-*; without this the suite
    # leaves dozens of job dirs behind (78 observed in /tmp).
    from rec2sop import web
    web.cleanup_all_jobs()
