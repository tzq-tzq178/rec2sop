#!/usr/bin/env python3
"""Local performance benchmark (mock mode: no model call, no key).

Measures the parts rec2sop controls — keyframe extraction, dedup,
rendering, exports, quality scoring. A real run adds one vision-model
call (seconds to tens of seconds, provider-dependent) on top.

    python3 tools/benchmark.py            # markdown table to stdout
    python3 tools/benchmark.py --json     # machine-readable

Numbers are machine-dependent; docs/BENCHMARKS.md records the machine
they were taken on. Re-run before quoting them elsewhere.
"""
from __future__ import annotations
import argparse
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _time(fn, repeats: int = 3) -> float:
    samples = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - t0)
    return statistics.median(samples)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--repeats", type=int, default=3)
    args = ap.parse_args()

    from rec2sop.export import EXPORTERS
    from rec2sop.pipeline import run
    from rec2sop.quality import evaluate_quality
    from rec2sop.vision import MockVisionClient

    results: dict[str, dict] = {}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for name in ("demo", "hard"):
            video = ROOT / "examples" / f"{name}.mp4"
            if not video.is_file():
                continue
            holder: dict = {}

            def one(video=video, name=name, holder=holder):
                holder["r"] = run(video, td / name,
                                  client=MockVisionClient())
            secs = _time(one, args.repeats)
            r = holder["r"]
            results[f"pipeline_mock_{name}"] = {
                "seconds_median": round(secs, 3),
                "frames": r["frames"], "steps": len(r["steps"])}

        # Exports from the demo run's real frames/steps.
        sop_out = ROOT / "examples" / "sop-out"
        steps_file = sop_out / "steps.json"
        frames = sorted((sop_out / "frames").glob("*.jpg"))
        if steps_file.is_file() and frames:
            steps = json.loads(steps_file.read_text())["steps"]
            for fmt, (exporter, _ctype, _fname) in EXPORTERS.items():
                holder = {}
                secs = _time(lambda e=exporter, h=holder:
                             h.update(data=e(frames, steps)),
                             args.repeats)
                results[f"export_{fmt}"] = {
                    "seconds_median": round(secs, 3),
                    "bytes": len(holder["data"]), "steps": len(steps)}

        many = [{"title": f"步骤 {i}", "detail": "点击按钮确认操作完成",
                 "frame_index": i % 24 + 1, "timestamp": i * 2.0,
                 "click": {"x": 0.5, "y": 0.5}} for i in range(100)]
        secs = _time(lambda: evaluate_quality(many, frame_count=24), 5)
        results["quality_100_steps"] = {"seconds_median": round(secs, 4)}

    try:
        ffmpeg = subprocess.run(["ffmpeg", "-version"], capture_output=True,
                                text=True, timeout=10).stdout.splitlines()[0]
    except (OSError, subprocess.TimeoutExpired, IndexError):
        ffmpeg = "ffmpeg not found"
    env = {"python": platform.python_version(),
           "platform": platform.platform(),
           "cpu_count": __import__("os").cpu_count(),
           "ffmpeg": ffmpeg}
    if args.json:
        print(json.dumps({"env": env, "results": results}, indent=2))
        return 0
    print(f"Environment: Python {env['python']}, {env['platform']}, "
          f"{env['cpu_count']} CPUs\n{ffmpeg}\n")
    print("| Benchmark | Median | Detail |")
    print("|---|---|---|")
    for key, r in results.items():
        detail = ", ".join(f"{k}={v}" for k, v in r.items()
                           if k != "seconds_median")
        print(f"| {key} | {r['seconds_median']}s | {detail} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
