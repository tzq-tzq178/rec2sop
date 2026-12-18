"""UX/accuracy/perf round: progress + --quiet, argument preflight,
merge_steps precision/recall fixes, prompt rule 3c, cap_frames(1)."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from rec2sop.__main__ import main
from rec2sop.frames import Frame, cap_frames
from rec2sop.pipeline import PROMPTS, merge_steps

DEMO = Path(__file__).resolve().parent.parent / "examples" / "demo.mp4"


def step(title, detail, frame):
    return {"title": title, "detail": detail, "frame_index": frame,
            "click": None}


class MergeStepsTest(unittest.TestCase):
    def test_same_title_far_apart_is_repeated_action_not_duplicate(self):
        steps = [step("点击保存", "点击保存按钮保存草稿", 2),
                 step("点击保存", "再次点击保存按钮保存修改", 9)]
        self.assertEqual(len(merge_steps(steps)), 2)

    def test_same_title_adjacent_still_merges(self):
        steps = [step("点击保存", "点击保存", 2),
                 step("点击保存", "点击保存按钮，等待提示", 3)]
        merged = merge_steps(steps)
        self.assertEqual(len(merged), 1)
        self.assertIn("等待提示", merged[0]["detail"])

    def test_empty_detail_does_not_swallow_same_frame_step(self):
        steps = [step("打开菜单", "", 4),
                 step("选择导出", "点击导出选项生成文件", 4)]
        self.assertEqual(len(merge_steps(steps)), 2)

    def test_adjacent_restatement_merges(self):
        steps = [step("提交申请", "点击提交申请按钮完成提交", 5),
                 step("完成提交", "点击提交申请按钮完成提交，等待结果", 6)]
        self.assertEqual(len(merge_steps(steps)), 1)

    def test_identical_generic_detail_not_merged(self):
        steps = [step("步骤一", "点击按钮完成这一步操作", 3),
                 step("步骤二", "点击按钮完成这一步操作", 4)]
        self.assertEqual(len(merge_steps(steps)), 2)

    def test_distinct_adjacent_steps_kept(self):
        steps = [step("输入姓名", "在姓名框输入张小明", 3),
                 step("输入金额", "在金额框输入386.50元", 4)]
        self.assertEqual(len(merge_steps(steps)), 2)


class PromptTest(unittest.TestCase):
    def test_focus_then_type_rule_in_every_language(self):
        for lang, prompt in PROMPTS.items():
            self.assertIn("3c.", prompt, lang)


class CapFramesTest(unittest.TestCase):
    def test_cap_one_keeps_one_frame_not_all(self):
        frames = [Frame(Path(f"f{i}.jpg"), float(i)) for i in range(5)]
        self.assertEqual(len(cap_frames(frames, 1)), 1)


class CliUxTest(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = main(argv)
            except SystemExit as e:  # argparse errors
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_progress_on_stderr_stdout_stays_json(self):
        with tempfile.TemporaryDirectory() as td:
            code, out, err = self.run_cli(
                [str(DEMO), "-o", str(Path(td) / "sop.md"), "--mock"])
        self.assertEqual(code, 0)
        self.assertIn("[rec2sop] extracting keyframes", err)
        self.assertIn("generating mock steps", err)
        self.assertNotIn("calling vision model", err)
        json.loads(out)  # stdout is pure JSON

    def test_quiet_suppresses_progress(self):
        with tempfile.TemporaryDirectory() as td:
            code, out, err = self.run_cli(
                [str(DEMO), "-o", str(Path(td) / "sop.md"),
                 "--mock", "--quiet"])
        self.assertEqual(code, 0)
        self.assertNotIn("[rec2sop]", err)
        json.loads(out)

    def test_bad_numeric_args_exit_2_before_work(self):
        for argv in ([str(DEMO), "--mock", "--max-frames", "1"],
                     [str(DEMO), "--mock", "--scene-threshold", "2"],
                     [str(DEMO), "--mock", "--min-interval", "-1"],
                     [str(DEMO), "--mock", "--jobs", "0"],
                     [str(DEMO), "--mock", "--min-quality", "101"],
                     [str(DEMO), "--mock", "--subtitles", "nope.srt"],
                     [str(DEMO), "--mock", "--plugin-dir", "nope-dir"],
                     ["serve", "--port", "70000"],
                     ["eval", "a.json", "b.json", "--threshold", "2"],
                     ["check", "x.json", "--min-quality", "-1"]):
            code, _, err = self.run_cli(argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("error", err.lower(), argv)

    def test_check_malformed_json_clean_error(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "steps.json"
            bad.write_text("{not json", encoding="utf-8")
            code, _, err = self.run_cli(["check", str(bad)])
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)


if __name__ == "__main__":
    unittest.main()
