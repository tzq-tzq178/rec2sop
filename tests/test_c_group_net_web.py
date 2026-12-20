"""C-group: connection-reset retry, timeout, non-loopback serve
hardening, redirect credential stripping."""
import io
import os
import unittest
import urllib.request
from contextlib import redirect_stderr
from unittest import mock

from rec2sop import web
from rec2sop.vision import VisionClient


def _client():
    with mock.patch.dict(os.environ, {}, clear=True):
        return VisionClient(provider="bailian", api_key="sk-test-123456",
                            max_retries=2)


class ConnectionResetRetryTest(unittest.TestCase):
    def test_reset_retried_then_succeeds(self):
        client = _client()
        calls = []

        def flaky(url, body, headers):
            calls.append(1)
            if len(calls) < 3:
                raise ConnectionResetError(104, "Connection reset by peer")
            return {"ok": True}

        client._post_once = flaky
        with mock.patch("rec2sop.vision.time.sleep", lambda s: None):
            out = client._post_with_retries(
                "https://dashscope.aliyuncs.com/v1/chat/completions",
                b"{}", {})
        self.assertEqual(out, {"ok": True})
        self.assertEqual(len(calls), 3)

    def test_reset_exhausted_human_error_no_errno(self):
        client = _client()
        client._post_once = mock.Mock(
            side_effect=ConnectionResetError(104, "Connection reset by peer"))
        with mock.patch("rec2sop.vision.time.sleep", lambda s: None):
            with self.assertRaises(RuntimeError) as cm:
                client._post_with_retries(
                    "https://dashscope.aliyuncs.com/v1/chat/completions",
                    b"{}", {})
        msg = str(cm.exception)
        self.assertIn("bailian", msg)
        self.assertIn("dashscope.aliyuncs.com", msg)
        self.assertNotIn("104", msg)
        self.assertNotIn("Errno", msg)
        self.assertEqual(client._post_once.call_count, 3)


class TimeoutTest(unittest.TestCase):
    def test_single_request_timeout_is_120(self):
        client = _client()
        seen = {}

        class FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class FakeOpener:
            def open(self, req, timeout=None):
                seen["timeout"] = timeout
                return FakeResp(b'{"ok": true}')

        client._opener = lambda: FakeOpener()
        client._post_once("https://api.example.com/v1/x", b"{}", {})
        self.assertEqual(seen["timeout"], 120)


class RedirectStripTest(unittest.TestCase):
    def _redirect(self, old, new):
        opener = VisionClient._opener()
        handler = next(h for h in opener.handlers
                       if isinstance(h, urllib.request.HTTPRedirectHandler))
        req = urllib.request.Request(
            old, method="POST", data=b"{}",
            headers={"Authorization": "Bearer x", "Cookie": "s=1",
                     "X-Api-Key": "k", "X-Custom-Auth": "c",
                     "X-Session-Token": "t",
                     "Content-Type": "application/json"})
        return handler.redirect_request(req, None, 302, "Found", {}, new)

    def test_cross_host_strips_all_credential_headers(self):
        new = self._redirect("https://api.example.com/v1/x",
                             "https://evil.example.net/collect")
        lowered = {k.lower() for k in new.headers}
        for h in ("authorization", "cookie", "x-api-key",
                  "x-custom-auth", "x-session-token"):
            self.assertNotIn(h, lowered)
        # (stdlib itself drops Content-Type on 302 POST->GET.)

    def test_same_host_other_port_strips(self):
        new = self._redirect("https://api.example.com:8443/v1/x",
                             "https://api.example.com:9443/v1/x")
        lowered = {k.lower() for k in new.headers}
        self.assertNotIn("authorization", lowered)
        self.assertNotIn("cookie", lowered)

    def test_same_origin_keeps(self):
        new = self._redirect("https://api.example.com/v1/x",
                             "https://api.example.com/v2/x")
        self.assertIn("Authorization", new.headers)


class NonLoopbackServeTest(unittest.TestCase):
    def test_short_token_refused_beyond_loopback(self):
        err = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), \
                redirect_stderr(err):
            code = web.serve(host="0.0.0.0", port=0, api_token="short")
        self.assertEqual(code, 2)
        self.assertIn("16", err.getvalue())

    def test_plaintext_warning_banner(self):
        # Long token passes the gate; stop before actually serving by
        # failing bind via a taken port is racy, so instead check the
        # banner helper directly.
        banner = web._non_loopback_warning("0.0.0.0")
        self.assertIn("plain HTTP", banner)
        self.assertIn("not encrypted", banner)


class GetAuthRateLimitTest(unittest.TestCase):
    def test_repeated_get_auth_failures_rate_limited(self):
        saved = (web._api_token, web._bind_host)
        web._api_token = "x" * 32
        web._bind_host = "0.0.0.0"
        with web._rate_lock:
            web._rate_hits.clear()
        try:
            handler = web.Handler.__new__(web.Handler)
            handler.headers = {}
            handler.client_address = ("203.0.113.9", 12345)
            codes = []
            handler._error = lambda code, msg: codes.append(code)
            from urllib.parse import urlparse
            parsed = urlparse("/api/config")
            for _ in range(40):
                handler._guard(parsed, "GET")
            self.assertIn(401, codes)
            self.assertIn(429, codes)
        finally:
            web._api_token, web._bind_host = saved
            with web._rate_lock:
                web._rate_hits.clear()


if __name__ == "__main__":
    unittest.main()
