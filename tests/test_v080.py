"""v0.8.0 Preview audit fixes (workorder v3.1).

P0-1 Pillow getdata deprecation; P0-2 temp-dir lifecycle
(SIGINT/SIGTERM/TTL/active-owner); P0-3 CSRF on every sensitive
endpoint with server-side rejection proof; P0-4 bundled offline
demo, no real-provider fallback, error canary scrubbing.
"""
import http.client
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from contextlib import redirect_stderr, redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rec2sop import web
from rec2sop.frames import _dhash_img
from rec2sop.preflight import scrub_error_text

CANARY = "CANARY-secret-meeting"


class _CountingMock:
    calls = 0
    usage = {"mock": True}

    def __init__(self, lang="zh"):
        pass

    def chat_with_images(self, paths, prompt, max_tokens=3000):
        type(self).calls += 1
        return json.dumps([{"title": "步骤", "detail": "操作",
                            "frame_index": 1, "click": None}])


class _CountingReal:
    calls = 0
    constructions = 0
    usage = {}
    provider = "stub"
    model = "stub"

    def __init__(self, *a, **kw):
        type(self).constructions += 1

    def has_credentials(self):
        return True

    def chat_with_images(self, paths, prompt, max_tokens=3000):
        type(self).calls += 1
        return json.dumps([{"title": "步骤", "detail": "操作",
                            "frame_index": 1, "click": None}])


class _ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved = (web._api_token, web._cors_origin,
                      web._force_mock, web._bind_host,
                      web.MockVisionClient, web.VisionClient)
        web._api_token = None
        web._cors_origin = None
        web._force_mock = True
        web._bind_host = "127.0.0.1"
        web.MockVisionClient = _CountingMock
        web.VisionClient = _CountingReal
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever,
                         daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        web.cleanup_all_jobs()
        (web._api_token, web._cors_origin, web._force_mock,
         web._bind_host, web.MockVisionClient,
         web.VisionClient) = cls._saved

    def setUp(self):
        _CountingMock.calls = 0
        _CountingReal.calls = 0
        _CountingReal.constructions = 0
        web._csrf_rejections.clear()
        with web._rate_lock:
            web._rate_hits.clear()

    def req(self, method, path, body=b"", headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                          timeout=30)
        hdrs = {"Host": host or f"127.0.0.1:{self.port}"}
        hdrs.update(headers or {})
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def legit(self, origin_host="127.0.0.1"):
        shown = f"[{origin_host}]" if ":" in origin_host else origin_host
        return {"X-Rec2SOP-Request": "1",
                "Origin": f"http://{shown}:{self.port}",
                "Sec-Fetch-Site": "same-origin"}

    def seed_job(self):
        from PIL import Image
        work = web._new_job_dir()
        frame = work / "frame_0001.jpg"
        Image.new("RGB", (320, 200), (240, 240, 240)).save(frame)
        jid = "b" * 16
        with web._jobs_lock:
            web._jobs[jid] = {
                "dir": work, "frames": [frame], "timestamps": [0.0],
                "steps": [{"title": "A", "detail": "do it",
                           "frame_index": 1}],
                "lang": "zh", "quality": None, "usage": {},
                "warnings": [], "created": time.time()}
        return jid, work


class TestPillowCompat(unittest.TestCase):
    def test_dhash_no_deprecation_warning(self):
        from PIL import Image
        img = Image.linear_gradient("L").resize((64, 64))
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            self.assertIsInstance(_dhash_img(img, 16), int)


class TestLoopbackParsing(unittest.TestCase):
    def test_loopback_forms_equivalent(self):
        for host in ("localhost", "LOCALHOST", "127.0.0.1",
                     "127.0.0.2", "::1"):
            self.assertTrue(web._is_loopback_hostname(host), host)
        for host in ("localhost.evil.example", "evil.example",
                     "0x7f000001", "127.1", "0.0.0.0", "::",
                     "192.168.1.1", "", None):
            self.assertFalse(web._is_loopback_hostname(host), host)

    def test_host_header_parsing_rejects_hostile(self):
        self.assertEqual(web._parse_host_header("[::1]:8765"),
                         ("::1", 8765))
        self.assertEqual(web._parse_host_header("localhost:8765"),
                         ("localhost", 8765))
        for bad in ("evil.example@127.0.0.1", "127.0.0.1#x",
                    "127.0.0.1/path", "http://127.0.0.1",
                    "[::1", "127.0.0.1:99999", "127.0.0.1:abc",
                    "127.0.0.1:8765:1", "", None):
            self.assertIsNone(web._parse_host_header(bad), bad)

    def test_origin_parsing_rejects_hostile(self):
        self.assertEqual(web._parse_origin("http://[::1]:8765"),
                         ("http", "::1", 8765))
        for bad in ("http://user@127.0.0.1:8765",
                    "http://127.0.0.1:8765/path",
                    "http://127.0.0.1:8765?x=1",
                    "http://127.0.0.1:8765#x",
                    "null", "file:///etc/passwd", "", None):
            self.assertIsNone(web._parse_origin(bad), bad)


class TestCsrf(_ServerCase):
    def test_cross_site_matrix_rejected_zero_model_calls(self):
        jid, work = self.seed_job()
        endpoints = [
            ("POST", "/api/jobs?filename=x.mp4&mock=1"),
            ("POST", "/api/demo"),
            ("POST", f"/api/jobs/{jid}/quality"),
            ("POST", f"/api/jobs/{jid}/export"),
            ("DELETE", f"/api/jobs/{jid}"),
        ]
        attacks = [
            # cross-site form (urlencoded), no custom header
            {"Origin": "https://evil.example",
             "Content-Type": "application/x-www-form-urlencoded",
             "Sec-Fetch-Site": "cross-site"},
            # cross-site multipart form
            {"Origin": "https://evil.example",
             "Content-Type": "multipart/form-data; boundary=x",
             "Sec-Fetch-Site": "cross-site"},
            # fetch no-cors shape: simple request, opaque response
            {"Origin": "https://evil.example",
             "Content-Type": "text/plain",
             "Sec-Fetch-Site": "cross-site"},
            # custom header but missing Origin
            {"X-Rec2SOP-Request": "1"},
            # custom header, other local port's origin
            {"X-Rec2SOP-Request": "1",
             "Origin": f"http://127.0.0.1:{self.port + 1}"},
            # userinfo / malformed origins
            {"X-Rec2SOP-Request": "1",
             "Origin": f"http://evil.example@127.0.0.1:{self.port}"},
            {"X-Rec2SOP-Request": "1", "Origin": "null"},
            # loopback origin but Sec-Fetch-Site says cross-site
            {"X-Rec2SOP-Request": "1",
             "Origin": f"http://127.0.0.1:{self.port}",
             "Sec-Fetch-Site": "cross-site"},
        ]
        before_dirs = set(Path(tempfile.gettempdir()).glob(
            "rec2sop-job-*"))
        with web._jobs_lock:
            before_jobs = set(web._jobs)
        for method, path in endpoints:
            for headers in attacks:
                status, _ = self.req(method, path, body=b"x=1",
                                     headers=headers)
                self.assertEqual(status, 403, (method, path, headers))
        # Server-side proof (no-cors browser response is opaque):
        self.assertEqual(_CountingMock.calls, 0)
        self.assertEqual(_CountingReal.calls, 0)
        self.assertEqual(len(web._csrf_rejections),
                         len(endpoints) * len(attacks))
        with web._jobs_lock:
            self.assertEqual(set(web._jobs), before_jobs)
        self.assertTrue(work.is_dir())  # DELETE attack did not delete
        after_dirs = set(Path(tempfile.gettempdir()).glob(
            "rec2sop-job-*"))
        self.assertEqual(after_dirs - before_dirs, set())
        web.cleanup_all_jobs()

    def test_legit_ui_flow_all_loopback_forms(self):
        status, body = self.req("POST", "/api/demo", headers={
            **self.legit("localhost"),
            "Content-Type": "application/json"},
            host=f"localhost:{self.port}")
        self.assertEqual(status, 200, body[:200])
        job = json.loads(body)
        jid = job["job_id"]
        for origin_host in ("127.0.0.1", "localhost", "::1"):
            shown = (f"[{origin_host}]" if ":" in origin_host
                     else origin_host)
            status, _ = self.req(
                "POST", f"/api/jobs/{jid}/quality",
                body=json.dumps({"steps": job["steps"]}).encode(),
                headers={**self.legit(origin_host),
                         "Content-Type": "application/json"},
                host=f"{shown}:{self.port}")
            self.assertEqual(status, 200, origin_host)
        status, data = self.req(
            "POST", f"/api/jobs/{jid}/export",
            body=json.dumps({"format": "md",
                             "steps": job["steps"]}).encode(),
            headers={**self.legit(),
                     "Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertTrue(data.startswith(b"PK"))  # md downloads as zip
        status, _ = self.req("DELETE", f"/api/jobs/{jid}",
                             headers=self.legit())
        self.assertEqual(status, 200)

    def test_rate_limit_and_concurrency(self):
        with mock.patch.object(web, "RATE_CREATION_PER_MIN", 2):
            for _ in range(2):
                status, _ = self.req(
                    "POST", "/api/jobs?filename=evil.exe&mock=1",
                    body=b"x", headers=self.legit())
                self.assertEqual(status, 400)
            status, body = self.req(
                "POST", "/api/jobs?filename=evil.exe&mock=1",
                body=b"x", headers=self.legit())
            self.assertEqual(status, 429)
            self.assertIn(b"rate limit", body)
        with web._rate_lock:
            web._rate_hits.clear()
        acquired = [web._creation_semaphore.acquire(blocking=False)
                    for _ in range(web.MAX_CONCURRENT_CREATIONS)]
        try:
            status, body = self.req("POST", "/api/demo",
                                    headers=self.legit())
            self.assertEqual(status, 429)
            self.assertIn(b"concurrent", body)
        finally:
            for ok in acquired:
                if ok:
                    web._creation_semaphore.release()

    def test_non_loopback_without_token_fails_closed(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            err = io.StringIO()
            with redirect_stderr(err):
                code = web.serve(host="0.0.0.0", port=0)
            self.assertEqual(code, 2)
            self.assertIn("refusing to bind", err.getvalue())


class TestTempLifecycle(unittest.TestCase):
    def _dir_with_marker(self, root, pid, heartbeat):
        d = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=root))
        (d / web.OWNER_MARKER).write_text(json.dumps(
            {"pid": pid, "created": heartbeat,
             "heartbeat": heartbeat}))
        (d / "input.mp4").write_bytes(b"secret")
        return d

    def test_ttl_sweep_active_vs_stale(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            stale = self._dir_with_marker(
                td, 99999999, now - web.TEMP_RETENTION_SECONDS - 10)
            active = self._dir_with_marker(td, os.getpid(), now)
            expired_owner = self._dir_with_marker(
                td, os.getpid(),
                now - web.TEMP_RETENTION_SECONDS - 10)
            fresh_dead = self._dir_with_marker(td, 99999999, now)
            no_marker = Path(tempfile.mkdtemp(
                prefix="rec2sop-job-", dir=td))
            old = now - web.TEMP_RETENTION_SECONDS - 10
            os.utime(no_marker, (old, old))
            removed = web.cleanup_stale_temp_dirs(now=now, root=Path(td))
            # R1: live owner pid + stale heartbeat is within the
            # bounded grace, not swept (was removed=3 pre-R1).
            # F-02: missing marker is not proof of expiry either;
            # bounded recovery keeps it (was swept pre-F-02).
            self.assertEqual(removed, 1)
            self.assertFalse(stale.exists())
            self.assertTrue(expired_owner.exists())
            self.assertTrue(no_marker.exists())
            self.assertTrue(active.exists())       # never误删活跃
            self.assertTrue(fresh_dead.exists())   # within retention

    def test_cleanup_all_and_task_failure(self):
        work = web._new_job_dir()
        (work / "input.mp4").write_bytes(b"x")
        web.cleanup_all_jobs()
        self.assertFalse(work.exists())
        # task failure path removes the work dir
        work = web._new_job_dir()
        bad = work / "input.mp4"
        bad.write_bytes(b"not a video")
        with self.assertRaises(Exception):
            web._create_job(bad, work, "input.mp4", mock=True,
                            lang="zh")
        self.assertFalse(work.exists())


class TestDemoAndCanary(_ServerCase):
    def test_bundled_demo_inside_package(self):
        demo = web._demo_video()
        self.assertIsNotNone(demo)
        self.assertTrue(demo.is_file())
        self.assertIn("rec2sop", demo.parts)

    def test_demo_missing_or_corrupt_never_calls_real_provider(self):
        with mock.patch.object(web, "_demo_video", return_value=None):
            status, body = self.req("POST", "/api/demo",
                                    headers=self.legit())
            self.assertEqual(status, 404)
            self.assertIn(b"no model call", body)
        with tempfile.TemporaryDirectory() as td:
            corrupt = Path(td) / f"{CANARY}.mp4"
            corrupt.write_bytes(b"garbage")
            with mock.patch.object(web, "_demo_video",
                                   return_value=corrupt):
                status, body = self.req("POST", "/api/demo",
                                        headers=self.legit())
            self.assertIn(status, (400, 500))
            self.assertNotIn(CANARY.encode(), body)
            self.assertNotIn(td.encode(), body)
        self.assertEqual(_CountingReal.calls, 0)
        self.assertEqual(_CountingReal.constructions, 0)

    def test_error_canary_scrubbed(self):
        # BUG-02 policy: the error may name the user's own file
        # (they typed it), but never its absolute path. The export
        # and CLI checks below keep the canary fully scrubbed.
        status, body = self.req(
            "POST",
            f"/api/jobs?filename={CANARY}.mp4&mock=1",
            body=b"garbage", headers=self.legit())
        self.assertIn(status, (400, 500))
        self.assertIn(f"{CANARY}.mp4".encode(), body)
        self.assertNotIn(b"<file>", body)
        jid, _ = self.seed_job()
        status, body = self.req(
            "POST", f"/api/jobs/{jid}/export",
            body=json.dumps({"format": CANARY}).encode(),
            headers={**self.legit(),
                     "Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertNotIn(CANARY.encode(), body)
        web.cleanup_all_jobs()
        # CLI error path
        from rec2sop.__main__ import main
        with tempfile.TemporaryDirectory() as td:
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = main(["check", str(Path(td) / f"{CANARY}.json")])
            self.assertEqual(code, 2)
            self.assertNotIn(CANARY, err.getvalue())
            self.assertNotIn(td, err.getvalue())
        self.assertNotIn(CANARY, scrub_error_text(
            f"failed /home/user/{CANARY}.mp4 badly"))


@unittest.skipUnless(os.name == "posix", "signal test is POSIX")
class TestSignalCleanup(unittest.TestCase):
    def _run_signal(self, sig):
        with tempfile.TemporaryDirectory() as td:
            env = {**os.environ, "TMPDIR": td,
                   "PYTHONPATH": str(ROOT)}
            env.pop("REC2SOP_API_KEY", None)
            proc = subprocess.Popen(
                [sys.executable, "-m", "rec2sop", "serve", "--mock",
                 "--port", "0"],
                cwd=td, env=env, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8")
            try:
                line = proc.stdout.readline()
                self.assertIn("rec2sop web UI", line)
                port = int(re.search(r":(\d+)\s", line).group(1))
                conn = http.client.HTTPConnection("127.0.0.1", port,
                                                  timeout=60)
                conn.request("POST", "/api/demo", body=b"", headers={
                    "Host": f"127.0.0.1:{port}",
                    "Origin": f"http://127.0.0.1:{port}",
                    "X-Rec2SOP-Request": "1"})
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200, resp.read()[:200])
                conn.close()
                leftovers = list(Path(td).glob("rec2sop-job-*"))
                self.assertTrue(leftovers, "job dir should exist")
                proc.send_signal(sig)
                proc.wait(timeout=30)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(
                    list(Path(td).glob("rec2sop-job-*")), [])
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def test_sigterm_cleans_temp_dirs(self):
        self._run_signal(signal.SIGTERM)

    def test_sigint_cleans_temp_dirs(self):
        self._run_signal(signal.SIGINT)


class TestVersionAlignment(unittest.TestCase):
    def test_version_single_source(self):
        from rec2sop import __version__
        self.assertEqual(__version__, "0.8.1")
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('version = "0.8.1"', pyproject)
        self.assertIn("Pillow>=10,<14", pyproject)
        manifest = json.loads(
            (ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], "0.8.1")


if __name__ == "__main__":
    unittest.main()


def tearDownModule():
    # Web jobs live in %TEMP%/rec2sop-job-*; without this the suite
    # leaves dozens of job dirs behind (78 observed in /tmp).
    from rec2sop import web
    web.cleanup_all_jobs()
