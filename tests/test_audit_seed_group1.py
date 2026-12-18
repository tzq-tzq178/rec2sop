"""Seed must-fix group 1 (astra audit + doubao cross-check):
evidence binding honesty E01/E07/E03/E04, quality grade cap Q04,
verified-label wording E06."""
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rec2sop.frames import Frame
from rec2sop.pipeline import attach_evidence, parse_steps
from rec2sop.quality import evaluate_quality
from rec2sop.status import classify_step


def _step(fi=2, ts=5.0, title="进入3号会议室",
          detail="点击进入3号会议室确认"):
    return {"title": title, "detail": detail, "frame_index": fi,
            "timestamp": ts,
            "evidence": {"kind": "keyframe", "frame_index": fi,
                         "timestamp_s": ts}}


class BindingTest(unittest.TestCase):
    def test_missing_evidence_unsupported(self):
        s = _step()
        del s["evidence"]
        r = classify_step(s, frame_count=3,
                          frame_timestamps=[0, 5, 10],
                          ocr_texts=["", "3号会议室", ""])
        self.assertEqual(r["status"], "unsupported")

    def test_non_dict_and_empty_evidence_unsupported(self):
        for ev in (None, {}, "x", []):
            s = _step()
            s["evidence"] = ev
            self.assertEqual(
                classify_step(s, frame_count=3)["status"],
                "unsupported", ev)

    def test_zero_frames_unsupported(self):
        r = classify_step(_step(fi=1, ts=0.0), frame_count=0,
                          frame_timestamps=[])
        self.assertEqual(r["status"], "unsupported")

    def test_inf_and_nan_timestamp_unsupported(self):
        for bad in (math.inf, -math.inf, math.nan):
            s = _step(ts=bad)
            self.assertEqual(
                classify_step(s, frame_count=3)["status"],
                "unsupported", bad)

    def test_three_timestamps_must_agree(self):
        # top-level disagrees with evidence
        s = _step(ts=5.0)
        s["timestamp"] = 100.0
        self.assertEqual(classify_step(
            s, frame_count=3, frame_timestamps=[0, 5, 10],
            ocr_texts=["", "3号会议室", ""])["status"],
            "unsupported")
        # evidence disagrees with frame table
        s = _step(ts=9.0)
        self.assertEqual(classify_step(
            s, frame_count=3, frame_timestamps=[0, 5, 10],
            ocr_texts=["", "3号会议室", ""])["status"],
            "unsupported")
        # all three agree -> verified still reachable
        r = classify_step(_step(), frame_count=3,
                          frame_timestamps=[0, 5, 10],
                          ocr_texts=["", "3号会议室", ""])
        self.assertEqual(r["status"], "verified")

    def test_fractional_frame_index_unsupported(self):
        s = _step()
        s["frame_index"] = 1.9
        s["evidence"]["frame_index"] = 1.9
        self.assertEqual(classify_step(s, frame_count=3)["status"],
                         "unsupported")


class CurrentFrameConflictTest(unittest.TestCase):
    def test_neighbour_hit_cannot_override_current_conflict(self):
        # E04: current frame says 2号， neighbour says 3号， step 3号.
        r = classify_step(_step(), frame_count=3,
                          frame_timestamps=[0, 5, 10],
                          ocr_texts=["3号会议室", "2号会议室", ""])
        self.assertEqual(r["status"], "conflict")

    def test_subtitle_hit_cannot_override_current_conflict(self):
        cues = [{"start": 4, "end": 6, "text": "进入3号会议室"}]
        r = classify_step(_step(), frame_count=3,
                          frame_timestamps=[0, 5, 10],
                          ocr_texts=["", "2号会议室", ""], cues=cues)
        self.assertEqual(r["status"], "conflict")

    def test_current_frame_hit_still_verified(self):
        r = classify_step(_step(), frame_count=3,
                          frame_timestamps=[0, 5, 10],
                          ocr_texts=["2号会议室", "3号会议室", ""])
        self.assertEqual(r["status"], "verified")


class RawFrameIndexTest(unittest.TestCase):
    def _frames(self):
        return [Frame(Path("/tmp") / f"frame_{i:04d}.jpg",
                      float(i * 5), "scene") for i in range(1, 4)]

    def test_hallucinated_index_recorded(self):
        steps = [{"title": "a", "detail": "x", "frame_index": 999}]
        attach_evidence(steps, self._frames())
        ev = steps[0]["evidence"]
        self.assertEqual(ev["frame_index"], 3)
        self.assertEqual(ev["raw_frame_index"], 999)
        self.assertTrue(ev["frame_index_corrected"])

    def test_valid_index_no_correction_record(self):
        steps = [{"title": "a", "detail": "x", "frame_index": 2}]
        attach_evidence(steps, self._frames())
        self.assertNotIn("raw_frame_index", steps[0]["evidence"])
        self.assertNotIn("frame_index_corrected",
                         steps[0]["evidence"])

    def test_parse_invalid_index_keeps_raw(self):
        steps = parse_steps(
            '[{"title": "打开设置", "detail": "点击齿轮",'
            ' "frame_index": "abc"},'
            ' {"title": "保存", "detail": "点击保存"}]')
        self.assertEqual(steps[0]["raw_frame_index"], "abc")
        self.assertIsNone(steps[1]["raw_frame_index"])
        attach_evidence(steps, self._frames())
        for s in steps:
            self.assertTrue(
                s["evidence"]["frame_index_corrected"], s)
        self.assertEqual(steps[0]["evidence"]["raw_frame_index"],
                         "abc")
        self.assertIsNone(steps[1]["evidence"]["raw_frame_index"])


class GradeCapTest(unittest.TestCase):
    def _clean(self, n, bound):
        steps = []
        for i in range(n):
            s = {"title": f"打开页面{i}",
                 "detail": "点击按钮进入页面并确认显示结果",
                 "frame_index": 1, "click": {"x": 0.5, "y": 0.5}}
            if i < bound:
                s["timestamp"] = 0.0
                s["evidence"] = {"frame_index": 1,
                                 "timestamp_s": 0.0}
            steps.append(s)
        return steps

    def test_no_evidence_caps_at_d(self):
        r = evaluate_quality(self._clean(10, 0), frame_count=1)
        self.assertEqual(r["metrics"]["evidence_bound"], 0)
        self.assertIn(r["grade"], "DF")
        self.assertEqual(r["metrics"]["evidence_grade_cap"], "D")

    def test_under_half_bound_caps_at_c(self):
        r = evaluate_quality(self._clean(10, 4), frame_count=1)
        self.assertIn(r["grade"], "CDF")
        self.assertEqual(r["metrics"]["evidence_grade_cap"], "C")

    def test_fully_bound_no_cap(self):
        r = evaluate_quality(self._clean(4, 4), frame_count=1)
        self.assertIsNone(r["metrics"]["evidence_grade_cap"])
        self.assertIn(r["grade"], "AB")

    def test_zero_frames_not_bound(self):
        r = evaluate_quality(self._clean(2, 2), frame_count=0)
        self.assertEqual(r["metrics"]["evidence_bound"], 0)
        self.assertIn(r["grade"], "DF")

    def test_inf_timestamp_not_bound(self):
        steps = self._clean(1, 1)
        steps[0]["timestamp"] = math.inf
        steps[0]["evidence"]["timestamp_s"] = math.inf
        r = evaluate_quality(steps, frame_count=1)
        self.assertEqual(r["metrics"]["evidence_bound"], 0)


class VerifiedWordingTest(unittest.TestCase):
    def test_ui_verified_label_explained(self):
        from rec2sop import web
        self.assertIn("已验证 = 命名实体在证据文本中出现",
                      web.INDEX_HTML)


if __name__ == "__main__":
    unittest.main()
