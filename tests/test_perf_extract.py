"""Performance round: single-decode split extraction + dedup hashing.

The split graph must produce exactly what the two-pass path produced
(verified byte-for-byte on demo/hard/corpus when it landed); these
tests pin the observable contract: same kept frames with the split
path forced on, same kept frames when it is forced to fail and the
two-pass fallback runs, and dedup decisions unchanged by the
duplicate-byte hash cache / parallel hashing.
"""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

import rec2sop.frames as frames_mod
from rec2sop.frames import Frame, dedup, extract_frames

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo.mp4"


def _kept(frames):
    return [(round(f.timestamp, 3), f.source) for f in frames]


@unittest.skipUnless(shutil.which("ffmpeg") and DEMO.exists(),
                     "needs ffmpeg + demo recording")
class SplitExtractionTests(unittest.TestCase):
    def test_split_and_fallback_keep_identical_frames(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            split = extract_frames(DEMO, td / "split")
            with mock.patch.object(frames_mod, "_extract_split",
                                   return_value=None):
                fallback = extract_frames(DEMO, td / "fallback")
            self.assertTrue(split)
            self.assertEqual(_kept(split), _kept(fallback))
            self.assertEqual(
                [f.path.read_bytes() for f in split],
                [f.path.read_bytes() for f in fallback])

    def test_split_declines_multi_stream_and_corrupt(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / "s").mkdir()
            (td / "p").mkdir()
            bogus = td / "bogus.mp4"
            bogus.write_bytes(b"not a video" * 100)
            self.assertIsNone(frames_mod._extract_split(
                bogus, "null", "null", td / "s", td / "p"))
            with self.assertRaises(RuntimeError):
                extract_frames(bogus, td / "frames")


class DedupHashingTests(unittest.TestCase):
    def _image(self, path, shade, box=None):
        img = Image.new("RGB", (320, 240), (shade, shade, shade))
        if box:
            ImageDraw.Draw(img).rectangle(box, fill=(255, 255, 255))
        img.save(path, "JPEG", quality=90)
        return path

    def test_identical_bytes_hash_once(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            # dHash compares neighbour gradients, so flat shades hash
            # identically; use opposite gradients for a real change.
            a = self._image(td / "a.jpg", 40, box=(0, 0, 160, 240))
            b = self._image(td / "b.jpg", 40, box=(160, 0, 320, 240))
            shutil.copy(a, td / "a_copy.jpg")
            frames = [Frame(a, 0.0), Frame(td / "a_copy.jpg", 1.0),
                      Frame(b, 2.0)]
            calls = []
            real = frames_mod._hashes

            def counting(path):
                calls.append(path)
                return real(path)

            with mock.patch.object(frames_mod, "_hashes", counting):
                kept = dedup(frames)
            self.assertEqual(len(calls), 2)  # a_copy served from cache
            self.assertEqual([f.timestamp for f in kept], [0.0, 2.0])

    def test_parallel_hashing_preserves_decisions(self):
        # >8 unique frames exercises the ThreadPoolExecutor branch;
        # alternating screens must all survive sequential dedup.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            frames = []
            for i in range(16):
                p = self._image(td / f"f{i:02d}.jpg",
                                30 if i % 2 == 0 else 220,
                                box=(i * 10, 20, i * 10 + 60, 90))
                frames.append(Frame(p, float(i)))
            kept = dedup(frames)
            self.assertEqual([f.timestamp for f in kept],
                             [float(i) for i in range(16)])


if __name__ == "__main__":
    unittest.main()
