"""Gold evidence anchors: corpus screenshot match is measured, not n/a."""
import importlib.util
import json
import sys
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEGMENTS = ["expense", "meeting", "settings", "leave", "inventory", "todo"]
# ffprobe durations of the committed corpus videos (seconds, rounded up)
DURATIONS = {"expense": 15.2, "meeting": 13.7, "settings": 9.2,
             "leave": 22.2, "inventory": 9.7, "todo": 14.7}


def _load_recorder():
    # record_corpus imports tkinter at module level; stub it so the
    # Gold/rec_now logic is testable on headless CI without Tk.
    sys.modules.setdefault("tkinter", types.ModuleType("tkinter"))
    spec = importlib.util.spec_from_file_location(
        "record_corpus", ROOT / "tools" / "record_corpus.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CorpusAnchorTests(unittest.TestCase):
    def test_every_gold_step_anchored_monotonic_in_duration(self):
        total = 0
        for name in SEGMENTS:
            gold = json.loads((ROOT / "evaluation" / "corpus"
                               / f"{name}.gold.json").read_text("utf-8"))
            self.assertIn("anchor_source", gold, name)
            stamps = [s["timestamp_s"] for s in gold["steps"]]
            total += len(stamps)
            self.assertTrue(all(isinstance(t, (int, float)) and t > 0
                                for t in stamps), name)
            self.assertEqual(stamps, sorted(stamps), name)
            self.assertLessEqual(stamps[-1], DURATIONS[name], name)
        self.assertEqual(total, 29)

    def test_screenshot_match_measured_on_committed_results(self):
        from rec2sop.evaluate import evaluate, load_steps
        anchored = matched_ok = 0
        for name in SEGMENTS:
            gold = load_steps(ROOT / "evaluation" / "corpus"
                              / f"{name}.gold.json")
            gen = load_steps(ROOT / "evaluation" / "results" / name
                             / "steps.json")
            r = evaluate(gold, gen)
            self.assertIsNotNone(r["screenshot_match"], name)
            self.assertEqual(r["screenshot_anchored_pairs"], r["matched"],
                             name)
            anchored += r["screenshot_anchored_pairs"]
            matched_ok += round(r["screenshot_match"]
                                * r["screenshot_anchored_pairs"])
        self.assertEqual(anchored, 29)
        # 24/29 at the 2 s tolerance when anchors landed; a regression
        # in matching/evidence binding should move this visibly.
        self.assertEqual(matched_ok, 24)

    def test_recorder_gold_stamps_append_time(self):
        mod = _load_recorder()
        gold = mod.Gold()
        gold.append({"title": "before recording", "detail": "x"})
        self.assertNotIn("timestamp_s", gold[0])
        mod._REC_T0 = time.time() - 3.0
        try:
            gold.append({"title": "during", "detail": "y"})
            self.assertAlmostEqual(gold[1]["timestamp_s"], 3.0, delta=0.5)
            # a pre-captured stamp (click before its dialog) is kept
            gold.append({"title": "pre", "detail": "z", "timestamp_s": 1.25})
            self.assertEqual(gold[2]["timestamp_s"], 1.25)
            # a None pre-stamp (captured outside record()) is replaced
            gold.append({"title": "none", "detail": "w",
                         "timestamp_s": None})
            self.assertIsInstance(gold[3]["timestamp_s"], float)
        finally:
            mod._REC_T0 = None


if __name__ == "__main__":
    unittest.main()
