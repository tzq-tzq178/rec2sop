"""Subtitle / narration transcript fusion.

A narrated recording ("now click Save in the top right") carries intent
the pixels alone don't. When a transcript exists — a sidecar .srt/.vtt
next to the video, an explicit --subtitles file, or a subtitle stream
embedded in the container (mkv/mp4) — its cues are aligned to the
keyframe timeline and handed to the vision model alongside the frames.

No speech-to-text dependency: if the recording has audio but no
subtitles, run any Whisper tool first and pass the .srt it writes.
Extraction of embedded streams uses ffprobe/ffmpeg when present and
degrades to "no transcript" (never an error) when they are not.
"""
from __future__ import annotations
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

SUBTITLE_EXTS = (".srt", ".vtt")
_TAG_RE = re.compile(r"<[^>]+>")
_TIME_RE = re.compile(
    r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")


@dataclass
class Cue:
    start: float
    end: float
    text: str

    def as_dict(self) -> dict:
        return {"start": round(self.start, 2), "end": round(self.end, 2),
                "text": self.text}


def _parse_time(text: str) -> float | None:
    m = _TIME_RE.search(text.strip())
    if not m:
        return None
    h, mnt, sec, ms = m.groups()
    return (int(h or 0) * 3600 + int(mnt) * 60 + int(sec)
            + int(ms.ljust(3, "0")) / 1000)


def _clean(text: str) -> str:
    text = _TAG_RE.sub("", text)
    text = re.sub(r"\{\\[^}]*\}", "", text)  # ASS override tags in srt
    return re.sub(r"\s+", " ", text).strip()


def parse_subtitles(text: str) -> list[Cue]:
    """Parse SRT or WebVTT content (auto-detected by structure).

    Tolerates BOM, CRLF, cue numbers/identifiers, VTT NOTE/STYLE blocks
    and cue settings after the end time. Overlapping/duplicate cues are
    kept here; de-duplication happens at prompt formatting.
    """
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", text):
        lines = [ln for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        head = lines[0].strip().upper()
        if head.startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            # WEBVTT header may share the block with nothing else; a cue
            # never starts with these words.
            if "-->" not in block:
                continue
        timing = next((i for i, ln in enumerate(lines) if "-->" in ln), None)
        if timing is None:
            continue
        start_s, _, end_s = lines[timing].partition("-->")
        start, end = _parse_time(start_s), _parse_time(end_s)
        body = _clean(" ".join(lines[timing + 1:]))
        if start is None or end is None or not body:
            continue
        cues.append(Cue(start, max(end, start), body))
    return sorted(cues, key=lambda c: (c.start, c.end))


def find_sidecar(video: Path) -> Path | None:
    """recording.srt / recording.vtt / recording.zh.srt next to video."""
    for ext in SUBTITLE_EXTS:
        cand = video.with_suffix(ext)
        if cand.is_file():
            return cand
    # iterdir + prefix match: glob patterns break on stems with
    # [brackets] in the recording filename.
    try:
        siblings = sorted(video.parent.iterdir())
    except OSError:
        return None
    for cand in siblings:
        if cand.name.startswith(video.stem + ".") \
                and cand.suffix.lower() in SUBTITLE_EXTS \
                and cand.is_file():
            return cand
    return None


def extract_embedded(video: Path, work_dir: Path) -> Path | None:
    """First embedded subtitle stream -> work_dir/embedded.srt, or None."""
    if not (shutil.which("ffprobe") and shutil.which("ffmpeg")):
        return None
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "s",
             "-show_entries", "stream=index", "-of", "csv=p=0",
             str(video)], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if probe.returncode != 0 or not probe.stdout.strip():
        return None
    work_dir.mkdir(parents=True, exist_ok=True)
    out = work_dir / "embedded.srt"
    try:
        conv = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(video),
             "-map", "0:s:0", str(out)],
            capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if conv.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        return None
    return out


def load_transcript(video: Path, work_dir: Path,
                    explicit: Path | None = None,
                    use_embedded: bool = True,
                    ) -> tuple[list[Cue], str | None, list[str]]:
    """Return (cues, source_description, warnings).

    Priority: explicit file > sidecar > embedded stream. An explicit
    file that is missing/unparseable warns (the user asked for it);
    auto-discovery failing is silent.
    """
    warnings: list[str] = []
    source: Path | None = None
    desc: str | None = None
    if explicit is not None:
        if explicit.is_file():
            source, desc = explicit, f"file:{explicit.name}"
        else:
            warnings.append(f"--subtitles file not found: {explicit}; skipped")
    if source is None and explicit is None:
        sidecar = find_sidecar(video)
        if sidecar is not None:
            source, desc = sidecar, f"sidecar:{sidecar.name}"
        elif use_embedded:
            embedded = extract_embedded(video, work_dir)
            if embedded is not None:
                source, desc = embedded, "embedded subtitle stream"
    if source is None:
        return [], None, warnings
    try:
        if source.stat().st_size > 5 * 1024 * 1024:
            warnings.append(
                f"subtitles {source.name} too large (>5 MB); skipped")
            return [], None, warnings
        cues = parse_subtitles(source.read_text(encoding="utf-8",
                                                 errors="replace"))
    except OSError as e:
        warnings.append(f"could not read subtitles {source}: {e}; skipped")
        return [], None, warnings
    if not cues:
        warnings.append(f"no cues parsed from subtitles {source.name}; skipped")
        return [], None, warnings
    return cues, desc, warnings


def _fmt_ts(seconds: float) -> str:
    m, s = divmod(max(0, int(round(seconds))), 60)
    return f"{m:02d}:{s:02d}"


def format_for_prompt(cues: list[Cue], max_chars: int = 6000) -> str:
    """Timeline lines for the prompt, consecutive duplicates merged.

    Auto-captions repeat the same line across rolling cues; merging
    consecutive identical text (extending the end time) can halve the
    token cost. Over-long transcripts keep head+tail with an explicit
    omission note rather than silently truncating the ending steps.
    """
    merged: list[Cue] = []
    for cue in cues:
        if merged and merged[-1].text == cue.text:
            merged[-1] = Cue(merged[-1].start,
                             max(merged[-1].end, cue.end), cue.text)
        else:
            merged.append(Cue(cue.start, cue.end, cue.text))
    lines = [f"[{_fmt_ts(c.start)}-{_fmt_ts(c.end)}] {c.text}"
             for c in merged]
    text = "\n".join(lines)
    if len(text) <= max_chars:
        return text
    if len(lines) == 1:
        # One giant cue: keep its head+tail instead of omitting all.
        keep = max(0, max_chars - 40)
        return (lines[0][:keep * 2 // 3]
                + " [... subtitle truncated ...] "
                + lines[0][-(keep // 3):] if keep >= 3 else
                "[... subtitle omitted ...]")
    head_budget = max_chars * 2 // 3
    head, used = [], 0
    for ln in lines:
        if used + len(ln) + 1 > head_budget:
            break
        head.append(ln)
        used += len(ln) + 1
    tail, used = [], 0
    for ln in reversed(lines[len(head):]):
        if used + len(ln) + 1 > max_chars - head_budget - 60:
            break
        tail.append(ln)
        used += len(ln) + 1
    omitted = len(lines) - len(head) - len(tail)
    return "\n".join(head + [f"[... {omitted} subtitle lines omitted ...]"]
                     + list(reversed(tail)))


def transcript_markdown(cues: list[Cue]) -> str:
    """Plain timeline for template $transcript / appendix use."""
    return "\n".join(f"- [{_fmt_ts(c.start)}] {c.text}" for c in cues)
