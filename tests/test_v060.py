"""v0.6.0: quality self-check, plugins, API service mode, desktop."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rec2sop import web
from rec2sop.plugins import apply_plugins, load_plugins, notify_quality
from rec2sop.quality import evaluate_quality

GOOD = [
    {"title": "打开设置", "detail": "点击右上角齿轮图标进入设置页",
     "frame_index": 1, "click": {"x": 0.9, "y": 0.1}},
    {"title": "保存", "detail": "点击底部保存按钮确认修改",
     "frame_index": 3, "click": {"x": 0.5, "y": 0.9}},
]
BAD = [
    {"title": "点某个相关按钮", "detail": "", "frame_index": 9,
     "click": {"x": 2, "y": 0}},
    {"title": "点某个相关按钮", "detail": "等等", "frame_index": 1,
     "click": None},
]


class QualityTest(unittest.TestCase):
    def test_good_scores_high(self):
        r = evaluate_quality(GOOD, frame_count=3,
                             frame_timestamps=[0, 5, 10])
        self.assertGreaterEqual(r["score"], 85)
        self.assertIn(r["grade"], "AB")
        self.assertEqual(r["metrics"]["frame_coverage"], 0.667)

    def test_bad_scores_low_with_codes(self):
        r = evaluate_quality(BAD, frame_count=3)
        codes = {i["code"] for i in r["issues"]}
        self.assertLess(r["score"], 60)
        self.assertTrue({"vague_wording", "thin_detail", "bad_click",
                         "duplicate_titles", "out_of_order",
                         "frame_out_of_range"} <= codes)

    def test_empty_and_disclaimer(self):
        r = evaluate_quality([], frame_count=5)
        self.assertEqual(r["score"], 0)
        self.assertIn("cannot verify", r["disclaimer"])

    def test_check_cli_gate(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "steps.json"
            p.write_text(json.dumps(
                {"steps": BAD, "frames": 3}), encoding="utf-8")
            env = {**os.environ, "PYTHONPATH": str(ROOT)}
            ok = subprocess.run(
                [sys.executable, "-m", "rec2sop", "check", td],
                capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertIn('"score"', ok.stdout)
            gate = subprocess.run(
                [sys.executable, "-m", "rec2sop", "check", td,
                 "--min-quality", "90"],
                capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(gate.returncode, 3)


class PluginTest(unittest.TestCase):
    def _dir(self, files):
        td = tempfile.mkdtemp()
        for name, body in files.items():
            (Path(td) / name).write_text(body, encoding="utf-8")
        return td

    def test_transform_and_quality_hook(self):
        seen = []
        td = self._dir({"a.py":
                        "def transform_steps(s,c):\n"
                        " s[0]['title']='X '+s[0]['title']; return s\n"
                        "def on_quality(r,c):\n"
                        f" open({str(Path(tempfile.gettempdir())/'q.txt')!r},'w').write(str(r['score']))\n"})
        modules, warnings = load_plugins(td)
        self.assertEqual(warnings, [])
        steps, warnings = apply_plugins(modules, [dict(GOOD[0])], {})
        self.assertTrue(steps[0]["title"].startswith("X "))
        self.assertEqual(notify_quality(modules, {"score": 42}, {}), [])

    def test_broken_plugin_is_warning_not_crash(self):
        td = self._dir({"bad.py": "raise RuntimeError('boom')\n",
                        "crash.py":
                        "def transform_steps(s,c): raise ValueError('x')\n",
                        "junk.py":
                        "def transform_steps(s,c): return 'nope'\n"})
        modules, warnings = load_plugins(td)
        self.assertEqual(len(warnings), 1)
        steps, warnings = apply_plugins(modules, [dict(GOOD[0])], {})
        self.assertEqual(steps[0]["title"], GOOD[0]["title"])
        self.assertEqual(len(warnings), 2)

    def test_no_dir_no_plugins(self):
        self.assertEqual(load_plugins(None), ([], []))
        modules, warnings = load_plugins("/nonexistent-xyz")
        self.assertEqual(modules, [])
        self.assertEqual(len(warnings), 1)


class ApiServiceTest(unittest.TestCase):
    def setUp(self):
        web._api_token = "s3cret"
        web._cors_origin = "*"
        web._force_mock = True
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever,
                         daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        web._api_token = None
        web._cors_origin = None
        web._force_mock = False
        web._bind_host = "127.0.0.1"

    def _req(self, path, method="GET", body=None, token=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method,
            data=body)
        req.add_header("X-Rec2SOP-Request", "1")
        req.add_header("Origin", f"http://127.0.0.1:{self.port}")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_health_open_api_locked(self):
        code, _, body = self._req("/api/health")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["auth_required"])
        self.assertEqual(self._req("/api/config")[0], 401)
        self.assertEqual(self._req("/api/config", token="wrong")[0], 401)
        code, headers, _ = self._req("/api/config", token="s3cret")
        self.assertEqual(code, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")

    def test_openapi_and_quality_endpoint(self):
        code, _, body = self._req("/api/openapi.json", token="s3cret")
        spec = json.loads(body)
        self.assertEqual(spec["openapi"], "3.1.0")
        self.assertIn("/api/jobs/{id}/quality", spec["paths"])
        # demo job -> quality present -> re-score edited steps
        demo = ROOT / "examples" / "demo.mp4"
        if not demo.is_file():
            self.skipTest("no demo video")
        code, _, body = self._req("/api/demo?lang=zh", method="POST",
                                  body=b"", token="s3cret")
        self.assertEqual(code, 200, body[:200])
        job = json.loads(body)
        self.assertIn("score", job["quality"])
        code, _, body = self._req(
            f"/api/jobs/{job['job_id']}/quality", method="POST",
            body=json.dumps({"steps": BAD}).encode(), token="s3cret")
        self.assertEqual(code, 200)
        self.assertLess(json.loads(body)["score"], 60)
        self._req(f"/api/jobs/{job['job_id']}", method="DELETE",
                  token="s3cret")


class PackagingTest(unittest.TestCase):
    def test_desktop_and_packaging_files(self):
        for rel in ("packaging/rec2sop.spec",
                    "packaging/desktop_entry.py",
                    "packaging/build-desktop.sh",
                    "packaging/build-desktop.bat",
                    "extension/manifest.json",
                    "extension/popup.html",
                    "extension/popup.js",
                    "examples/plugins/prefix_titles.py"):
            self.assertTrue((ROOT / rel).is_file(), rel)
        manifest = json.loads(
            (ROOT / "extension/manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertTrue(all("127.0.0.1" in h or "localhost" in h
                            for h in manifest["host_permissions"]))


if __name__ == "__main__":
    unittest.main()


def tearDownModule():
    # Web jobs live in %TEMP%/rec2sop-job-*; without this the suite
    # leaves dozens of job dirs behind (78 observed in /tmp).
    from rec2sop import web
    web.cleanup_all_jobs()
