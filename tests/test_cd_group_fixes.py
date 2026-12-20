"""C/D group fixes: black-video gate, sampling cap, human errors."""
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rec2sop.__main__ import main
from rec2sop.frames import _sampling_plan, extract_frames, probe_duration

DEMO = Path(__file__).resolve().parent.parent / "examples" / "demo.mp4"


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args],
                   check=True, capture_output=True, timeout=120)


class CdGroupTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        for p in self.tmp.rglob("*"):
            if p.is_dir():
                os.chmod(p, 0o755)
        self._tmp.cleanup()

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = main([str(a) for a in argv])
        return code, out.getvalue(), err.getvalue()

    def make_video(self, name="v.mp4", source="testsrc=s=640x480:d=3:r=10"):
        p = self.tmp / name
        ffmpeg("-f", "lavfi", "-i", source, "-c:v", "libx264",
               "-pix_fmt", "yuv420p", str(p))
        return p

    # 1) pure black intercepted before any model call
    def test_black_video_rejected(self):
        black = self.make_video("black.mp4", "color=c=black:s=640x480:d=3:r=10")
        with self.assertRaises(RuntimeError) as cm:
            extract_frames(black, self.tmp / "frames")
        self.assertRegex(str(cm.exception), "black|blank|纯黑|无画面")
        code, _out, err = self.run_main(
            [black, "--mock", "-o", self.tmp / "out-black"])
        self.assertEqual(code, 1)
        self.assertRegex(err, "black|blank|纯黑|无画面")
        self.assertFalse((self.tmp / "out-black").exists())

    def test_dark_but_visible_video_not_rejected(self):
        # dark UI (gray 40) must not trip the black gate
        dark = self.make_video("dark.mp4", "color=c=0x282828:s=640x480:d=2:r=10")
        frames = extract_frames(dark, self.tmp / "frames-dark")
        self.assertTrue(frames)

    # 2) sampling capped at extraction time for long videos
    def test_sampling_plan_caps_long_video(self):
        interval, gate = _sampling_plan(3600.0, 24, None)
        self.assertLessEqual(3600.0 / interval, 24 * 1.5 + 1)
        self.assertLessEqual(3600.0 / gate, 24 * 4 + 1)
        # short videos keep the old behaviour
        interval, gate = _sampling_plan(30.0, 24, None)
        self.assertEqual(interval, 1.0)
        self.assertEqual(gate, 0.5)

    # 3) pure audio: human error naming the real problem
    def test_pure_audio_human_error(self):
        audio = self.tmp / "audio.mp4"
        ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:d=2",
               "-c:a", "aac", str(audio))
        with self.assertRaises(RuntimeError) as cm:
            probe_duration(audio)
        self.assertRegex(str(cm.exception), "no video stream|无视频流|纯音频")

    # 4) failed run leaves no newly-created output dir
    def test_failed_run_cleans_new_output_dir(self):
        bad = self.tmp / "bad.mp4"
        bad.write_bytes(b"not a video")
        out = self.tmp / "out-fail"
        code, _o, _e = self.run_main([bad, "--mock", "-o", out])
        self.assertEqual(code, 1)
        self.assertFalse(out.exists())

    def test_failed_run_keeps_preexisting_dir(self):
        bad = self.tmp / "bad2.mp4"
        bad.write_bytes(b"not a video")
        out = self.tmp / "out-keep"
        out.mkdir()
        (out / "keep.txt").write_text("mine", encoding="utf-8")
        code, _o, _e = self.run_main([bad, "--mock", "-o", out])
        self.assertEqual(code, 1)
        self.assertEqual((out / "keep.txt").read_text(), "mine")

    # 5) unknown subcommand
    def test_unknown_subcommand_hint(self):
        code, _o, err = self.run_main(["frobnicate"])
        self.assertEqual(code, 2)
        self.assertRegex(err, "unknown command|未知命令")
        self.assertIn("serve", err)
        self.assertNotIn("路径不存在", err)

    # 6) read-only output dir: human error, no raw errno
    def test_readonly_output_human_error(self):
        video = self.make_video()
        ro = self.tmp / "ro"
        ro.mkdir()
        os.chmod(ro, stat.S_IRUSR | stat.S_IXUSR)
        try:
            code, _o, err = self.run_main(
                [video, "--mock", "-o", ro / "out"])
        finally:
            os.chmod(ro, 0o755)
        self.assertEqual(code, 2)
        self.assertRegex(err, "只读|不可写|not writable|read-only")
        self.assertNotIn("WinError", err)
        self.assertNotIn("[Errno", err)

    # 7) embedded subtitles: no "no audio" warning
    def test_embedded_subtitles_no_audio_warning(self):
        video = self.make_video("plain.mp4")
        srt = self.tmp / "subs.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nhello step\n",
                       encoding="utf-8")
        mkv = self.tmp / "withsubs.mkv"
        ffmpeg("-i", str(video), "-i", str(srt), "-map", "0:v",
               "-map", "1:s", "-c:v", "copy", "-c:s", "srt", str(mkv))
        code, out, err = self.run_main(
            [mkv, "--mock", "-o", self.tmp / "out-subs"])
        self.assertEqual(code, 0, err)
        self.assertNotIn("无音轨", err + out)
        self.assertNotIn("no audio", err + out)

    # 8) export -o without extension follows --format
    def test_export_out_without_extension(self):
        code, _o, err = self.run_main(
            [DEMO, "--mock", "-o", self.tmp / "sopdir"])
        self.assertEqual(code, 0, err)
        target = self.tmp / "exported"
        code, out, err = self.run_main(
            ["export", self.tmp / "sopdir", "--format", "html",
             "-o", target])
        self.assertEqual(code, 0, err)
        self.assertTrue((self.tmp / "exported.html").is_file())
        self.assertEqual(json.loads(out)["path"],
                         str(self.tmp / "exported.html"))

    # 9) same video twice: deduped with a warning, single run
    def test_duplicate_video_deduped(self):
        code, out, err = self.run_main(
            [DEMO, DEMO, "--mock", "-o", self.tmp / "out-dup"])
        self.assertEqual(code, 0, err)
        self.assertRegex(err, "duplicate|重复")
        self.assertTrue((self.tmp / "out-dup" / "sop.md").is_file())

    # 10) overwriting an existing SOP prints a warning
    def test_overwrite_existing_sop_warns(self):
        out_dir = self.tmp / "out-ow"
        code, _o, _e = self.run_main([DEMO, "--mock", "-o", out_dir])
        self.assertEqual(code, 0)
        code, _o, err = self.run_main([DEMO, "--mock", "-o", out_dir])
        self.assertEqual(code, 0)
        self.assertRegex(err, "overwrit|覆盖")

    # 11) bad directory: one-line error, no usage dump
    def test_bad_directory_no_usage_dump(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        code, _o, err = self.run_main([empty, "--mock",
                                       "-o", self.tmp / "out-bad"])
        self.assertEqual(code, 2)
        self.assertNotIn("usage:", err)
        self.assertIn("没有支持的录屏", err)


if __name__ == "__main__":
    unittest.main()
