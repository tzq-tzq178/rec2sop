"""v0.5.0: providers, subtitle fusion, batch, templates, i18n."""
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image

from rec2sop.batch import collect_inputs, run_batch
from rec2sop.export import export_html, export_markdown_zip
from rec2sop.i18n import LANGS, step_heading, strings
from rec2sop.pipeline import PROMPTS, generate_steps, run
from rec2sop.subtitles import (find_sidecar, format_for_prompt,
                               load_transcript, parse_subtitles)
from rec2sop.templates import load_template, render_template
from rec2sop.vision import (MockVisionClient, VisionClient,
                            resolve_provider)

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo.mp4"
CLEAN_ENV = {k: v for k, v in os.environ.items()
             if not k.startswith("REC2SOP_")
             and k not in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY",
                           "GEMINI_API_KEY", "GOOGLE_API_KEY",
                           "OPENROUTER_API_KEY", "DASHSCOPE_API_KEY")}


def frame_file(td: str) -> Path:
    p = Path(td) / "f.jpg"
    Image.new("RGB", (320, 180), (240, 240, 240)).save(p)
    return p


class TestProviders(unittest.TestCase):
    def test_presets_and_aliases(self):
        self.assertEqual(resolve_provider("claude").name, "anthropic")
        self.assertEqual(resolve_provider("dashscope").name, "bailian")
        with self.assertRaises(ValueError):
            resolve_provider("nope")

    def test_provider_key_env_and_overrides(self):
        with mock.patch.dict(os.environ, {**CLEAN_ENV,
                                          "OPENAI_API_KEY": "sk-x"},
                             clear=True):
            c = VisionClient(provider="openai")
            self.assertEqual(c.api_key, "sk-x")
            self.assertEqual(c.base_url, "https://api.openai.com/v1")
            self.assertEqual(c.model, "gpt-4o")
            c2 = VisionClient(provider="openai", model="gpt-4o-mini",
                              api_key="explicit")
            self.assertEqual((c2.model, c2.api_key),
                             ("gpt-4o-mini", "explicit"))

    def test_rec2sop_env_beats_preset(self):
        # A1 (2026-12-21): an explicit provider now beats REC2SOP_*
        # env (following the README order must not leak frames to a
        # previously configured endpoint); env applies only when no
        # provider is chosen explicitly.
        env = {**CLEAN_ENV, "REC2SOP_MODEL": "my-model",
               "REC2SOP_API_KEY": "k"}
        with mock.patch.dict(os.environ, env, clear=True):
            c = VisionClient(provider="gemini")
            self.assertEqual(c.model, "gemini-2.5-flash")
            self.assertIn("generativelanguage", c.base_url)
            c2 = VisionClient()
            self.assertEqual(c2.model, "my-model")

    def test_ollama_needs_no_key(self):
        with mock.patch.dict(os.environ, CLEAN_ENV, clear=True):
            c = VisionClient(provider="ollama")
            self.assertTrue(c.has_credentials())
            url, body, headers = c.build_request([], "hi")
            self.assertNotIn("Authorization", headers)
            self.assertTrue(url.endswith("/chat/completions"))

    def test_anthropic_wire_format(self):
        with tempfile.TemporaryDirectory() as td:
            c = VisionClient(provider="anthropic", api_key="sk-ant")
            url, body, headers = c.build_request([frame_file(td)], "prompt")
            self.assertTrue(url.endswith("/v1/messages"))
            self.assertEqual(headers["x-api-key"], "sk-ant")
            self.assertEqual(headers["anthropic-version"], "2023-06-01")
            payload = json.loads(body)
            blocks = payload["messages"][0]["content"]
            self.assertEqual(blocks[0]["type"], "image")
            self.assertEqual(blocks[0]["source"]["media_type"], "image/jpeg")
            self.assertEqual(blocks[-1], {"type": "text", "text": "prompt"})
            text = c.parse_response({"content": [
                {"type": "text", "text": "[{\"title\": \"a\"}]"}],
                "usage": {"input_tokens": 5}})
            self.assertIn('"title"', text)
            self.assertEqual(c.usage["input_tokens"], 5)

    def test_openai_wire_format_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            c = VisionClient(provider="openrouter", api_key="k")
            url, body, headers = c.build_request([frame_file(td)], "p")
            self.assertEqual(headers["Authorization"], "Bearer k")
            content = json.loads(body)["messages"][0]["content"]
            self.assertTrue(content[0]["image_url"]["url"]
                            .startswith("data:image/jpeg;base64,"))


SRT = """1
00:00:01,000 --> 00:00:03,500
先点右上角的<b>新建</b>按钮

2
00:01:02,250 --> 00:01:05,000
输入标题，然后保存
"""
VTT = """WEBVTT

NOTE this is a comment

cue-1
00:00.500 --> 00:02.000 align:start
Click <c>Save</c> now

00:03.000 --> 00:04.000
Click Save now
"""


class TestSubtitles(unittest.TestCase):
    def test_parse_srt_and_vtt(self):
        cues = parse_subtitles(SRT)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].start, 1.0)
        self.assertEqual(cues[0].text, "先点右上角的新建按钮")
        self.assertAlmostEqual(cues[1].start, 62.25)
        vtt = parse_subtitles(VTT)
        self.assertEqual(len(vtt), 2)
        self.assertEqual(vtt[0].text, "Click Save now")

    def test_format_merges_duplicates_and_caps(self):
        cues = parse_subtitles(VTT)
        text = format_for_prompt(cues)
        self.assertEqual(text.count("Click Save now"), 1)
        many = parse_subtitles("\n\n".join(
            f"{i}\n00:{i // 60:02d}:{i % 60:02d},000 --> "
            f"00:{i // 60:02d}:{i % 60:02d},900\nline {i} {'x' * 40}"
            for i in range(1, 200)))
        capped = format_for_prompt(many, max_chars=1000)
        self.assertLessEqual(len(capped), 1100)
        self.assertIn("omitted", capped)
        self.assertIn("line 199", capped)  # tail kept

    def test_sidecar_and_explicit_priority(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            video = td / "rec.mp4"
            video.write_bytes(b"x")
            (td / "rec.zh.srt").write_text(SRT, encoding="utf-8")
            self.assertEqual(find_sidecar(video).name, "rec.zh.srt")
            cues, desc, warns = load_transcript(video, td / "work")
            self.assertEqual((len(cues), desc), (2, "sidecar:rec.zh.srt"))
            cues, desc, warns = load_transcript(
                video, td / "work", explicit=td / "missing.srt")
            self.assertEqual(cues, [])
            self.assertTrue(warns)

    @unittest.skipUnless(shutil.which("ffmpeg") and DEMO.is_file(),
                         "ffmpeg/demo required")
    def test_embedded_stream_extraction(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            srt = td / "in.srt"
            srt.write_text(SRT, encoding="utf-8")
            mkv = td / "rec.mkv"
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(DEMO),
                 "-i", str(srt), "-map", "0:v", "-map", "1",
                 "-c:v", "copy", "-c:s", "srt", "-shortest", str(mkv)],
                check=True, timeout=120)
            cues, desc, _ = load_transcript(mkv, td / "work")
            self.assertEqual(desc, "embedded subtitle stream")
            self.assertGreaterEqual(len(cues), 1)

    @unittest.skipUnless(DEMO.is_file(), "demo required")
    def test_transcript_fused_into_prompt(self):
        captured = {}

        class Stub:
            usage = {}

            def chat_with_images(self, paths, prompt, max_tokens=3000):
                captured["prompt"] = prompt
                return json.dumps([{"title": "新建", "detail": "点新建",
                                    "frame_index": 1, "click": None}])

        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            shutil.copy(DEMO, td / "rec.mp4")
            (td / "rec.srt").write_text(SRT, encoding="utf-8")
            gen = generate_steps(td / "rec.mp4", td / "work", client=Stub())
            self.assertIn("旁白字幕", captured["prompt"])
            self.assertIn("先点右上角的新建按钮", captured["prompt"])
            self.assertEqual(gen["transcript_source"], "sidecar:rec.srt")
            self.assertEqual(len(gen["transcript"]), 2)
            # opt-out: no fusion
            generate_steps(td / "rec.mp4", td / "work2", client=Stub(),
                           use_subtitles=False)
            self.assertNotIn("旁白字幕", captured["prompt"])


class TestTemplates(unittest.TestCase):
    CTX = {"title": "T", "source": "rec.mp4", "frame_count": 6,
           "step_count": 2, "date": "2026-12-18",
           "steps": "## 步骤 1：a\n\n![步骤1](s/step-01.jpg)",
           "checklist": "- [ ] a — do a", "transcript": "- [00:01] hi"}

    def test_builtins(self):
        sop = render_template("sop", self.CTX, lang="zh")
        self.assertTrue(sop.startswith("# T"))
        self.assertIn("来源视频：`rec.mp4`，关键帧 6 张，步骤 2 步。", sop)
        tut = render_template("tutorial", self.CTX, lang="en")
        self.assertIn("## Before you start", tut)
        chk = render_template("checklist", self.CTX, lang="zh")
        self.assertIn("- [ ] a — do a", chk)
        mini = render_template("minimal", self.CTX, lang="zh")
        self.assertNotIn("来源视频", mini)

    def test_custom_file_and_unknown_var(self):
        with tempfile.TemporaryDirectory() as td:
            tpl = Path(td) / "my.md"
            tpl.write_text("# $title ($date)\n\n$steps\n\n$unknown $$5\n",
                           encoding="utf-8")
            out = render_template(str(tpl), self.CTX, lang="zh")
            self.assertIn("# T (2026-12-18)", out)
            self.assertIn("$unknown $5", out)
        with self.assertRaises(ValueError):
            load_template("no-such-template")

    def test_export_zip_template(self):
        with tempfile.TemporaryDirectory() as td:
            data = export_markdown_zip(
                [frame_file(td)],
                [{"title": "保存", "detail": "点保存", "frame_index": 1}],
                template="checklist", lang="zh")
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                md = zf.read("sop.md").decode()
            self.assertIn("- [ ] 保存 — 点保存", md)


class TestI18n(unittest.TestCase):
    def test_all_langs_have_prompt_and_strings(self):
        for lang in LANGS:
            self.assertIn("{count}", PROMPTS[lang])
            self.assertIn("{stamps}", PROMPTS[lang])
            PROMPTS[lang].format(count=2, stamps="1@0s")  # no stray braces
            self.assertTrue(strings(lang)["doc_title"])
        self.assertEqual(step_heading(1, "保存", "zh", 3), "步骤 1：保存（3s）")
        self.assertEqual(step_heading(2, "Save", "en", 3), "Step 2: Save (3s)")

    def test_mock_and_html_localized(self):
        out = json.loads(MockVisionClient(lang="ja")
                         .chat_with_images([Path("a.jpg")], "p"))
        self.assertIn("画面 1", out[0]["title"])
        with tempfile.TemporaryDirectory() as td:
            html = export_html([frame_file(td)],
                               [{"title": "저장", "detail": "클릭",
                                 "frame_index": 1}], lang="ko").decode()
            self.assertIn('<html lang="ko">', html)
            self.assertIn("단계 1: 저장", html)


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestBatch(unittest.TestCase):
    def test_collect_inputs(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / "sub").mkdir()
            for name in ("a.mp4", "b.mov", "note.txt"):
                (td / name).write_bytes(b"x")
            (td / "sub" / "c.mp4").write_bytes(b"x")
            self.assertEqual([p.name for p in collect_inputs([td])],
                             ["a.mp4", "b.mov"])
            self.assertEqual(
                len(collect_inputs([td], recursive=True)), 3)
            self.assertEqual(
                len(collect_inputs([td / "a.mp4", td / "a.mp4"])), 1)

    def test_batch_mock_with_failure_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            src = td / "in"
            src.mkdir()
            shutil.copy(DEMO, src / "one.mp4")
            shutil.copy(DEMO, src / "two.mp4")
            (src / "broken.mp4").write_bytes(b"not a video")
            videos = collect_inputs([src])
            summary = run_batch(
                videos, td / "out",
                lambda: MockVisionClient(lang="en"), jobs=2, lang="en")
            self.assertEqual(summary["succeeded"], 2)
            self.assertEqual(summary["failed"], 1)
            index = (td / "out" / "index.md").read_text(encoding="utf-8")
            self.assertIn("[one.mp4](one/sop.md)", index)
            self.assertIn("FAILED", index)
            saved = json.loads((td / "out" / "batch-summary.json")
                               .read_text(encoding="utf-8"))
            self.assertEqual(saved["total"], 3)

    def test_run_template_and_title(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "sop.md"
            result = run(DEMO, out, client=MockVisionClient(lang="ja"),
                         lang="ja", template="tutorial", title="手順書",
                         use_subtitles=False)
            md = out.read_text(encoding="utf-8")
            self.assertTrue(md.startswith("# 手順書"))
            self.assertIn("## 事前準備", md)
            self.assertGreater(len(result["steps"]), 0)


if __name__ == "__main__":
    unittest.main()
