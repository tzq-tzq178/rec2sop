"""F-01/F-02: atomic marker writes; corrupt marker != expired."""
import json, multiprocessing, os, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
from rec2sop import web


def _writer(work, n):
    for _ in range(n):
        web._write_owner_marker(Path(work))


class TestAtomicMarker(unittest.TestCase):
    def test_dual_process_write_read_never_partial(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            web._write_owner_marker(work)
            procs = [multiprocessing.Process(
                target=_writer, args=(str(work), 60))
                for _ in range(2)]
            for p in procs:
                p.start()
            reads = 0
            while any(p.is_alive() for p in procs):
                # Windows: os.replace has a brief window where a
                # concurrent reader gets PermissionError (Errno 13)
                # instead of old-or-new content (report G3). That
                # transient is not a partial read -- retry it
                # briefly; a JSON decode failure still fails hard.
                for attempt in range(50):
                    try:
                        m = json.loads(
                            (work / web.OWNER_MARKER).read_text(
                                encoding="utf-8"))
                        break
                    except PermissionError:
                        if attempt == 49:
                            raise
                        time.sleep(0.01)
                self.assertIn("heartbeat", m)
                reads += 1
                time.sleep(0.001)  # don't starve the replace
            for p in procs:
                p.join(10)
                self.assertEqual(p.exitcode, 0)
            self.assertGreater(reads, 0)
            self.assertEqual(
                list(work.glob(web.OWNER_MARKER + ".tmp-*")), [])

    def test_failed_replace_keeps_previous_complete_marker(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            web._write_owner_marker(work)
            before = (work / web.OWNER_MARKER).read_text(encoding="utf-8")
            with mock.patch.object(web.os, "replace",
                                   side_effect=OSError("crash")):
                web._write_owner_marker(work)
            self.assertEqual(
                (work / web.OWNER_MARKER).read_text(encoding="utf-8"), before)
            json.loads(before)  # still complete/readable
            self.assertEqual(
                list(work.glob(web.OWNER_MARKER + ".tmp-*")), [])

    def test_orphan_tmp_cleaned_by_sweep(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=td))
            web._write_owner_marker(d)
            tmp = d / (web.OWNER_MARKER + ".tmp-999-deadbeef")
            tmp.write_text("{partial")
            old = now - web.TEMP_RETENTION_SECONDS - 10
            os.utime(tmp, (old, old))
            web.cleanup_stale_temp_dirs(now=now, root=Path(td))
            self.assertFalse(tmp.exists())
            self.assertTrue(d.exists())


class TestCorruptMarker(unittest.TestCase):
    def _corrupt_dir(self, td):
        d = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=td))
        (d / web.OWNER_MARKER).write_text("{partial json")
        (d / "input.mp4").write_bytes(b"secret")
        old = time.time() - 3 * 3600
        os.utime(d, (old, old))  # dir mtime stale: not evidence
        return d

    def test_corrupt_marker_second_instance_keeps_active(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = self._corrupt_dir(td)
            self.assertEqual(web.cleanup_stale_temp_dirs(
                now=now, root=Path(td)), 0)
            self.assertTrue(d.exists())
            sidecar = json.loads(
                (d / web.OWNER_CORRUPT_SIDECAR).read_text(encoding="utf-8"))
            self.assertAlmostEqual(sidecar["first_seen"], now, delta=5)

    def test_corrupt_orphan_eventually_reclaimed(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = self._corrupt_dir(td)
            web.cleanup_stale_temp_dirs(now=now, root=Path(td))
            later = now + web.OWNER_HARD_RETENTION_SECONDS + \
                web.TEMP_RETENTION_SECONDS + 60
            self.assertEqual(web.cleanup_stale_temp_dirs(
                now=later, root=Path(td)), 1)
            self.assertFalse(d.exists())

    def test_missing_marker_first_discovery_retention(self):
        # Unified rule: retention runs from first discovery, not
        # directory age -- an ancient markerless dir discovered
        # today is kept the full 24 h, then reclaimed.
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            legacy = Path(tempfile.mkdtemp(
                prefix="rec2sop-job-", dir=td))
            ancient = now - web.OWNER_HARD_RETENTION_SECONDS - 10
            os.utime(legacy, (ancient, ancient))
            self.assertEqual(web.cleanup_stale_temp_dirs(
                now=now, root=Path(td)), 0)
            self.assertTrue(legacy.exists())
            sidecar = json.loads(
                (legacy / web.OWNER_CORRUPT_SIDECAR).read_text(encoding="utf-8"))
            self.assertEqual(sidecar["first_seen"], now)
            # restart within 24 h: kept, clock not reset
            self.assertEqual(web.cleanup_stale_temp_dirs(
                now=now + 3600, root=Path(td)), 0)
            self.assertEqual(json.loads(
                (legacy / web.OWNER_CORRUPT_SIDECAR).read_text(encoding="utf-8")
            )["first_seen"], now)
            # past 24 h from discovery: reclaimed
            later = now + web.OWNER_HARD_RETENTION_SECONDS + 60
            self.assertEqual(web.cleanup_stale_temp_dirs(
                now=later, root=Path(td)), 1)
            self.assertFalse(legacy.exists())

    def test_first_seen_record_not_overwritten_concurrently(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=td))
            results = []
            threads = [threading.Thread(
                target=lambda: results.append(
                    web._record_first_seen(d, now, "missing")))
                for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(5)
            self.assertEqual(results, [now] * 8)
            self.assertEqual(json.loads(
                (d / web.OWNER_CORRUPT_SIDECAR).read_text(encoding="utf-8")
            )["first_seen"], now)

    def test_empty_sidecar_being_written_waits_for_record(self):
        # N-01: O_EXCL creates the sidecar empty before the winner
        # writes; a concurrent reader must wait for the record and
        # return its first_seen, not the empty file's mtime.
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=td))
            sidecar = d / web.OWNER_CORRUPT_SIDECAR
            sidecar.write_text("")  # winner created, not yet written
            def finish_write():
                time.sleep(0.03)
                sidecar.write_text(json.dumps(
                    {"first_seen": now, "state": "missing"}))
            t = threading.Thread(target=finish_write)
            t.start()
            try:
                self.assertEqual(
                    web._record_first_seen(d, now, "missing"), now)
            finally:
                t.join(5)

    def test_corrupt_sidecar_not_reset_no_mtime_fallback(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=td))
            sidecar = d / web.OWNER_CORRUPT_SIDECAR
            sidecar.write_text("{partial")
            ancient = now - web.OWNER_HARD_RETENTION_SECONDS - 10
            os.utime(d, (ancient, ancient))  # dir age must not rule
            # sidecar fresh: kept despite ancient dir, record intact
            self.assertEqual(web.cleanup_stale_temp_dirs(
                now=now, root=Path(td)), 0)
            self.assertTrue(d.exists())
            self.assertEqual(sidecar.read_text(encoding="utf-8"), "{partial")
            # sidecar itself older than retention: bounded reclaim
            os.utime(sidecar, (ancient, ancient))
            self.assertEqual(web.cleanup_stale_temp_dirs(
                now=now, root=Path(td)), 1)
            self.assertFalse(d.exists())

    def test_invalid_first_seen_never_reclaims(self):
        # NaN/Infinity (json.loads accepts them), negative, zero,
        # far-future and non-number first_seen must not drop the
        # dir into reclaim via a poisoned age comparison; the
        # fresh sidecar mtime is the conservative evidence and
        # the record is not rewritten/reset.
        now = time.time()
        bad = ["NaN", "Infinity", "-Infinity", "-1", "0",
               str(now + 10 * 365 * 86400), '"123"', "true", "null",
               # Huge int: float() raises OverflowError, must be
               # judged invalid, not crash the sweep.
               "1" + "0" * 400, "-" + "1" + "0" * 400]
        for raw in bad:
            with self.subTest(first_seen=raw), \
                    tempfile.TemporaryDirectory() as td:
                d = self._corrupt_dir(td)
                sidecar = d / web.OWNER_CORRUPT_SIDECAR
                sidecar.write_text(
                    '{"first_seen": %s, "state": "corrupt"}' % raw)
                self.assertEqual(web.cleanup_stale_temp_dirs(
                    now=now, root=Path(td)), 0)
                self.assertTrue(d.exists())
                self.assertIn(raw, sidecar.read_text(encoding="utf-8"))

    def test_invalid_first_seen_old_sidecar_bounded_reclaim(self):
        # Invalid timestamp + sidecar mtime past hard retention:
        # bounded recovery still applies via mtime evidence.
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = self._corrupt_dir(td)
            sidecar = d / web.OWNER_CORRUPT_SIDECAR
            sidecar.write_text('{"first_seen": NaN}')
            ancient = now - web.OWNER_HARD_RETENTION_SECONDS - 10
            os.utime(sidecar, (ancient, ancient))
            os.utime(d / web.OWNER_MARKER, (ancient, ancient))
            self.assertEqual(web.cleanup_stale_temp_dirs(
                now=now, root=Path(td)), 1)
            self.assertFalse(d.exists())

    def test_nan_heartbeat_marker_is_corrupt_not_expired(self):
        now = time.time()
        for raw in ("NaN", "1" + "0" * 400):
            with self.subTest(heartbeat=raw[:20]), \
                    tempfile.TemporaryDirectory() as td:
                d = Path(tempfile.mkdtemp(
                    prefix="rec2sop-job-", dir=td))
                (d / web.OWNER_MARKER).write_text(
                    '{"heartbeat": %s, "pid": 999999}' % raw)
                self.assertEqual(web.cleanup_stale_temp_dirs(
                    now=now, root=Path(td)), 0)
                self.assertTrue(d.exists())

    def test_sidecar_write_failure_keeps_dir(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=td))
            ancient = now - web.OWNER_HARD_RETENTION_SECONDS - 10
            os.utime(d, (ancient, ancient))
            with mock.patch.object(web.os, "open",
                                   side_effect=OSError("denied")):
                self.assertEqual(web.cleanup_stale_temp_dirs(
                    now=now, root=Path(td)), 0)
            self.assertTrue(d.exists())

    def test_multi_instance_concurrent_no_active_deleted(self):
        with tempfile.TemporaryDirectory() as td:
            dirs = []
            for _ in range(3):
                d = Path(tempfile.mkdtemp(
                    prefix="rec2sop-job-", dir=td))
                web._write_owner_marker(d)
                dirs.append(d)
            stop = threading.Event()

            def refresh():
                while not stop.is_set():
                    for d in dirs:
                        web._write_owner_marker(d)

            t = threading.Thread(target=refresh)
            t.start()
            try:
                for _ in range(20):
                    self.assertEqual(web.cleanup_stale_temp_dirs(
                        root=Path(td)), 0)
            finally:
                stop.set(); t.join(5)
            for d in dirs:
                self.assertTrue(d.exists())
                json.loads((d / web.OWNER_MARKER).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
