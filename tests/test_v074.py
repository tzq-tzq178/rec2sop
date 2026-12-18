"""External-review round: evidence linkage, eval metrics, privacy
pre-send notice, provider capability honesty."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rec2sop.evaluate import evaluate, render_markdown
from rec2sop.frames import Frame
from rec2sop.pipeline import attach_evidence
from rec2sop.quality import evaluate_quality
from rec2sop.vision import (MockVisionClient, VisionClient,
                            endpoint_is_local, privacy_notice)


def _frames(tmp="/tmp"):
    return [Frame(Path(tmp) / "frame_0001.jpg", 0.0, "scene"),
            Frame(Path(tmp) / "frame_0002.jpg", 4.25, "sample"),
            Frame(Path(tmp) / "frame_0003.jpg", 9.5, "scene")]


class EvidenceTest(unittest.TestCase):
    def test_attach_evidence_binds_real_frame(self):
        steps = [{"title": "a", "detail": "x", "frame_index": 2},
                 {"title": "b", "detail": "y", "frame_index": 99}]
        attach_evidence(steps, _frames())
        self.assertEqual(steps[0]["timestamp"], 4.25)
        self.assertEqual(steps[0]["evidence"], {
            "kind": "keyframe", "frame_index": 2,
            "frame_id": "frame_0002", "timestamp_s": 4.25,
            "frame_source": "sample"})
        # out-of-range model index clamps to a real frame, not a lie
        self.assertEqual(steps[1]["evidence"]["frame_index"], 3)
        self.assertEqual(steps[1]["evidence"]["timestamp_s"], 9.5)

    def test_quality_evidence_coverage(self):
        bound = [{"title": "保存", "detail": "点击保存按钮确认",
                  "frame_index": 1, "timestamp": 0.0,
                  "evidence": {"frame_index": 1, "timestamp_s": 0.0}}]
        r = evaluate_quality(bound, frame_count=1)
        self.assertEqual(r["metrics"]["evidence_coverage"], 1.0)
        unbound = [{"title": "保存", "detail": "点击保存按钮确认",
                    "frame_index": 1}]
        r = evaluate_quality(unbound, frame_count=1)
        self.assertEqual(r["metrics"]["evidence_coverage"], 0.0)
        self.assertIn("missing_evidence",
                      {i["code"] for i in r["issues"]})
        # legacy steps.json: frame_timestamps supplies the binding
        r = evaluate_quality(unbound, frame_count=1,
                             frame_timestamps=[0.0])
        self.assertEqual(r["metrics"]["evidence_coverage"], 1.0)
        # inconsistent evidence (wrong frame) does not count
        bad = [dict(bound[0], evidence={"frame_index": 2,
                                        "timestamp_s": 0.0})]
        r = evaluate_quality(bad, frame_count=2)
        self.assertEqual(r["metrics"]["evidence_coverage"], 0.0)


class EvalMetricsTest(unittest.TestCase):
    GOLD = [
        {"title": "填写申请人姓名", "detail": "在申请人输入框填写张小明",
         "timestamp_s": 2.0},
        {"title": "点击提交申请", "detail": "点击提交按钮确认成功",
         "timestamp_s": 12.0},
    ]
    GEN = [
        {"title": "填写申请人姓名", "detail": "在申请人输入框填写张小明",
         "frame_index": 2, "timestamp": 3.0,
         "evidence": {"frame_index": 2, "timestamp_s": 3.0}},
        {"title": "打开页面", "detail": "查看表单内容确认无误",
         "frame_index": 3, "timestamp": 6.0,
         "evidence": {"frame_index": 3, "timestamp_s": 6.0}},
        {"title": "点击提交申请", "detail": "点击提交按钮确认成功",
         "frame_index": 5, "timestamp": 20.0,
         "evidence": {"frame_index": 5, "timestamp_s": 20.0}},
    ]

    def test_extended_metrics(self):
        r = evaluate(self.GOLD, self.GEN)
        self.assertEqual(r["recall"], 1.0)
        self.assertAlmostEqual(r["unsupported_step_rate"], 1 / 3,
                               places=3)
        self.assertEqual(r["evidence_coverage"], 1.0)
        # anchored pairs: 2s vs 3s within tolerance, 12s vs 20s not
        self.assertEqual(r["screenshot_anchored_pairs"], 2)
        self.assertEqual(r["screenshot_match"], 0.5)
        self.assertEqual(r["executability_proxy"], 1.0)
        md = render_markdown("seg", r)
        self.assertIn("截图匹配 50%", md)
        self.assertIn("非人工实测", md)

    def test_screenshot_match_na_without_gold_anchors(self):
        gold = [{k: v for k, v in g.items() if k != "timestamp_s"}
                for g in self.GOLD]
        r = evaluate(gold, self.GEN)
        self.assertIsNone(r["screenshot_match"])  # never fake 100%
        self.assertIn("n/a", render_markdown("seg", r))

    def test_executability_proxy_needs_detail_and_evidence(self):
        gen = [dict(self.GEN[0], detail="填", evidence=None,
                    timestamp=None),
               dict(self.GEN[2])]
        r = evaluate(self.GOLD, gen)
        self.assertEqual(r["executability_proxy"], 0.5)
        self.assertEqual(r["evidence_coverage"], 0.5)


class PrivacyNoticeTest(unittest.TestCase):
    def test_mock_and_local_stay_local(self):
        self.assertIn("stay", privacy_notice(MockVisionClient(), 6))
        local = VisionClient(provider="ollama")
        notice = privacy_notice(local, 6)
        self.assertIn("local endpoint", notice)
        self.assertTrue(endpoint_is_local("http://127.0.0.1:11434/v1"))
        self.assertFalse(endpoint_is_local("http://192.168.1.9:11434/v1"))

    def test_remote_notice_names_host_not_key_or_url(self):
        client = VisionClient(
            provider="custom",
            base_url="https://gw.example.com/v1?token=secretpath",
            model="some-vl", api_key="sk-do-not-print")
        notice = privacy_notice(client, 8, transcript=True, ocr=True)
        self.assertIn("8 keyframes", notice)
        self.assertIn("subtitle text", notice)
        self.assertIn("OCR text", notice)
        self.assertIn("gw.example.com", notice)
        self.assertIn("does NOT hide frames from the model", notice)
        self.assertNotIn("sk-do-not-print", notice)
        self.assertNotIn("secretpath", notice)

    def test_web_ui_no_local_only_claim(self):
        from rec2sop.web import INDEX_HTML
        self.assertNotIn("文件只在本机处理", INDEX_HTML)
        self.assertIn("导出打码只在导出时生效", INDEX_HTML)
        self.assertIn("发送前打码", INDEX_HTML)
        self.assertNotIn("。打码只在导出时生效", INDEX_HTML)
        self.assertIn("s.evidence", INDEX_HTML)


if __name__ == "__main__":
    unittest.main()


def tearDownModule():
    # Web jobs live in %TEMP%/rec2sop-job-*; without this the suite
    # leaves dozens of job dirs behind (78 observed in /tmp).
    from rec2sop import web
    web.cleanup_all_jobs()
