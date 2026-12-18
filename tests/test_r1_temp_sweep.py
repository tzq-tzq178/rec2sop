"""R1: startup sweep must not kill a live instance's active job."""
import json, os, tempfile, time, unittest
from pathlib import Path
from rec2sop import web

class TestR1Sweep(unittest.TestCase):
    def _dir(self, root, pid, heartbeat):
        d = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=root))
        (d / web.OWNER_MARKER).write_text(json.dumps(
            {"pid": pid, "created": heartbeat, "heartbeat": heartbeat}))
        (d / "input.mp4").write_bytes(b"x")
        return d

    def test_cross_instance_live_owner_stale_heartbeat_kept(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = self._dir(td, os.getpid(),
                          now - web.TEMP_RETENTION_SECONDS - 3600)
            self.assertEqual(
                web.cleanup_stale_temp_dirs(now=now, root=Path(td)), 0)
            self.assertTrue(d.exists())

    def test_pid_reuse_hard_cap_eventually_swept(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = self._dir(td, os.getpid(),
                          now - web.OWNER_HARD_RETENTION_SECONDS - 10)
            self.assertEqual(
                web.cleanup_stale_temp_dirs(now=now, root=Path(td)), 1)
            self.assertFalse(d.exists())

    def test_dead_owner_stale_swept_fresh_kept(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            stale = self._dir(td, 99999999,
                              now - web.TEMP_RETENTION_SECONDS - 10)
            fresh = self._dir(td, 99999999, now)
            self.assertEqual(
                web.cleanup_stale_temp_dirs(now=now, root=Path(td)), 1)
            self.assertFalse(stale.exists()); self.assertTrue(fresh.exists())

    def test_heartbeat_loop_refreshes_long_edit_and_preserves_created(self):
        work = web._new_job_dir()
        try:
            m0 = json.loads((work / web.OWNER_MARKER).read_text(encoding="utf-8"))
            # simulate 3h browser-only editing: marker goes stale
            m0["heartbeat"] = time.time() - 3 * 3600
            (work / web.OWNER_MARKER).write_text(json.dumps(m0))
            old = web.HEARTBEAT_INTERVAL_SECONDS
            web.HEARTBEAT_INTERVAL_SECONDS = 0.05
            try:
                t = web._start_heartbeat(); time.sleep(0.3)
            finally:
                web._heartbeat_stop.set(); t.join(2)
                web.HEARTBEAT_INTERVAL_SECONDS = old
            m1 = json.loads((work / web.OWNER_MARKER).read_text(encoding="utf-8"))
            self.assertGreater(m1["heartbeat"], time.time() - 5)
            self.assertEqual(m1["created"], m0["created"])
            self.assertEqual(m1["instance"], web._INSTANCE_ID)
        finally:
            web._remove_job_dir(work)

    def test_export_lease_touch_keeps_dir_out_of_sweep(self):
        # export acquires lease + touches marker; a sweep from
        # another instance (different root view) must keep it.
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = self._dir(td, os.getpid(),
                          now - web.TEMP_RETENTION_SECONDS - 60)
            web._touch_owner(d)  # what export lease acquisition does
            self.assertEqual(
                web.cleanup_stale_temp_dirs(now=now, root=Path(td)), 0)
            self.assertTrue(d.exists())

if __name__ == "__main__":
    unittest.main()
