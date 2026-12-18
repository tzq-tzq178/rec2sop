"""User-simulation findings: CLI JSON completeness + --quiet contract.

Found by exercising every feature as a first-time user (doctor,
mock langs/templates, chunk, pre-redact, batch, check/eval, plugin,
serve upload/edit/export, invalid-input battery): warnings were
stderr-only (lost under --quiet, invisible to JSON consumers) and
model_calls / pre_redaction never reached stdout JSON.
"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from rec2sop.__main__ import main

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "examples" / "demo.mp4"


@unittest.skipUnless(DEMO.is_file(), "demo required")
class TestCliJsonContract(unittest.TestCase):
    def _run(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_quiet_silences_stderr_warnings_in_json(self):
        with tempfile.TemporaryDirectory() as d:
            code, stdout, stderr = self._run(
                [DEMO, "--mock", "--quiet", "--chunk-frames", "3",
                 "--pre-redact-top", "0.08", "-o", Path(d) / "out"])
            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            data = json.loads(stdout)
            self.assertEqual(data["model_calls"], 0)  # mock
            self.assertGreaterEqual(data["mock_calls"], 2)
            self.assertTrue(data["warnings"])  # demo has no audio
            self.assertEqual(
                data["pre_redaction"]["boxes"],
                [{"x": 0.0, "y": 0.0, "w": 1.0, "h": 0.08}])
            self.assertGreater(data["pre_redaction"]["frames_masked"], 0)

    def test_batch_json_carries_warnings(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "in"
            src.mkdir()
            (src / "a.mp4").write_bytes(DEMO.read_bytes())
            (src / "b.mp4").write_bytes(DEMO.read_bytes())
            code, stdout, stderr = self._run(
                [src, "--mock", "--quiet", "-o", Path(d) / "out"])
            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            data = json.loads(stdout)
            self.assertEqual(data["succeeded"], 2)
            self.assertTrue(any(w.startswith("a.mp4:")
                                for w in data["warnings"]))


if __name__ == "__main__":
    unittest.main()
