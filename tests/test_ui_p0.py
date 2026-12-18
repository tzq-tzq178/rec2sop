"""UI P0: quality dimensions, undo, mode exclusion, human review."""
import copy
import unittest

from rec2sop import web
from rec2sop.quality import evaluate_quality


def _step(status="pending", human=False):
    return {"title": "打开设置", "detail": "点击设置按钮进入设置页",
            "frame_index": 1, "timestamp": 0.0,
            "evidence": {"kind": "keyframe", "frame_index": 1,
                         "frame_id": "frame_0001", "timestamp_s": 0.0},
            "status": status, "human_reviewed": human,
            "redactions": [], "click": {"x": 0.5, "y": 0.5}}


class QualityDimensions(unittest.TestCase):
    def test_dimensions_separate(self):
        steps = [_step("pending"), _step("verified", human=True),
                 _step("conflict"), _step("unsupported")]
        q = evaluate_quality(steps, frame_count=4)
        d = q["metrics"]["dimensions"]
        self.assertEqual(d["structure"]["score"], q["score"])
        self.assertEqual(d["structure"]["grade"], q["grade"])
        self.assertEqual(d["content"]["pending"], 1)
        self.assertEqual(d["content"]["verified"], 1)
        self.assertEqual(d["content"]["conflict"], 1)
        self.assertEqual(d["content"]["unsupported"], 1)
        self.assertEqual(d["human_review"],
                         {"reviewed": 1, "total": 4,
                          "label": "人工审校"})

    def test_quality_does_not_overwrite_step_status(self):
        steps = [_step("verified", human=True)]
        before = copy.deepcopy(steps)
        evaluate_quality(steps, frame_count=1)
        self.assertEqual(steps, before)


class IndexHtmlP0(unittest.TestCase):
    html = web.INDEX_HTML

    def test_quality_three_dimensions_and_export_gate(self):
        for needle in ("结构检查", "内容核对（机器）", "人工审校",
                       "exportChecklist", "草稿", "sop-draft.",
                       "敏感文本命中", "结构检查已失效"):
            self.assertIn(needle, self.html)

    def test_undo_stack_coverage(self):
        for needle in ("undoStack", "pushUndo", "armTextUndo",
                       "confirmOverwrite", "adoptJob",
                       "与下一步合并", "拆分这一步", "Ctrl"):
            if needle == "Ctrl":
                continue
            self.assertIn(needle, self.html)
        self.assertIn("ev.ctrlKey", self.html)
        # destructive handlers snapshot first
        self.assertGreaterEqual(self.html.count("pushUndo()"), 10)

    def test_modes_mutually_exclusive(self):
        self.assertIn('type="radio" name="editmode" id="redactmode"',
                      self.html)
        self.assertIn('type="radio" name="editmode" id="clickmode"',
                      self.html)
        self.assertNotIn('type="checkbox" id="redactmode"', self.html)
        self.assertNotIn('type="checkbox" id="clickmode"', self.html)

    def test_human_review_separate(self):
        for needle in ("human_reviewed", "我已核对", "人工：已核对",
                       "机器：", "copy.human_reviewed = false",
                       "s.human_reviewed = false"):
            self.assertIn(needle, self.html)

    def test_first_last_move_disabled_and_clearbox_toast(self):
        # R-05: first up / last down rendered disabled, not silent.
        self.assertIn('disabled title="已是第一步"', self.html)
        self.assertIn('disabled title="已是最后一步"', self.html)
        # R-04 tail: clearing redactions announces undo.
        self.assertIn("已清除本步打码，可用「撤销」恢复。", self.html)

    def test_toolbar_css_and_mobile(self):
        self.assertNotIn(".toolbar input{flex:1", self.html)
        self.assertIn(".toolbar input[type=checkbox]", self.html)
        self.assertIn("@media (max-width:640px)", self.html)
        self.assertIn(".step-head{flex-wrap:wrap}", self.html)


if __name__ == "__main__":
    unittest.main()
