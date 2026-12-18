"""`rec2sop export`: offline re-export of an existing SOP.

Gap (user simulation): CLI generation writes Markdown only; HTML/PDF/
zip required the web UI and a fresh model run, so wanting a PDF to
send the team -- or fixing wording in steps.json -- meant paying for
another generation. Export renders from steps.json + frames/ directly.
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image

from rec2sop.__main__ import main


def make_sop(root: Path, *, lang="en", title="Stored Title") -> Path:
    frames = root / "frames"
    frames.mkdir(parents=True)
    for i, color in enumerate([(200, 30, 30), (30, 30, 200)], 1):
        Image.new("RGB", (320, 200), color).save(
            frames / f"frame_{i:04d}.jpg")
    data = {
        "steps": [
            {"title": "Edited step one", "detail": "Do the thing",
             "frame_index": 1, "click": {"x": 0.5, "y": 0.5},
             "timestamp": 1.0,
             "redactions": [{"x": 0.0, "y": 0.0, "w": 0.4, "h": 0.4}]},
            {"title": "Step two", "detail": "Finish",
             "frame_index": 2, "click": None, "timestamp": 4.0},
        ],
        "frames": 2, "frame_timestamps": [1.0, 4.0],
        "lang": lang, "title": title, "source": "demo.mp4",
        "transcript": [{"start": 0.5, "end": 2.0,
                        "text": "first click here"}],
    }
    (root / "steps.json").write_text(json.dumps(data), encoding="utf-8")
    return root



class ExportCliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_export_html_default_uses_stored_lang_title_transcript(self):
        sop = make_sop(self.tmp_path / "out")
        code, stdout, _ = self.run_main(["export", str(sop)])
        assert code == 0
        out = json.loads(stdout)
        assert out["format"] == "html" and out["steps"] == 2
        html = (sop / "sop.html").read_text(encoding="utf-8")
        assert '<html lang="en">' in html
        assert "Stored Title" in html and "Edited step one" in html
        assert "first click here" in html  # transcript appendix
        assert "data:image/jpeg;base64," in html

    def test_export_pdf_and_zip(self):
        sop = make_sop(self.tmp_path / "out")
        assert self.run_main(["export", str(sop), "-o", str(self.tmp_path / "a.pdf")])[0] == 0
        assert (self.tmp_path / "a.pdf").read_bytes()[:4] == b"%PDF"
        tpl = self.tmp_path / "tpl.md"
        tpl.write_text("# $title\n\n$steps\n\n$transcript\n",
                       encoding="utf-8")
        assert self.run_main(["export", str(sop / "steps.json"),
                     "-o", str(self.tmp_path / "a.zip"),
                     "--template", str(tpl)])[0] == 0
        with zipfile.ZipFile(self.tmp_path / "a.zip") as zf:
            names = zf.namelist()
            md = zf.read("sop.md").decode("utf-8")
        assert "screenshots/step-01.jpg" in names
        assert "Edited step one" in md and "first click here" in md

    def test_export_md_rerender_with_new_template_and_title(self):
        sop = make_sop(self.tmp_path / "out")
        assert self.run_main(["export", str(sop), "--format", "md",
                     "--template", "minimal", "--title", "New Title"])[0] == 0
        md = (sop / "sop.md").read_text(encoding="utf-8")
        assert "New Title" in md and "Edited step one" in md
        assert (sop / "screenshots" / "step-01.jpg").is_file()

    def test_export_file_mode_md_input(self):
        base = make_sop(self.tmp_path / ".guide.rec2sop")
        md = self.tmp_path / "guide.md"
        md.write_text("# old\n", encoding="utf-8")
        assert self.run_main(["export", str(md)])[0] == 0
        html = (self.tmp_path / "guide.html").read_text(encoding="utf-8")
        assert "Edited step one" in html
        assert base.is_dir()

    def test_export_old_steps_json_without_lang_title(self):
        sop = make_sop(self.tmp_path / "out")
        data = json.loads((sop / "steps.json").read_text(encoding="utf-8"))
        for k in ("lang", "title", "source"):
            data.pop(k)
        (sop / "steps.json").write_text(json.dumps(data), encoding="utf-8")
        assert self.run_main(["export", str(sop), "--lang", "zh"])[0] == 0
        assert '<html lang="zh-CN">' in (sop / "sop.html").read_text(
            encoding="utf-8")

    def test_export_errors_are_clean_exit_2(self):
        assert self.run_main(["export", str(self.tmp_path / "nope")])[0] == 2
        empty = self.tmp_path / "empty"
        empty.mkdir()
        assert self.run_main(["export", str(empty)])[0] == 2  # batch dir / no steps
        sop = make_sop(self.tmp_path / "out")
        for f in (sop / "frames").glob("*.jpg"):
            f.unlink()
        code, _, err = self.run_main(["export", str(sop)])
        assert code == 2  # frames deleted
        assert "re-run" in err
        bad = self.tmp_path / "bad"
        bad.mkdir()
        (bad / "steps.json").write_text("{not json", encoding="utf-8")
        assert self.run_main(["export", str(bad)])[0] == 2
        with self.assertRaises(SystemExit):  # format/suffix conflict
            with contextlib.redirect_stderr(io.StringIO()):
                main(["export", str(sop), "--format", "pdf",
                      "-o", str(self.tmp_path / "x.html")])
        with self.assertRaises(SystemExit):  # template is md/zip only
            with contextlib.redirect_stderr(io.StringIO()):
                main(["export", str(sop), "--format", "html",
                      "--template", "minimal"])

    def test_export_redaction_and_marker_applied(self):
        sop = make_sop(self.tmp_path / "out")
        assert self.run_main(["export", str(sop), "--format", "md"])[0] == 0
        shot = Image.open(sop / "screenshots" / "step-01.jpg").convert("RGB")
        # redacted corner no longer solid original red; marker ring drawn
        assert shot.getpixel((10, 10)) != (200, 30, 30)
        center = [shot.getpixel((160 + dx, 100)) for dx in range(-40, 41, 4)]
        assert any(r > 150 and g < 90 and b < 90 for r, g, b in center)

    def test_pipeline_records_lang_title_source(self):
        from rec2sop.pipeline import run
        from rec2sop.vision import MockVisionClient
        demo = Path(__file__).parent.parent / "examples" / "demo.mp4"
        if not demo.is_file():
            self.skipTest("demo recording absent")
        run(demo, self.tmp_path / "out", client=MockVisionClient(lang="en"),
            lang="en", title="T")
        data = json.loads((self.tmp_path / "out" / "steps.json").read_text(
            encoding="utf-8"))
        assert data["lang"] == "en" and data["title"] == "T"
        assert data["source"] == "demo.mp4"
        # and the generated SOP re-exports without a model
        assert self.run_main(["export", str(self.tmp_path / "out")])[0] == 0
        assert (self.tmp_path / "out" / "sop.html").is_file()


if __name__ == "__main__":
    unittest.main()
