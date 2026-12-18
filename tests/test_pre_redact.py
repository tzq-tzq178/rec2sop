"""Pre-send redaction: fixed regions masked before OCR/model call."""
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from rec2sop.pipeline import generate_steps, run
from rec2sop.preflight import apply_pre_redaction, parse_pre_redact_boxes
from rec2sop.vision import privacy_notice

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo.mp4"


class TestParseBoxes(unittest.TestCase):
    def test_valid_and_edge_clamp(self):
        boxes = parse_pre_redact_boxes(["0,0,1,0.08", "0.9,0.9,0.2,0.2"])
        self.assertEqual(boxes[0], {"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.08})
        self.assertAlmostEqual(boxes[1]["w"], 0.1)
        self.assertAlmostEqual(boxes[1]["h"], 0.1)

    def test_rejects_bad_specs(self):
        for bad in ["1,2,3", "a,b,c,d", "-0.1,0,0.5,0.5", "0,0,0,0.5",
                    "0,0,0.5,0", "1,0,0.5,0.5", "nan,0,0.5,0.5",
                    "inf,0,0.5,0.5", ""]:
            with self.assertRaises(ValueError, msg=bad):
                parse_pre_redact_boxes([bad])

    def test_box_cap(self):
        with self.assertRaises(ValueError):
            parse_pre_redact_boxes(["0,0,0.1,0.1"] * 21)

    def test_empty_is_noop(self):
        self.assertEqual(parse_pre_redact_boxes([]), [])
        self.assertEqual(parse_pre_redact_boxes(None), [])


class TestApplyMasking(unittest.TestCase):
    def test_solid_fill_in_place(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f.png"
            Image.new("RGB", (200, 100), (255, 255, 255)).save(p)
            n = apply_pre_redaction(
                [p], parse_pre_redact_boxes(["0,0,1,0.1"]))
            self.assertEqual(n, 1)
            with Image.open(p) as img:
                self.assertEqual(img.getpixel((100, 5)), (0, 0, 0))
                self.assertEqual(img.getpixel((100, 50)), (255, 255, 255))

    def test_no_boxes_no_touch(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f.png"
            Image.new("RGB", (10, 10), (9, 9, 9)).save(p)
            before = p.read_bytes()
            self.assertEqual(apply_pre_redaction([p], []), 0)
            self.assertEqual(p.read_bytes(), before)


class TestPrivacyNotice(unittest.TestCase):
    def test_masked_regions_disclosed(self):
        class C:
            provider, model = "bailian", "qwen3-vl-plus"
            base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
        note = privacy_notice(C(), 8, pre_redacted=2)
        self.assertIn("2 region(s) pre-masked", note)
        self.assertNotIn("pre-masked", privacy_notice(C(), 8))


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestMaskedBeforeSend(unittest.TestCase):
    def test_stub_sees_masked_frames_and_record_kept(self):
        seen = []

        class Stub:
            usage = {}

            def chat_with_images(self, paths, prompt, max_tokens=3000):
                # Capture pixels at call time: proof masking happened
                # BEFORE the (would-be) send, not at export.
                for path in paths:
                    with Image.open(path) as img:
                        w, h = img.size
                        seen.append(img.convert("RGB").getpixel(
                            (w // 2, max(0, int(h * 0.02)))))
                return json.dumps([{"title": "操作", "detail": "明确操作",
                                    "frame_index": 1, "click": None}])

        boxes = parse_pre_redact_boxes(["0,0,1,0.08"])
        with tempfile.TemporaryDirectory() as d:
            gen = generate_steps(DEMO, Path(d), client=Stub(),
                                 pre_redact_boxes=boxes)
            self.assertTrue(seen)
            for px in seen:  # JPEG frames: near-black, not exact
                self.assertLess(sum(px), 60, px)
            self.assertEqual(gen["pre_redaction"]["boxes"], boxes)
            self.assertEqual(gen["pre_redaction"]["frames_masked"],
                             len(gen["frames"]))

    def test_run_writes_record_to_steps_json(self):
        class Stub:
            usage = {}

            def chat_with_images(self, paths, prompt, max_tokens=3000):
                return json.dumps([{"title": "操作", "detail": "明确操作",
                                    "frame_index": 1, "click": None}])

        boxes = parse_pre_redact_boxes(["0,0,1,0.08"])
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "out"
            result = run(DEMO, out, client=Stub(),
                         pre_redact_boxes=boxes)
            self.assertEqual(result["pre_redaction"]["boxes"], boxes)
            saved = json.loads(
                (out / ".rec2sop" / "steps.json").read_text(encoding="utf-8")
                if (out / ".rec2sop" / "steps.json").exists()
                else next(out.rglob("steps.json")).read_text(encoding="utf-8"))
            self.assertEqual(saved["pre_redaction"]["boxes"], boxes)


if __name__ == "__main__":
    unittest.main()
