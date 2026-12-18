"""R1 定点复核补充测试：真进程/真 HTTP，非 _touch_owner 模拟。"""
import json, os, signal, subprocess, sys, tempfile, threading, time
import unittest, urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from rec2sop import web

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable

CHILD_OWNER = """
import sys, tempfile, time
tempfile.tempdir = sys.argv[1]
from rec2sop import web
web.HEARTBEAT_INTERVAL_SECONDS = 0.05
d = web._new_job_dir()
web._start_heartbeat()
print(d, flush=True)
time.sleep(60)
"""

CHILD_SWEEP = """
import sys
from pathlib import Path
from rec2sop import web
print(web.cleanup_stale_temp_dirs(root=Path(sys.argv[1])))
"""


def _age_marker(d: Path, heartbeat: float):
    m = json.loads((d / web.OWNER_MARKER).read_text(encoding="utf-8"))
    m["heartbeat"] = heartbeat
    (d / web.OWNER_MARKER).write_text(json.dumps(m))
    return m


class TestR1Review(unittest.TestCase):
    def test_two_real_instances_sweep_then_dead_owner_reclaimed(self):
        with tempfile.TemporaryDirectory() as td:
            child = subprocess.Popen(
                [PY, "-c", CHILD_OWNER, td], cwd=ROOT,
                stdout=subprocess.PIPE, text=True, encoding="utf-8")
            try:
                d = Path(child.stdout.readline().strip())
                self.assertTrue(d.is_dir())
                # 模拟 3h 无请求编辑后 marker 变陈旧；owner 心跳线程
                # 应在无人触碰下自行刷新，第二实例清扫不得删。
                _age_marker(d, time.time() - 3 * 3600)
                time.sleep(0.4)
                m = json.loads((d / web.OWNER_MARKER).read_text(encoding="utf-8"))
                self.assertGreater(m["heartbeat"], time.time() - 5)
                out = subprocess.run([PY, "-c", CHILD_SWEEP, td],
                                     cwd=ROOT, capture_output=True,
                                     text=True, encoding="utf-8", timeout=30)
                self.assertEqual(out.stdout.strip(), "0", out.stderr)
                self.assertTrue(d.exists())
            finally:
                child.kill(); child.wait(timeout=10)
            # owner 已死 + heartbeat 超 retention -> 回收
            _age_marker(d, time.time() - web.TEMP_RETENTION_SECONDS - 60)
            out = subprocess.run([PY, "-c", CHILD_SWEEP, td], cwd=ROOT,
                                 capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(out.stdout.strip(), "1", out.stderr)
            self.assertFalse(d.exists())

    def test_heartbeat_advances_without_any_request(self):
        work = web._new_job_dir()
        old = web.HEARTBEAT_INTERVAL_SECONDS
        web.HEARTBEAT_INTERVAL_SECONDS = 0.05
        try:
            t = web._start_heartbeat()
            h1 = json.loads((work / web.OWNER_MARKER)
                            .read_text(encoding="utf-8"))["heartbeat"]
            time.sleep(0.35)
            h2 = json.loads((work / web.OWNER_MARKER)
                            .read_text(encoding="utf-8"))["heartbeat"]
            self.assertGreater(h2, h1 + 0.15)
        finally:
            web._heartbeat_stop.set(); t.join(2)
            web.HEARTBEAT_INTERVAL_SECONDS = old
            web._remove_job_dir(work)
        self.assertFalse(t.is_alive())

    def test_real_export_survives_other_instance_sweep(self):
        demo = ROOT / "examples" / "demo.mp4"
        if not demo.is_file():
            self.skipTest("demo.mp4 missing")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        entered, release = threading.Event(), threading.Event()
        real = web.EXPORTERS["md"]

        def slow_exporter(*a, **k):
            entered.set()
            release.wait(10)
            return real[0](*a, **k)

        def req(path, body, ctype=None):
            r = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                       data=body, method="POST")
            r.add_header("X-Rec2SOP-Request", "1")
            r.add_header("Origin", f"http://127.0.0.1:{port}")
            if ctype:
                r.add_header("Content-Type", ctype)
            with urllib.request.urlopen(r, timeout=60) as resp:
                return resp.status, resp.read()

        try:
            _, body = req("/api/jobs?filename=demo.mp4&mock=1&lang=zh",
                          demo.read_bytes())
            job = json.loads(body)
            with web._jobs_lock:
                work = Path(web._jobs[job["job_id"]]["dir"])
            # 导出前 marker 已陈旧；租约 touch 应刷新
            _age_marker(work, time.time() - 3 * 3600)
            web.EXPORTERS["md"] = (slow_exporter, real[1], real[2])
            result = {}
            def do_export():
                result["r"] = req(
                    f"/api/jobs/{job['job_id']}/export",
                    json.dumps({"format": "md", "steps": job["steps"],
                                "lang": "zh"}).encode(),
                    "application/json")
            th = threading.Thread(target=do_export)
            th.start()
            self.assertTrue(entered.wait(10), "exporter never entered")
            # 另一真实进程做启动清扫：不认识该 job，只看 marker
            out = subprocess.run(
                [PY, "-c", CHILD_SWEEP, str(work.parent)], cwd=ROOT,
                capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertTrue(work.exists(),
                            f"swept during export: {out.stdout} {out.stderr}")
            release.set(); th.join(15)
            status, data = result["r"]
            self.assertEqual(status, 200)
            self.assertTrue(data.startswith(b"PK"))
        finally:
            release.set()
            web.EXPORTERS["md"] = real
            httpd.shutdown()
            web.cleanup_all_jobs()

    def test_concurrent_marker_writes_and_sweeps(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=td))
            (d / "input.mp4").write_bytes(b"x")
            web._write_owner_marker(d)
            errors = []
            stop = threading.Event()
            def writer():
                while not stop.is_set():
                    try:
                        web._write_owner_marker(d)
                    except Exception as e:  # noqa
                        errors.append(e)
            def sweeper():
                while not stop.is_set():
                    try:
                        web.cleanup_stale_temp_dirs(root=Path(td))
                    except Exception as e:  # noqa
                        errors.append(e)
            threads = [threading.Thread(target=writer) for _ in range(3)]
            threads += [threading.Thread(target=sweeper) for _ in range(2)]
            for t in threads:
                t.start()
            time.sleep(1.0)
            stop.set()
            for t in threads:
                t.join(5)
            self.assertEqual(errors, [])
            self.assertTrue(d.exists())
            json.loads((d / web.OWNER_MARKER).read_text(encoding="utf-8"))  # 最终合法

    def test_corrupt_marker_first_discovery_retention(self):
        # F-02 unified rule: corrupt marker != expired; retention
        # runs 24 h from first discovery regardless of dir age.
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            stale = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=td))
            (stale / web.OWNER_MARKER).write_text("{partial json")
            old = now - web.OWNER_HARD_RETENTION_SECONDS - 60
            os.utime(stale, (old, old))
            os.utime(stale / web.OWNER_MARKER, (old, old))
            self.assertEqual(web.cleanup_stale_temp_dirs(
                now=now, root=Path(td)), 0)
            self.assertTrue(stale.exists())  # 首次发现 -> 保留
            later = now + web.OWNER_HARD_RETENTION_SECONDS + 60
            self.assertEqual(web.cleanup_stale_temp_dirs(
                now=later, root=Path(td)), 1)
            self.assertFalse(stale.exists())  # 发现后超 24h -> 回收

    def test_clock_skew_future_heartbeat_kept_hard_cap_sweeps(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as td:
            d = Path(tempfile.mkdtemp(prefix="rec2sop-job-", dir=td))
            (d / web.OWNER_MARKER).write_text(json.dumps(
                {"pid": os.getpid(), "heartbeat": now + 3600}))
            self.assertEqual(
                web.cleanup_stale_temp_dirs(now=now, root=Path(td)), 0)
            # 时钟前跳 26h：存活 pid 也越硬上限被回收（已知残余风险）
            self.assertEqual(web.cleanup_stale_temp_dirs(
                now=now + 26 * 3600, root=Path(td)), 1)

    @unittest.skipUnless(
        os.name == "posix",
        "SIGTERM graceful shutdown is POSIX; on Windows "
        "send_signal(SIGTERM) is TerminateProcess (hard kill, no "
        "cleanup) and the graceful channel is console CTRL_C "
        "(verified live in the Windows acceptance report)")
    def test_serve_sigterm_stops_and_cleans_job_dir(self):
        demo = ROOT / "examples" / "demo.mp4"
        if not demo.is_file():
            self.skipTest("demo.mp4 missing")
        proc = subprocess.Popen(
            [PY, "-m", "rec2sop", "serve", "--port", "0", "--mock"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8")
        try:
            line = proc.stdout.readline()
            self.assertIn("web UI", line, line)
            port = int(line.split("127.0.0.1:")[1].split()[0])
            r = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/jobs"
                "?filename=demo.mp4&mock=1&lang=zh",
                data=demo.read_bytes(), method="POST")
            r.add_header("X-Rec2SOP-Request", "1")
            r.add_header("Origin", f"http://127.0.0.1:{port}")
            with urllib.request.urlopen(r, timeout=60) as resp:
                job = json.loads(resp.read())
            with web._jobs_lock:
                pass
            # 子进程的 job 目录在系统 temp；按 marker instance 找
            import glob
            dirs = [Path(p) for p in
                    glob.glob(str(Path(tempfile.gettempdir())
                                  / "rec2sop-job-*"))]
            mine = []
            for d in dirs:
                # A marker mid-replace can be transiently unreadable
                # (Windows Errno 13 window, report G3/G4): retry
                # briefly instead of silently skipping the dir.
                m = None
                for attempt in range(50):
                    try:
                        m = json.loads((d / web.OWNER_MARKER)
                                       .read_text(encoding="utf-8"))
                        break
                    except PermissionError:
                        time.sleep(0.01)
                    except Exception:
                        break
                if m and m.get("pid") == proc.pid:
                    mine.append(d)
            self.assertEqual(len(mine), 1, mine)
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=15)
            self.assertFalse(mine[0].exists(),
                             "job dir survived SIGTERM shutdown")
        finally:
            if proc.poll() is None:
                proc.kill(); proc.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
