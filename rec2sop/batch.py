"""Batch mode: many recordings -> one SOP each + an index.

    rec2sop recordings/ -o sop-library/ --jobs 3
    rec2sop a.mp4 b.mp4 c.mov -o sop-library/

Each video gets its own subdirectory (stem name, de-duplicated), a
failure in one video never sinks the rest, and the output root gets
index.md (human) + batch-summary.json (machine). Parallelism is capped
by --jobs: every job runs ffmpeg + one vision call, so 2-4 is sane.
"""
from __future__ import annotations
import json
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}


def collect_inputs(paths: list[Path], recursive: bool = False) -> list[Path]:
    """Expand files/directories to a sorted, de-duplicated video list."""
    found: list[Path] = []
    seen: set[Path] = set()
    for path in paths:
        if path.is_dir():
            glob = path.rglob("*") if recursive else path.glob("*")
            candidates = sorted(p for p in glob
                                if p.is_file()
                                and p.suffix.lower() in VIDEO_EXTS)
        elif path.is_file():
            candidates = [path]
        else:
            candidates = []
        for cand in candidates:
            key = cand.resolve()
            if key not in seen:
                seen.add(key)
                found.append(cand)
    return found


def display_labels(videos: list[Path]) -> list[str]:
    """Human labels for a batch: bare filename when unique, otherwise
    just enough parent directories to tell same-named recordings
    apart (a/demo.mp4 vs b/demo.mp4) -- never the full path, so
    index.md/warnings stay shareable. Case-insensitive: Demo.mp4
    and demo.mp4 read as the same name to a human."""
    labels: list[str] = []
    for video in videos:
        depth = 1  # parts shown: filename only
        while True:
            parts = video.parts[-depth:] if depth <= len(video.parts) \
                else video.parts
            label = "/".join(parts)
            rivals = [v for v in videos if v is not video
                      and "/".join(v.parts[-depth:]
                                   if depth <= len(v.parts)
                                   else v.parts).lower() == label.lower()]
            if not rivals or depth >= len(video.parts):
                break
            depth += 1
        labels.append(label)
    return labels


def _unique_dir(root: Path, stem: str, taken: set[str]) -> Path:
    # Case-insensitive + Windows-hostile names: Demo.mp4/demo.mp4
    # collide on macOS/Windows filesystems; trailing dots/spaces
    # and reserved device names break there too.
    base = (stem or "recording").strip().rstrip(". ") or "recording"
    if base.upper() in {"CON", "PRN", "AUX", "NUL"} or \
            (len(base) == 4 and base[:3].upper() in ("COM", "LPT")
             and base[3].isdigit()):
        base += "-recording"
    name, n = base, 2
    # A pre-existing symlink (or plain file) at root/<stem> must not
    # redirect this video's SOP -- and its stale-screenshot cleanup
    # -- outside the output root; take the next free name instead.
    # A pre-existing real directory is a rerun and is reused.
    while name.lower() in taken or (root / name).is_symlink() or \
            ((root / name).exists() and not (root / name).is_dir()):
        name = f"{base}-{n}"
        n += 1
    taken.add(name.lower())
    return root / name


def run_batch(videos: list[Path], out_root: Path, client_factory,
              jobs: int = 2, **run_kwargs) -> dict:
    """Run pipeline.run per video; client_factory() per job (usage and
    retry state must not be shared across threads)."""
    from .pipeline import run  # late import: pipeline imports vision only

    out_root.mkdir(parents=True, exist_ok=True)
    taken: set[str] = set()
    assignments = [(v, _unique_dir(out_root, v.stem, taken)) for v in videos]
    labels = display_labels(videos)

    def one(video: Path, out_dir: Path, label: str) -> dict:
        kwargs = dict(run_kwargs)
        progress = kwargs.pop("progress", None)
        if progress:
            kwargs["progress"] = (
                lambda msg, label=label: progress(f"{label}: {msg}"))
        try:
            result = run(video, out_dir, client=client_factory(),
                         **kwargs)
            return {"video": str(video), "ok": True,
                    "sop": result["sop_path"], "steps": len(result["steps"]),
                    "frames": result["frames"], "usage": result["usage"],
                    "warnings": result["warnings"],
                    "quality": result.get("quality"),
                    "text_redaction": result.get("text_redaction", {}),
                    "transcript_source": result.get("transcript_source")}
        except Exception as e:  # one bad recording must not sink the batch
            return {"video": str(video), "ok": False,
                    "error": f"{type(e).__name__}: {e}"}

    results: dict[int, dict] = {}
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futures = {pool.submit(one, v, d, labels[i]): i
                   for i, (v, d) in enumerate(assignments)}
        for fut in as_completed(futures):
            results[futures[fut]] = fut.result()
    ordered = [results[i] for i in range(len(assignments))]

    summary = {"total": len(ordered),
               "succeeded": sum(1 for r in ordered if r["ok"]),
               "failed": sum(1 for r in ordered if not r["ok"]),
               "results": ordered}
    (out_root / "batch-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# SOP index", ""]
    for (video, out_dir), r, raw_label in zip(assignments, ordered,
                                              labels):
        if r["ok"]:
            q = r.get("quality") or {}
            label = " ".join(raw_label.split()).replace(
                "[", "\\[").replace("]", "\\]")
            lines.append(f"- [{label}]({quote(out_dir.name)}/sop.md) "
                         f"— {r['steps']} steps"
                         + (f", quality {q['score']}/100 ({q['grade']})"
                            if q else ""))
        else:
            lines.append(
                f"- {' '.join(raw_label.split())} — FAILED: "
                f"{' '.join(str(r['error']).split())}")
    (out_root / "index.md").write_text("\n".join(lines) + "\n",
                                       encoding="utf-8")
    summary["index"] = str(out_root / "index.md")
    return summary
