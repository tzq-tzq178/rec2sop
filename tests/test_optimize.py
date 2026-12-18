"""Optimization round tests: click annotation, robust parsing, frame
capping, OCR fallback, vision retries, web job lifecycle."""
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from PIL import Image

from rec2sop import ocr, web
from rec2sop.export import (annotate_click, export_html,
                            export_markdown_zip, export_pdf, valid_click)
from rec2sop.frames import Frame, cap_frames, dedup
from rec2sop.pipeline import merge_steps, parse_steps
from rec2sop.vision import VisionClient, _image_data_url

ROOT = Path(__file__).resolve().parent.parent


def _img(w=640, h=400, color=(240, 240, 240)):
    return Image.new("RGB", (w, h), color)


class TestClickAnnotation(unittest.TestCase):
    def test_valid_click_clamps_and_rejects(self):
        self.assertEqual(valid_click({"x": 1.4, "y": -0.2}), (1.0, 0.0))
        self.assertEqual(valid_click({"x": 0.5, "y": 0.25}), (0.5, 0.25))
        for bad in (None, {}, {"x": "a", "y": 0.5}, {"x": float("nan"), "y": 0},
                    [0.5, 0.5], "0.5,0.5"):
            self.assertIsNone(valid_click(bad), bad)

    def test_marker_drawn_at_point_original_untouched(self):
        img = _img()
        out = annotate_click(img, {"x": 0.5, "y": 0.5}, number=3)
        # ring is red-ish near the center, far corner untouched
        ring = [out.getpixel((320 + dx, 200)) for dx in range(-40, 41, 4)]
        self.assertTrue(any(px[0] > 150 and px[1] < 90 for px in ring))
        self.assertEqual(out.getpixel((5, 395)), (240, 240, 240))
        self.assertEqual(img.getpixel((320, 200)), (240, 240, 240))

    def test_no_click_no_change(self):
        img = _img()
        self.assertIs(annotate_click(img, None, number=1), img)
        self.assertIs(annotate_click(img, {"x": "bad"}, number=1), img)

    def test_exports_annotate_and_can_disable(self):
        with tempfile.TemporaryDirectory() as td:
            frame = Path(td) / "f.jpg"
            _img().save(frame)
            steps = [{"title": "点保存", "detail": "右上角",
                      "frame_index": 1, "timestamp": 0.0,
                      "click": {"x": 0.9, "y": 0.1}}]
            with zipfile.ZipFile(io.BytesIO(
                    export_markdown_zip([frame], steps))) as zf:
                marked = zf.read("screenshots/step-01.jpg")
            with zipfile.ZipFile(io.BytesIO(export_markdown_zip(
                    [frame], steps, annotate=False))) as zf:
                plain = zf.read("screenshots/step-01.jpg")
            self.assertNotEqual(marked, plain)
            self.assertIn(b"data:image/jpeg", export_html([frame], steps))
            self.assertTrue(export_pdf([frame], steps).startswith(b"%PDF"))


class TestParseRobustness(unittest.TestCase):
    def test_fences_trailing_commas_string_index(self):
        steps = parse_steps(
            '```json\n[{"title":"点保存","detail":"x","frame_index":"2",'
            '"click":{"x":0.9,"y":0.1},},]\n```')
        self.assertEqual(steps[0]["frame_index"], 2)
        self.assertEqual(steps[0]["click"], {"x": 0.9, "y": 0.1})

    def test_wrapped_and_single_object(self):
        self.assertEqual(len(parse_steps(
            '{"steps":[{"title":"a","frame_index":1}]}')), 1)
        self.assertEqual(len(parse_steps('{"title":"a"}')), 1)

    def test_bad_click_becomes_null_not_crash(self):
        steps = parse_steps('[{"title":"a","click":{"x":"bad","y":1}},'
                            '{"title":"b","click":null},'
                            '{"title":"c"}]')
        self.assertEqual([s["click"] for s in steps], [None, None, None])

    def test_garbage_still_raises(self):
        with self.assertRaises(ValueError):
            parse_steps("no json here at all")
        with self.assertRaises(ValueError):
            parse_steps('[{"title": }]')

    def test_merge_keeps_click(self):
        merged = merge_steps([
            {"title": "保存", "detail": "点保存", "frame_index": 1,
             "click": None},
            {"title": "保存", "detail": "点右上角保存按钮", "frame_index": 2,
             "click": {"x": 0.9, "y": 0.1}},
        ])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["click"], {"x": 0.9, "y": 0.1})
        self.assertEqual(merged[0]["detail"], "点右上角保存按钮")


class TestFrameCap(unittest.TestCase):
    def _frames(self, n, scene_at=()):
        return [Frame(Path(f"{i}.jpg"), float(i),
                      "scene" if i in scene_at else "sample")
                for i in range(n)]

    def test_scene_frames_survive_cap(self):
        kept = cap_frames(self._frames(40, scene_at={3, 17, 31}), 10)
        stamps = [f.timestamp for f in kept]
        self.assertEqual(len(kept), 10)
        for t in (0.0, 3.0, 17.0, 31.0, 39.0):
            self.assertIn(t, stamps)
        self.assertEqual(stamps, sorted(stamps))

    def test_under_cap_unchanged(self):
        frames = self._frames(5)
        self.assertEqual(cap_frames(frames, 24), frames)

    def test_scene_only_over_cap_thins_evenly(self):
        kept = cap_frames(self._frames(30, scene_at=set(range(30))), 8)
        self.assertEqual(len(kept), 8)
        self.assertEqual(kept[0].timestamp, 0.0)
        self.assertEqual(kept[-1].timestamp, 29.0)

    def test_dedup_scene_frame_lower_bar(self):
        with tempfile.TemporaryDirectory() as td:
            paths = []
            for i in range(2):
                p = Path(td) / f"f{i}.jpg"
                img = Image.new("L", (128, 128))
                # gentle gradient; second frame adds a small dark popup
                img.putdata([x * 2 for _ in range(128) for x in range(128)])
                if i == 1:
                    for x in range(90, 120):
                        for y in range(10, 40):
                            img.putpixel((x, y), 0)
                img.convert("RGB").save(p)
                paths.append(p)
            sample = dedup([Frame(paths[0], 0.0), Frame(paths[1], 1.0)])
            scene = dedup([Frame(paths[0], 0.0, "scene"),
                           Frame(paths[1], 1.0, "scene")])
            self.assertEqual(len(scene), 2)  # popup frame kept
            self.assertLessEqual(len(sample), 2)


class TestOcrFallback(unittest.TestCase):
    def test_resolve_lang_intersects_installed(self):
        with mock.patch.object(ocr, "_installed_langs",
                               return_value=("eng", "osd")):
            self.assertEqual(ocr.resolve_lang("chi_sim+eng"), "eng")
        with mock.patch.object(ocr, "_installed_langs",
                               return_value=("chi_sim", "eng")):
            self.assertEqual(ocr.resolve_lang("chi_sim+eng"), "chi_sim+eng")
        with mock.patch.object(ocr, "_installed_langs", return_value=()):
            self.assertEqual(ocr.resolve_lang("chi_sim+eng"), "chi_sim+eng")

    def test_ocr_frames_dedups_repeated_lines(self):
        texts = {"a.jpg": "侧边栏\n新建文档", "b.jpg": "侧边栏\n保存成功"}
        with mock.patch.object(
                ocr, "ocr_frame",
                side_effect=lambda p, lang="chi_sim+eng": texts[p.name]):
            out = ocr.ocr_frames([Path("a.jpg"), Path("b.jpg")])
        self.assertEqual(out[0], "侧边栏\n新建文档")
        self.assertEqual(out[1], "保存成功")  # repeated chrome dropped


class TestVisionRetries(unittest.TestCase):
    def _http_error(self, code, headers=None):
        return urllib.error.HTTPError(
            "http://x", code, "err", headers or {},
            io.BytesIO(b'{"error":"boom"}'))

    def test_retryable_then_success(self):
        client = VisionClient(api_key="test", max_retries=2)
        ok = {"choices": [{"message": {"content": "[]"}}], "usage": {}}
        with mock.patch.object(client, "_post_once",
                               side_effect=[self._http_error(503), ok]), \
                mock.patch("rec2sop.vision.time.sleep") as sleep:
            self.assertEqual(
                client.chat_with_images([], "prompt"), "[]")
        sleep.assert_called_once()

    def test_non_retryable_surfaces_immediately(self):
        client = VisionClient(api_key="test", max_retries=2)
        with mock.patch.object(client, "_post_once",
                               side_effect=self._http_error(401)) as post, \
                mock.patch("rec2sop.vision.time.sleep") as sleep:
            with self.assertRaises(RuntimeError) as ctx:
                client.chat_with_images([], "prompt")
        self.assertIn("401", str(ctx.exception))
        post.assert_called_once()
        sleep.assert_not_called()

    def test_retries_exhausted(self):
        client = VisionClient(api_key="test", max_retries=1)
        with mock.patch.object(
                client, "_post_once",
                side_effect=[self._http_error(429),
                             self._http_error(429)]), \
                mock.patch("rec2sop.vision.time.sleep"):
            with self.assertRaises(RuntimeError):
                client.chat_with_images([], "prompt")

    def test_image_data_url_reencodes_large_jpeg(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "f.jpg"
            img = Image.new("RGB", (1280, 720))
            img.putdata([((x * y) % 256, (x + y) % 256, (x * 3) % 256)
                         for y in range(720) for x in range(1280)])
            img.save(p, quality=98)
            url = _image_data_url(p)
            self.assertTrue(url.startswith("data:image/jpeg;base64,"))
            import base64
            self.assertLess(len(base64.b64decode(url.split(",", 1)[1])),
                            p.stat().st_size)


class TestWebJobLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def _req(self, method, path, body=None, ctype=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=body, method=method)
        req.add_header("X-Rec2SOP-Request", "1")
        req.add_header("Origin", f"http://127.0.0.1:{self.port}")
        if ctype:
            req.add_header("Content-Type", ctype)
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, resp.read()

    def test_get_restore_and_delete_job(self):
        demo = ROOT / "examples" / "demo.mp4"
        if not demo.is_file():
            self.skipTest("demo.mp4 missing")
        _, body = self._req("POST", "/api/demo?lang=zh", body=b"")
        job = json.loads(body)
        self.assertIn("click", job["steps"][0])  # mock emits click: null
        # restore endpoint returns the same job (page-reload recovery)
        _, body = self._req("GET", f"/api/jobs/{job['job_id']}")
        restored = json.loads(body)
        self.assertEqual(restored["job_id"], job["job_id"])
        self.assertEqual(len(restored["steps"]), len(job["steps"]))
        # export with a click marker + annotate toggle honoured
        steps = job["steps"]
        steps[0]["click"] = {"x": 0.5, "y": 0.5}
        _, marked = self._req(
            "POST", f"/api/jobs/{job['job_id']}/export",
            body=json.dumps({"format": "md", "steps": steps,
                             "annotate": True}).encode(),
            ctype="application/json")
        _, plain = self._req(
            "POST", f"/api/jobs/{job['job_id']}/export",
            body=json.dumps({"format": "md", "steps": steps,
                             "annotate": False}).encode(),
            ctype="application/json")
        self.assertNotEqual(marked, plain)
        # delete frees the job
        self._req("DELETE", f"/api/jobs/{job['job_id']}")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("GET", f"/api/jobs/{job['job_id']}")
        self.assertEqual(ctx.exception.code, 404)

    def test_eviction_ttl_and_cap(self):
        with tempfile.TemporaryDirectory() as td:
            dirs = []
            with web._jobs_lock:
                saved = dict(web._jobs)
                web._jobs.clear()
                try:
                    for i in range(web.MAX_JOBS + 3):
                        d = Path(td) / f"job{i}"
                        d.mkdir()
                        dirs.append(d)
                        web._jobs[f"{i:016x}"] = {
                            "dir": d, "created": time.time() + i}
                    web._evict_jobs(now=time.time() + 100)
                    self.assertEqual(len(web._jobs), web.MAX_JOBS)
                    # oldest dirs removed, newest kept
                    self.assertFalse(dirs[0].exists())
                    self.assertTrue(dirs[-1].exists())
                    # TTL: everything stale goes
                    web._evict_jobs(
                        now=time.time() + web.JOB_TTL_SECONDS + 1000)
                    self.assertEqual(len(web._jobs), 0)
                finally:
                    web._jobs.clear()
                    web._jobs.update(saved)


if __name__ == "__main__":
    unittest.main()
