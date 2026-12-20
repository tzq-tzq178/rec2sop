"""BUG-01/02 regression: preview failure isolation + error scrub.

WKBD Windows black-box (2026-12-21): serve --mock POST /api/preview
400'd on every video and afterwards /api/jobs stayed 400 until
restart; error text showed literal <file>/<path> placeholders.
"""
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from rec2sop import web
from rec2sop.preflight import scrub_error_text

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo.mp4"


class TestScrubKeepsFilename(unittest.TestCase):
    def test_relative_path_keeps_basename(self):
        msg = scrub_error_text(
            r"cannot read fake_text.mp4 as a video: "
            r"fixtures\fake_text.mp4: Invalid data found")
        self.assertIn("fake_text.mp4", msg)
        self.assertNotIn("<file>", msg)
        self.assertNotIn("fixtures", msg)

    def test_bare_filename_kept(self):
        msg = scrub_error_text(
            "cannot read short1s.mp4 as a video "
            "(corrupt file, or no video stream?)")
        self.assertIn("short1s.mp4", msg)
        self.assertNotIn("<file>", msg)

    def test_absolute_paths_still_scrubbed(self):
        for raw in (r"failed C:\Users\bob\secret-meeting.mp4 badly",
                    "failed /home/bob/secret-meeting.mp4 badly",
                    r"failed \\server\share\secret-meeting.mp4 badly"):
            msg = scrub_error_text(raw)
            self.assertNotIn("secret-meeting", msg, raw)
            self.assertNotIn("bob", msg, raw)
            self.assertIn("<path>", msg, raw)

    def test_sensitive_values_still_redacted(self):
        msg = scrub_error_text(
            "cannot read demo.mp4 for alice@example.com")
        self.assertIn("demo.mp4", msg)
        self.assertNotIn("alice@example.com", msg)


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestPreviewFailureIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever,
                         daemon=True).start()
        cls.real_prepare = staticmethod(web.prepare_send)
        cls.real_delays = getattr(
            web, "_CANNOT_READ_RETRY_DELAYS", None)
        if cls.real_delays is not None:
            web._CANNOT_READ_RETRY_DELAYS = (0, 0)

    @classmethod
    def tearDownClass(cls):
        web.prepare_send = cls.real_prepare
        if cls.real_delays is not None:
            web._CANNOT_READ_RETRY_DELAYS = cls.real_delays
        cls.httpd.shutdown()
        web.cleanup_all_jobs()

    def tearDown(self):
        web.prepare_send = self.real_prepare

    def _req(self, method, path, body=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=body,
            method=method)
        req.add_header("X-Rec2SOP-Request", "1")
        req.add_header("Origin", f"http://127.0.0.1:{self.port}")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_transient_cannot_read_preview_recovers(self):
        # Windows AV/indexer transiently locking the fresh upload
        # makes ffprobe fail once; preview must retry, not 400.
        calls = {"n": 0}

        def flaky(video, work, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError(
                    "cannot read input.mp4 as a video "
                    "(corrupt file, or no video stream?)")
            return self.real_prepare(video, work, **kw)

        web.prepare_send = flaky
        status, body = self._req(
            "POST", "/api/preview?filename=demo.mp4&mock=1&lang=zh",
            body=DEMO.read_bytes())
        self.assertEqual(status, 200, body[:300])
        pid = json.loads(body)["preview_id"]
        self._req("DELETE", f"/api/previews/{pid}")

    def test_preview_failure_then_jobs_still_works(self):
        def always_bad(video, work, **kw):
            raise RuntimeError(
                "cannot read input.mp4 as a video "
                "(corrupt file, or no video stream?)")

        web.prepare_send = always_bad
        status, body = self._req(
            "POST", "/api/preview?filename=demo.mp4&mock=1&lang=zh",
            body=DEMO.read_bytes())
        self.assertEqual(status, 400, body[:300])
        # error names the user's file, not a placeholder/internal name
        self.assertIn(b"demo.mp4", body)
        self.assertNotIn(b"<file>", body)
        web.prepare_send = self.real_prepare
        # shared state must be clean: semaphore balanced, no preview.
        # The handler releases the semaphore in finally AFTER the
        # error response is sent, so poll briefly instead of
        # asserting immediately (Windows acceptance 2026-12-21:
        # intermittent 1 != 2 race).
        import time as _time
        deadline = _time.time() + 5
        while (_time.time() < deadline
               and web._creation_semaphore._value
               != web.MAX_CONCURRENT_CREATIONS):
            _time.sleep(0.02)
        self.assertEqual(web._creation_semaphore._value,
                         web.MAX_CONCURRENT_CREATIONS)
        with web._jobs_lock:
            self.assertEqual(web._previews, {})
        status, body = self._req(
            "POST", "/api/jobs?filename=demo.mp4&mock=1&lang=zh",
            body=DEMO.read_bytes())
        self.assertEqual(status, 200, body[:300])

    def test_pending_removal_never_deletes_live_dir(self):
        # A failed removal is retried later; if the temp name was
        # reused by a live job dir (in _active_dirs), the retry must
        # not delete the live dir out from under the job.
        work = web._new_job_dir()
        try:
            with web._active_dirs_lock:
                web._pending_removals.add(work)
            web._retry_pending_removals()
            self.assertTrue(work.is_dir())
            with web._active_dirs_lock:
                self.assertNotIn(work, web._pending_removals)
        finally:
            web._remove_job_dir(work)

    def test_favicon_not_404(self):
        status, _ = self._req("GET", "/favicon.ico")
        self.assertIn(status, (200, 204))


if __name__ == "__main__":
    unittest.main()
