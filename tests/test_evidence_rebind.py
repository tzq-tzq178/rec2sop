"""Evidence-frame rebinding: spread shared frames to result frames.

The model binds steps to the frame where the action starts, so
consecutive steps share one early frame while later keyframes show
their results (corpus screenshot_match 24/29, misses biased early).
attach_evidence now spreads evidence monotonically, capped at one
maximum sampling period (4 s) from the model's chosen frame.
"""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rec2sop.evaluate import evaluate, load_steps
from rec2sop.frames import Frame
from rec2sop.pipeline import PROMPTS, attach_evidence

SEGMENTS = ["expense", "meeting", "settings", "leave", "inventory",
            "todo"]


def _frames(stamps):
    return [Frame(Path(f"/tmp/frame_{i + 1:04d}.jpg"), ts, "sample")
            for i, ts in enumerate(stamps)]


def _steps(fis):
    return [{"title": f"s{i}", "detail": "x", "frame_index": fi}
            for i, fi in enumerate(fis)]


class RebindUnitTests(unittest.TestCase):
    def test_shared_frame_spreads_to_next_keyframe(self):
        steps = _steps([2, 2, 3])
        attach_evidence(steps, _frames([0.0, 2.0, 4.0, 6.0]))
        # spreading cascades: the third step keeps its own result
        # frame instead of sharing the second step's new frame
        self.assertEqual([s["frame_index"] for s in steps], [2, 3, 4])
        self.assertEqual(steps[1]["timestamp"], 4.0)
        self.assertEqual(steps[1]["evidence"]["model_frame_index"], 2)
        self.assertNotIn("model_frame_index", steps[0]["evidence"])

    def test_distinct_frames_unchanged(self):
        steps = _steps([1, 3, 4])
        attach_evidence(steps, _frames([0.0, 2.0, 4.0, 6.0]))
        self.assertEqual([s["frame_index"] for s in steps], [1, 3, 4])
        for s in steps:
            self.assertNotIn("model_frame_index", s["evidence"])

    def test_gap_cap_blocks_long_drag(self):
        # Next keyframe is 9 s past the model's frame: evidence must
        # not be dragged across a long static stretch.
        steps = _steps([2, 2])
        attach_evidence(steps, _frames([0.0, 2.0, 11.0]))
        self.assertEqual([s["frame_index"] for s in steps], [2, 2])

    def test_last_frame_cannot_spread(self):
        steps = _steps([3, 3])
        attach_evidence(steps, _frames([0.0, 2.0, 4.0]))
        self.assertEqual([s["frame_index"] for s in steps], [3, 3])

    def test_evidence_never_moves_earlier_than_previous(self):
        steps = _steps([3, 2, 2])
        attach_evidence(steps, _frames([0.0, 2.0, 4.0, 6.0, 8.0]))
        fis = [s["frame_index"] for s in steps]
        self.assertEqual(fis, sorted(fis))
        self.assertGreaterEqual(fis[1], 3)

    def test_prompt_asks_for_result_frame_all_languages(self):
        markers = {"zh": "结果帧", "en": "result frame",
                   "ja": "結果フレーム", "ko": "결과 프레임",
                   "es": "fotograma de resultado"}
        for lang, marker in markers.items():
            self.assertIn(marker, PROMPTS[lang], lang)


class CorpusRebindTests(unittest.TestCase):
    """Quantified on the committed corpus results (same model output,
    rebinding applied after the fact): 24/29 -> 27/29, no segment
    regresses. Scripted corpus only; human recordings still zero."""

    def _score(self, rebind):
        per_segment = {}
        ok = anchored = 0
        for name in SEGMENTS:
            gold = load_steps(ROOT / "evaluation" / "corpus"
                              / f"{name}.gold.json")
            doc = json.loads((ROOT / "evaluation" / "results" / name
                              / "steps.json").read_text("utf-8"))
            steps = copy.deepcopy(doc["steps"])
            if rebind:
                # Restore the model's original binding first if a
                # future results refresh already carries rebinding.
                for s in steps:
                    ev = s.get("evidence") or {}
                    if "model_frame_index" in ev:
                        s["frame_index"] = ev["model_frame_index"]
                attach_evidence(steps,
                                _frames(doc["frame_timestamps"]))
            r = evaluate(gold, steps)
            per_segment[name] = r["screenshot_match"]
            ok += round(r["screenshot_match"]
                        * r["screenshot_anchored_pairs"])
            anchored += r["screenshot_anchored_pairs"]
        return ok, anchored, per_segment

    def test_corpus_screenshot_match_improves_without_regression(self):
        base_ok, anchored, base = self._score(rebind=False)
        new_ok, _, new = self._score(rebind=True)
        self.assertEqual((base_ok, anchored), (24, 29))
        self.assertEqual(new_ok, 27)
        for name in SEGMENTS:
            self.assertGreaterEqual(new[name], base[name], name)
        self.assertEqual(new["meeting"], 0.8)   # was 0.4
        self.assertEqual(new["leave"], round(6 / 7, 4))  # was 5/7


if __name__ == "__main__":
    unittest.main()
