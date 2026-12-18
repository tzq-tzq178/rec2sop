"""Seed must-fix group 2 (astra audit + doubao cross-check):
edit invalidation W10/Q06, export lease W04, truthful deletion W01."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rec2sop import web
from rec2sop.quality import evaluate_quality


class EditInvalidationTest(unittest.TestCase):
    def test_quality_reclassifies_stale_verified(self):
        # Q06: step claims verified but text was edited to name an
        # entity absent from evidence; re-check must not reuse it.
        steps = [{"title": "进入9号会议室",
                  "detail": "点击进入9号会议室确认",
                  "frame_index": 1, "timestamp": 0.0,
                  "evidence": {"frame_index": 1,
                               "timestamp_s": 0.0},
                  "status": "verified",
                  "status_reasons": ["old"]}]
        q = evaluate_quality(steps, frame_count=1,
                             frame_timestamps=[0.0],
                             ocr_texts=["2号会议室"])
        self.assertEqual(q["step_status"]["verified"]["count"], 0)
        self.assertEqual(q["step_status"]["conflict"]["count"], 1)

    def test_quality_without_ocr_degrades_verified(self):
        steps = [{"title": "进入2号会议室",
                  "detail": "点击进入2号会议室确认",
                  "frame_index": 1, "timestamp": 0.0,
                  "evidence": {"frame_index": 1,
                               "timestamp_s": 0.0},
                  "status": "verified"}]
        q = evaluate_quality(steps, frame_count=1,
                             frame_timestamps=[0.0])
        self.assertEqual(q["step_status"]["verified"]["count"], 0)
        self.assertEqual(q["step_status"]["pending"]["count"], 1)

    def test_frontend_edit_invalidation_wired(self):
        html = web.INDEX_HTML
        self.assertIn("function markEdited", html)
        self.assertIn("旧质量评分已失效", html)
        self.assertIn("markEdited(s); refreshBadge()", html)
        self.assertIn("invalidateQuality(); render(); persist()",
                      html)


class ExportLeaseTest(unittest.TestCase):
    def setUp(self):
        with web._jobs_lock:
            self.saved = dict(web._jobs)
            web._jobs.clear()

    def tearDown(self):
        with web._jobs_lock:
            web._jobs.clear()
            web._jobs.update(self.saved)

    def _job(self, td, name, created, in_use=0):
        d = Path(td) / name
        d.mkdir()
        job = {"dir": d, "created": created}
        if in_use:
            job["in_use"] = in_use
        return job

    def test_eviction_skips_in_use_ttl_and_cap(self):
        with tempfile.TemporaryDirectory() as td:
            now = time.time()
            with web._jobs_lock:
                web._jobs["a" * 16] = self._job(
                    td, "leased", now - web.JOB_TTL_SECONDS - 10,
                    in_use=1)
                for i in range(web.MAX_JOBS + 2):
                    web._jobs[f"{i:016x}"] = self._job(
                        td, f"j{i}", now + i)
                web._evict_jobs(now=now + 100)
                # leased job survives TTL + cap; cap enforced on rest
                self.assertIn("a" * 16, web._jobs)
                self.assertTrue((Path(td) / "leased").exists())
                self.assertEqual(len(web._jobs), web.MAX_JOBS)
                # lease released -> next sweep evicts it (TTL)
                web._jobs["a" * 16]["in_use"] = 0
                web._evict_jobs(now=now + 100)
                self.assertNotIn("a" * 16, web._jobs)
                self.assertFalse((Path(td) / "leased").exists())

    def test_all_in_use_exceeds_cap_instead_of_evicting(self):
        with tempfile.TemporaryDirectory() as td:
            now = time.time()
            with web._jobs_lock:
                for i in range(web.MAX_JOBS + 1):
                    web._jobs[f"{i:016x}"] = self._job(
                        td, f"j{i}", now + i, in_use=1)
                web._evict_jobs(now=now + 100)
                self.assertEqual(len(web._jobs), web.MAX_JOBS + 1)


class TruthfulDeletionTest(unittest.TestCase):
    def test_remove_returns_false_and_retries(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "rec2sop-job-x"
            d.mkdir()
            (d / "f").write_bytes(b"x")
            with mock.patch.object(
                    web.shutil, "rmtree",
                    side_effect=PermissionError("held")):
                self.assertFalse(web._remove_job_dir(d))
            self.assertTrue(d.exists())
            self.assertIn(d, web._pending_removals)
            # retry once the holder releases
            self.assertEqual(web._retry_pending_removals(), 1)
            self.assertFalse(d.exists())
            self.assertNotIn(d, web._pending_removals)

    def test_remove_missing_dir_is_true(self):
        self.assertTrue(web._remove_job_dir(
            Path(tempfile.gettempdir()) / "rec2sop-job-nope-xyz"))

    def test_stale_sweep_counts_only_real_removals(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=td))
            old = now - web.OWNER_HARD_RETENTION_SECONDS - 10
            import os
            os.utime(d, (old, old))
            with mock.patch.object(
                    web.shutil, "rmtree",
                    side_effect=PermissionError("held")):
                removed = web.cleanup_stale_temp_dirs(
                    now=now, root=Path(td))
            self.assertEqual(removed, 0)
            self.assertTrue(d.exists())
            web._pending_removals.discard(d)


class ExportLeaseHttpTest(unittest.TestCase):
    """W04 end to end: DELETE/eviction during a blocked export."""

    def test_delete_409_during_export_then_ok(self):
        import json
        import threading
        import urllib.error
        import urllib.request
        from http.server import ThreadingHTTPServer

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever,
                         daemon=True).start()
        entered, release = threading.Event(), threading.Event()

        def slow_exporter(frames, steps, **kw):
            entered.set()
            release.wait(10)
            return b"zip-bytes"

        jid = "b" * 16
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "job"
            d.mkdir()
            frame = d / "frame_0001.jpg"
            frame.write_bytes(b"jpg")
            job = {"dir": d, "created": time.time(),
                   "frames": [frame], "timestamps": [0.0],
                   "steps": [{"title": "保存",
                              "detail": "点击保存按钮确认",
                              "frame_index": 1, "timestamp": 0.0,
                              "evidence": {"frame_index": 1,
                                           "timestamp_s": 0.0}}],
                   "lang": "zh"}
            orig = web.EXPORTERS["md"]
            web.EXPORTERS["md"] = (slow_exporter,
                                   "application/zip", "sop.zip")
            with web._jobs_lock:
                web._jobs[jid] = job

            def req(method, path, body=None):
                r = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}", data=body,
                    method=method)
                r.add_header("X-Rec2SOP-Request", "1")
                r.add_header("Origin", f"http://127.0.0.1:{port}")
                if body:
                    r.add_header("Content-Type", "application/json")
                try:
                    with urllib.request.urlopen(r, timeout=15) as resp:
                        return resp.status, resp.read()
                except urllib.error.HTTPError as e:
                    return e.code, e.read()

            result = {}
            th = threading.Thread(
                target=lambda: result.update(
                    export=req("POST", f"/api/jobs/{jid}/export",
                               json.dumps({"format": "md"}).encode())),
                daemon=True)
            try:
                th.start()
                self.assertTrue(entered.wait(10))
                self.assertEqual(job.get("in_use"), 1)
                code, _ = req("DELETE", f"/api/jobs/{jid}")
                self.assertEqual(code, 409)
                with web._jobs_lock:
                    web._evict_jobs(
                        now=time.time() + web.JOB_TTL_SECONDS + 10)
                self.assertIn(jid, web._jobs)
                self.assertTrue(frame.exists())
            finally:
                release.set()
                th.join(15)
                web.EXPORTERS["md"] = orig
            self.assertEqual(result["export"][0], 200)
            self.assertEqual(job.get("in_use"), 0)
            code, body = req("DELETE", f"/api/jobs/{jid}")
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(body)["files_removed"])
            httpd.shutdown()


if __name__ == "__main__":
    unittest.main()
