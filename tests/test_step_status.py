"""Four-state step status + evidence refinement (round 9)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from rec2sop.status import (annotate_steps, classify_step,
                            status_distribution, status_marker)


def _step(title, detail="", fi=2, ts=10.0):
    return {"title": title, "detail": detail, "frame_index": fi,
            "timestamp": ts,
            "evidence": {"kind": "keyframe", "frame_index": fi,
                         "frame_id": f"frame_{fi:04d}",
                         "timestamp_s": ts, "frame_source": "scene"}}


class TestClassify(unittest.TestCase):
    def test_verified_entity_in_ocr(self):
        s = _step("选择2号会议室", "在下拉菜单选择2号会议室")
        r = classify_step(s, frame_count=5,
                          ocr_texts=["", "会议室列表 2号会议室 3号", ""])
        self.assertEqual(r["status"], "verified")

    def test_conflict_different_number(self):
        s = _step("选择3号会议室", "选择3号会议室")
        r = classify_step(s, frame_count=5,
                          ocr_texts=["", "会议室列表 2号会议室", ""])
        self.assertEqual(r["status"], "conflict")
        self.assertIn("3", r["reasons"][0])

    def test_pending_no_evidence_text(self):
        s = _step("选择2号会议室", "选择2号会议室")
        r = classify_step(s, frame_count=5)
        self.assertEqual(r["status"], "pending")

    def test_pending_entity_absent_no_conflict(self):
        s = _step("填写金额128.50元", "填写128.50")
        r = classify_step(s, frame_count=5,
                          ocr_texts=["", "费用报销表单", ""])
        self.assertEqual(r["status"], "pending")

    def test_pending_no_checkable_entity(self):
        s = _step("点击提交按钮", "点击右下角提交按钮")
        r = classify_step(s, frame_count=5,
                          ocr_texts=["", "提交", ""])
        self.assertEqual(r["status"], "pending")

    def test_verified_via_subtitle_cue(self):
        s = _step("预订8人会议室", "人数填8人")
        cues = [{"start": 9.0, "end": 11.0, "text": "这里人数填8人"}]
        r = classify_step(s, frame_count=5, cues=cues)
        self.assertEqual(r["status"], "verified")

    def test_cue_outside_window_not_evidence(self):
        s = _step("预订8人会议室", "人数填8人")
        cues = [{"start": 30.0, "end": 32.0, "text": "人数填8人"}]
        r = classify_step(s, frame_count=5, cues=cues)
        self.assertEqual(r["status"], "pending")

    def test_unsupported_unbound(self):
        s = {"title": "选择2号会议室", "detail": "", "frame_index": 99}
        r = classify_step(s, frame_count=5)
        self.assertEqual(r["status"], "unsupported")

    def test_unsupported_inconsistent_evidence(self):
        s = _step("选择2号会议室", fi=2)
        s["evidence"]["frame_index"] = 3
        r = classify_step(s, frame_count=5)
        self.assertEqual(r["status"], "unsupported")

    def test_annotate_and_distribution(self):
        steps = [_step("选择2号会议室", "选择2号"),
                 _step("点击提交", "点击提交按钮"),
                 {"title": "x", "detail": "", "frame_index": 0}]
        annotate_steps(steps, frame_count=5,
                       ocr_texts=["", "2号会议室", ""])
        dist = status_distribution(steps)
        self.assertEqual(dist["verified"]["count"], 1)
        self.assertEqual(dist["pending"]["count"], 1)
        self.assertEqual(dist["unsupported"]["count"], 1)
        self.assertEqual(dist["conflict"]["count"], 0)
        for s in steps:
            self.assertIn("status_reasons", s)

    def test_marker(self):
        self.assertEqual(status_marker({"status": "verified"}), "")
        self.assertIn("待确认", status_marker({"status": "pending"}))
        self.assertIn("有冲突", status_marker({"status": "conflict"}))
        self.assertIn("无依据",
                      status_marker({"status": "unsupported"}))
        self.assertEqual(status_marker({}), "")

    def test_ocr_lookup_uses_sampled_index_after_refine(self):
        s = _step("选择2号会议室", "选择2号", fi=12, ts=11.0)
        s["evidence"]["sampled_frame_index"] = 2
        s["evidence"]["frame_source"] = "refined"
        r = classify_step(s, frame_count=20,
                          ocr_texts=["", "2号会议室", ""])
        self.assertEqual(r["status"], "verified")


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
class TestRefine(unittest.TestCase):
    def _demo(self):
        from rec2sop.web import _demo_video
        demo = _demo_video()
        if demo is None:
            self.skipTest("demo asset missing")
        return demo

    def test_window_frames_clamped(self):
        from rec2sop.frames import extract_window_frames
        with tempfile.TemporaryDirectory() as td:
            cands = extract_window_frames(self._demo(), 0.0, Path(td))
            self.assertTrue(cands)
            self.assertTrue(all(c.timestamp <= 2.0 for c in cands))
            self.assertTrue(all(c.path.is_file() for c in cands))

    def test_window_frames_bad_video(self):
        from rec2sop.frames import extract_window_frames
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "x.mp4"
            bad.write_bytes(b"not a video")
            self.assertEqual(
                extract_window_frames(bad, 5.0, Path(td) / "c"), [])

    def test_refine_repoints_evidence_and_keeps_sampled(self):
        from rec2sop.frames import Frame
        from rec2sop.pipeline import refine_evidence_frames
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / "frames").mkdir()
            sampled = work / "frames" / "frame_0001.jpg"
            sampled.write_bytes(b"x")
            frames = [Frame(sampled, 5.0, "scene")]
            steps = [_step("点击提交", "点击提交按钮", fi=1, ts=5.0)]
            out, n = refine_evidence_frames(
                self._demo(), steps, frames, work)
            self.assertEqual(n, 1)
            self.assertEqual(len(out), 2)
            ev = steps[0]["evidence"]
            self.assertEqual(ev["frame_source"], "refined")
            self.assertEqual(ev["sampled_frame_index"], 1)
            self.assertEqual(ev["sampled_timestamp_s"], 5.0)
            self.assertLessEqual(abs(ev["timestamp_s"] - 5.0), 2.0)
            self.assertEqual(steps[0]["frame_index"], 2)
            self.assertTrue((work / "frames" / "frame_0002.jpg")
                            .is_file())

    def test_refine_missing_video_falls_back(self):
        from rec2sop.frames import Frame
        from rec2sop.pipeline import refine_evidence_frames
        with tempfile.TemporaryDirectory() as td:
            frames = [Frame(Path(td) / "f.jpg", 5.0, "scene")]
            steps = [_step("点击提交", fi=1, ts=5.0)]
            out, n = refine_evidence_frames(
                Path(td) / "nope.mp4", steps, frames, Path(td))
            self.assertEqual(n, 0)
            self.assertEqual(steps[0]["frame_index"], 1)

    def test_demo_end_to_end_status_and_export(self):
        from rec2sop.pipeline import run
        from rec2sop.vision import MockVisionClient
        from rec2sop.export import load_sop, export_markdown_zip
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "sop-out"
            result = run(self._demo(), out,
                         client=MockVisionClient(lang="zh"),
                         refine_evidence=True)
            steps = result["steps"]
            self.assertTrue(all("status" in s for s in steps))
            dist = result["quality"]["step_status"]
            self.assertEqual(
                sum(v["count"] for v in dist.values()), len(steps))
            # refined frames materialised for offline export
            sop = load_sop(out)
            self.assertEqual(sop["warnings"], [])
            self.assertEqual(len(sop["frames"]), result["frames"])
            blob = export_markdown_zip(sop["frames"], sop["steps"])
            self.assertTrue(blob[:2] == b"PK")
            md = (out / "sop.md").read_text(encoding="utf-8")
            self.assertIn("待确认", md)  # mock steps: pending, kept


class TestQualityStatus(unittest.TestCase):
    def test_distribution_in_quality_report(self):
        from rec2sop.quality import evaluate_quality
        # ts must agree with frame_timestamps[fi-1] (E02 three-
        # timestamp cross-check): frame 2 is at 5 s, not 10 s.
        steps = [_step("选择2号会议室", "选择2号会议室并确认", ts=5.0),
                 _step("点击提交", "点击提交按钮完成", fi=3, ts=10.0)]
        q = evaluate_quality(steps, frame_count=5,
                             frame_timestamps=[0, 5, 10, 15, 20],
                             ocr_texts=["", "2号会议室", "", "", ""])
        self.assertEqual(q["step_status"]["verified"]["count"], 1)
        self.assertEqual(q["step_status"]["pending"]["count"], 1)
        self.assertEqual(q["metrics"]["step_status"],
                         q["step_status"])


if __name__ == "__main__":
    unittest.main()


class TestMockAccounting(unittest.TestCase):
    def test_mock_not_counted_as_model_calls(self):
        from rec2sop.pipeline import generate_steps
        from rec2sop.vision import MockVisionClient
        from rec2sop.web import _demo_video
        demo = _demo_video()
        if demo is None:
            self.skipTest("demo asset missing")
        logs = []
        with tempfile.TemporaryDirectory() as td:
            gen = generate_steps(demo, Path(td),
                                 client=MockVisionClient(lang="zh"),
                                 progress=logs.append)
        self.assertEqual(gen["model_calls"], 0)
        self.assertEqual(gen["mock_calls"], 1)
        self.assertTrue(any("generating mock steps" in m for m in logs))
        self.assertFalse(any("calling vision model" in m for m in logs))


class TestLenientJsonEscape(unittest.TestCase):
    def test_invalid_escape_repaired(self):
        from rec2sop.pipeline import parse_steps
        # model emitted bare backslashes (\U, \d) + bare-y click
        raw = ('[{"title": "open", "detail": "path C:'
               + chr(92) + 'Users' + chr(92) + 'tzq file '
               + chr(92) + 'd", "frame_index": 1,'
               ' "click": {"x": 0.61, 150}}]')
        steps = parse_steps(raw)
        self.assertEqual(len(steps), 1)
        self.assertIsNone(steps[0]["click"])
        self.assertIn("Users", steps[0]["detail"])
