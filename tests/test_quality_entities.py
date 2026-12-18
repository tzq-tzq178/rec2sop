"""Quality-credibility round: entity metrics, error categories,
edit preservation. unittest + pytest.

Hard standard: the known corpus object misread (gold 选择2号会议室,
generated 选择3号会议室, token similarity 0.96) must surface as an
entity conflict — coverage metrics alone call that step correct.
"""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

from rec2sop.evaluate import evaluate, extract_entities, render_markdown
from rec2sop.export import (export_html, export_markdown_zip,
                            export_pdf, load_sop)
from rec2sop.quality import error_categories, evaluate_quality

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "evaluation" / "corpus"
RESULTS = ROOT / "evaluation" / "results"


def _corpus(name):
    gold = json.loads((CORPUS / f"{name}.gold.json")
                      .read_text(encoding="utf-8"))["steps"]
    gen = json.loads((RESULTS / name / "steps.json")
                     .read_text(encoding="utf-8"))["steps"]
    return gold, gen


class TestEntityExtraction(unittest.TestCase):
    def test_slots(self):
        ent = extract_entities(
            "在会议日期输入框中填写 2026-12-22，选择2号会议室，"
            "金额 386.50，单号 BX-2026-0417，型号 M220")
        self.assertEqual(ent["date"], {"2026-12-22"})
        self.assertEqual(ent["num:号"], {"2"})
        self.assertEqual(ent["amount"], {"386.50"})
        self.assertIn("BX-2026-0417", ent["code"])
        self.assertIn("M220", ent["code"])

    def test_value_phrase_not_greedy(self):
        ent = extract_entities("在会议主题输入框中填写季度复盘会")
        self.assertIn("季度复盘会", ent["value"])
        ent = extract_entities("选择费用类别为餐饮")
        self.assertIn("餐饮", ent["value"])


class TestEntityConflicts(unittest.TestCase):
    def test_known_misread_is_caught(self):
        gold, gen = _corpus("meeting")
        r = evaluate(gold, gen)
        self.assertEqual(len(r["entity_conflicts"]), 1)
        c = r["entity_conflicts"][0]
        self.assertEqual((c["slot"], c["gold_value"],
                          c["generated_values"]),
                         ("num:号", "2", ["3"]))
        # The pair still matches on coverage — that is the point.
        pair = [p for p in r["pairs"] if p["gold"] == 2][0]
        self.assertGreater(pair["similarity"], 0.9)
        self.assertTrue(pair["entity_conflicts"])
        self.assertIn("实体冲突", render_markdown("meeting", r))

    def test_corpus_entity_totals(self):
        total = found = conflicts = 0
        for gold_path in sorted(CORPUS.glob("*.gold.json")):
            name = gold_path.name.replace(".gold.json", "")
            r = evaluate(*_corpus(name))
            total += r["entity_total"]
            found += r["entity_found"]
            conflicts += len(r["entity_conflicts"])
            self.assertIsNotNone(r["entity_accuracy"], name)
            self.assertIsNotNone(r["action_accuracy"], name)
        # 6 recordings, 29 gold steps: exactly one entity conflict
        # in the whole corpus (the meeting-room misread).
        self.assertEqual(conflicts, 1)
        self.assertEqual((found, total), (34, 40))

    def test_wrong_date_and_code_conflict(self):
        gold = [{"title": "填写会议日期", "detail": "在会议日期输入框中填写 2026-12-22"}]
        gen = [{"title": "输入会议日期", "detail": "在会议日期输入框中输入 2026-12-23",
                "frame_index": 1, "timestamp": 1.0}]
        r = evaluate(gold, gen)
        self.assertEqual(r["entity_conflicts"][0]["slot"], "date")
        self.assertLess(r["entity_accuracy"], 1.0)

    def test_missing_entity_is_not_conflict(self):
        gold = [{"title": "点击提交并确认",
                 "detail": "页面显示单号 BX-2026-0417"}]
        gen = [{"title": "点击提交", "detail": "点击提交按钮",
                "frame_index": 1, "timestamp": 1.0}]
        r = evaluate(gold, gen)
        self.assertEqual(r["entity_conflicts"], [])
        self.assertEqual(r["pairs"][0]["missing_entities"],
                         ["code=BX-2026-0417"])
        self.assertFalse(r["pairs"][0]["result_ok"])

    def test_evidence_unsupported_rate(self):
        gold = [{"title": "点击保存", "detail": "点击保存按钮"}]
        gen = [{"title": "点击保存", "detail": "点击保存按钮",
                "frame_index": 1, "timestamp": 1.0},
               {"title": "多余步骤", "detail": "模型编的步骤内容"}]
        r = evaluate(gold, gen)
        self.assertEqual(r["evidence_unsupported_rate"], 0.5)


class TestErrorCategories(unittest.TestCase):
    def test_categories_present_and_counted(self):
        steps = [
            {"title": "点击某个按钮", "detail": "短",
             "frame_index": 1},
            {"title": "填写密码", "detail": "password: hunter2secret",
             "frame_index": 1, "timestamp": 0.0},
        ]
        r = evaluate_quality(steps, frame_count=10)
        cats = r["error_categories"]
        self.assertEqual(set(cats), {"omission", "object_action",
                                     "unsupported", "screenshot",
                                     "sensitive"})
        self.assertGreater(cats["object_action"]["count"], 0)
        self.assertGreater(cats["unsupported"]["count"], 0)
        self.assertGreater(cats["sensitive"]["count"], 0)
        # Masked sample only — the raw secret never appears.
        self.assertNotIn("hunter2secret", json.dumps(r))
        # Legacy total score still there.
        self.assertIn("score", r)
        self.assertIn("grade", r)

    def test_clean_steps_zero_categories(self):
        steps = [{"title": "点击保存按钮",
                  "detail": "点击右下角保存按钮，页面显示已保存",
                  "frame_index": 1, "timestamp": 0.0,
                  "click": {"x": 0.9, "y": 0.9}}]
        r = evaluate_quality(steps, frame_count=1,
                             frame_timestamps=[0.0])
        self.assertTrue(all(c["count"] == 0
                            for c in r["error_categories"].values()))
        self.assertEqual(r["score"], 100)

    def test_every_issue_code_mapped(self):
        cats = error_categories(
            [{"code": "sensitive_text"}, {"code": "unknown_code"}])
        self.assertEqual(cats["sensitive"]["count"], 1)


class TestEditPreservation(unittest.TestCase):
    """Generate -> edit text/screenshot/redaction -> save -> reopen
    -> export: user edits must survive every hop."""

    def _make_sop(self, td: Path) -> Path:
        frames = td / "frames"
        frames.mkdir()
        for i, color in enumerate([(240, 240, 240), (200, 220, 255),
                                   (255, 240, 200)], 1):
            img = Image.new("RGB", (320, 200), color)
            for x in range(10, 120, 6):  # secret-looking stripes
                for y in range(10, 40):
                    img.putpixel((x, y), (0, 0, 0))
            img.save(frames / f"frame_{i:04d}.jpg")
        data = {"steps": [
            {"title": "原始标题一", "detail": "原始详情一，足够长的内容",
             "frame_index": 1, "timestamp": 0.0},
            {"title": "原始标题二", "detail": "原始详情二，足够长的内容",
             "frame_index": 2, "timestamp": 5.0}],
            "frames": 3, "frame_timestamps": [0.0, 5.0, 9.0]}
        (td / "steps.json").write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return td

    def test_edits_survive_save_reopen_export(self):
        with tempfile.TemporaryDirectory() as td:
            sop = self._make_sop(Path(td))
            loaded = load_sop(sop)
            steps = loaded["steps"]
            # User edits: retitle, rewrite detail, swap screenshot
            # to frame 3, add a redaction box, add a click marker.
            steps[0]["title"] = "用户改的标题"
            steps[0]["detail"] = "用户改的详情，包含关键说明文字"
            steps[0]["frame_index"] = 3
            steps[0]["redactions"] = [
                {"x": 0.0, "y": 0.0, "w": 0.4, "h": 0.25}]
            steps[0]["click"] = {"x": 0.5, "y": 0.5}
            steps[1]["title"] = "第二步也改了"
            data = loaded["data"]
            data["steps"] = steps
            (sop / "steps.json").write_text(
                json.dumps(data, ensure_ascii=False),
                encoding="utf-8")

            reopened = load_sop(sop)
            rsteps = reopened["steps"]
            self.assertEqual(rsteps[0]["title"], "用户改的标题")
            self.assertEqual(rsteps[0]["frame_index"], 3)
            self.assertEqual(len(rsteps[0]["redactions"]), 1)
            self.assertEqual(rsteps[0]["click"], {"x": 0.5, "y": 0.5})

            frames = reopened["frames"]
            md_zip = export_markdown_zip(frames, rsteps, "测试")
            with zipfile.ZipFile(io.BytesIO(md_zip)) as z:
                md = z.read("sop.md").decode("utf-8")
                shots = [n for n in z.namelist()
                         if n.endswith(".jpg")]
                shot1 = Image.open(io.BytesIO(z.read(shots[0])))
            self.assertIn("用户改的标题", md)
            self.assertIn("用户改的详情", md)
            self.assertIn("第二步也改了", md)
            self.assertNotIn("原始标题", md)
            # Screenshot is frame 3 (warm tint), redaction applied:
            # secret stripes in the top-left are blurred away.
            region = [shot1.getpixel((x, 20)) for x in range(10, 110)]
            self.assertTrue(all(30 < px[0] < 250 for px in region))
            corner = shot1.getpixel((shot1.width - 5,
                                     shot1.height - 5))
            self.assertGreater(corner[0], corner[2])  # frame 3 tint

            html = export_html(frames, rsteps, "测试").decode("utf-8")
            self.assertIn("用户改的标题", html)
            pdf = export_pdf(frames, rsteps, "测试")
            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertGreater(len(pdf), 1000)


if __name__ == "__main__":
    unittest.main()
