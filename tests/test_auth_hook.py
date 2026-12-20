"""REC2SOP_AUTH_HOOK: generic local auth injection (no static key).

Covers: spec parsing/loading errors fail fast, the hook mutates the
outgoing request, a returned response reader is honoured, hook-only
credentials count as credentials, and credentials (key or hook) are
refused over plain http to non-loopback endpoints.
"""
import json
import os
import sys
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rec2sop.vision import VisionClient, load_auth_hook

CLEAN_ENV = {k: v for k, v in os.environ.items()
             if not k.startswith("REC2SOP_")
             and k not in ("DASHSCOPE_API_KEY", "OPENAI_API_KEY",
                           "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
                           "GOOGLE_API_KEY", "OPENROUTER_API_KEY")}


def fake_module(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


class LoadAuthHookTest(unittest.TestCase):
    def tearDown(self):
        for name in list(sys.modules):
            if name.startswith("fake_hook"):
                del sys.modules[name]

    def test_loads_module_function(self):
        def hook(req):
            return None
        fake_module("fake_hook_ok", inject=hook)
        self.assertIs(load_auth_hook("fake_hook_ok:inject"), hook)

    def test_bad_spec_rejected(self):
        for spec in ("no-colon", ":inject", "module:", ""):
            with self.assertRaises(ValueError, msg=spec):
                load_auth_hook(spec)

    def test_missing_module_rejected(self):
        with self.assertRaises(ValueError) as cm:
            load_auth_hook("fake_hook_absent_xyz:inject")
        self.assertIn("PYTHONPATH", str(cm.exception))

    def test_missing_attribute_rejected(self):
        fake_module("fake_hook_empty")
        with self.assertRaises(ValueError):
            load_auth_hook("fake_hook_empty:inject")

    def test_non_callable_rejected(self):
        fake_module("fake_hook_value", inject="not-a-function")
        with self.assertRaises(ValueError):
            load_auth_hook("fake_hook_value:inject")


class AuthHookClientTest(unittest.TestCase):
    def setUp(self):
        seen = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                seen["auth"] = self.headers.get("X-Test-Auth")
                body = json.dumps({"ok": True}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.seen = seen
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever,
                         daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        for name in list(sys.modules):
            if name.startswith("fake_hook"):
                del sys.modules[name]

    def _client(self, hook, **kw):
        fake_module("fake_hook_client", inject=hook)
        env = dict(CLEAN_ENV,
                   REC2SOP_AUTH_HOOK="fake_hook_client:inject")
        with mock.patch.dict(os.environ, env, clear=True):
            return VisionClient(
                provider="custom", model="test-model",
                base_url=f"http://127.0.0.1:{self.port}/v1", **kw)

    def test_hook_injects_header_and_counts_as_credentials(self):
        def hook(req):
            req.add_header("X-Test-Auth", "injected")
            return None  # default JSON parsing
        client = self._client(hook)
        self.assertTrue(client.has_credentials())
        data = client._post_once(
            f"http://127.0.0.1:{self.port}/v1/chat/completions",
            b"{}", {"Content-Type": "application/json"})
        self.assertEqual(data, {"ok": True})
        self.assertEqual(self.seen["auth"], "injected")

    def test_hook_response_reader_honoured(self):
        def hook(req):
            def read(resp):
                return {"custom": json.loads(resp.read().decode())}
            return read
        client = self._client(hook)
        data = client._post_once(
            f"http://127.0.0.1:{self.port}/v1/chat/completions",
            b"{}", {"Content-Type": "application/json"})
        self.assertEqual(data, {"custom": {"ok": True}})

    def test_bad_hook_env_fails_at_construction(self):
        env = dict(CLEAN_ENV, REC2SOP_AUTH_HOOK="fake_hook_absent_xyz:f")
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ValueError):
                VisionClient(provider="bailian")

    def test_hook_refused_over_plain_http_non_loopback(self):
        def hook(req):
            return None
        fake_module("fake_hook_client", inject=hook)
        env = dict(CLEAN_ENV,
                   REC2SOP_AUTH_HOOK="fake_hook_client:inject")
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ValueError):
                VisionClient(provider="custom", model="test-model",
                             base_url="http://example.com/v1")

    def test_no_hook_no_key_no_credentials(self):
        with mock.patch.dict(os.environ, CLEAN_ENV, clear=True):
            client = VisionClient(provider="bailian")
        self.assertIsNone(client.auth_hook)
        self.assertFalse(client.has_credentials())


if __name__ == "__main__":
    unittest.main()
