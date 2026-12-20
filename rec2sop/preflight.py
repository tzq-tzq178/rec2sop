"""Recording preflight + sensitive-text scan (local, deterministic).

Consensus from external reviews: quality is capped by input, and
redaction at export time does not undo a frame already sent to a
model. So before/around generation we (a) warn about recordings
that will produce poor SOPs and (b) scan generated text for
sensitive-looking strings, reporting only kind + masked sample --
never the full value, never blocking the run.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

# ---------------------------------------------------------------- probe

def probe_video(video: Path) -> dict:
    """ffprobe metadata; {} when unavailable (preflight is advisory)."""
    if shutil.which("ffprobe") is None:
        return {}
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format",
             "-of", "json", str(video)],
            capture_output=True, text=True, timeout=60)
        data = json.loads(out.stdout or "{}")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}
    meta: dict = {"has_audio": False}
    for s in data.get("streams", []):
        if s.get("codec_type") == "audio":
            meta["has_audio"] = True
        elif s.get("codec_type") == "video" and "width" not in meta:
            meta["width"] = s.get("width")
            meta["height"] = s.get("height")
            rate = str(s.get("avg_frame_rate") or "0/1")
            try:
                num, den = rate.split("/")
                meta["fps"] = round(float(num) / float(den), 2) if float(den) else None
            except (ValueError, ZeroDivisionError):
                meta["fps"] = None
    try:
        meta["duration_s"] = round(float(data["format"]["duration"]), 2)
    except (KeyError, TypeError, ValueError):
        pass
    return meta


def assess_recording(meta: dict, lang: str = "en") -> list[str]:
    """Human warnings for recordings likely to yield a poor SOP.

    ``lang="zh"`` localizes the warnings (the CLI/Web default SOP
    language); anything else keeps the original English wording.
    """
    zh = str(lang or "").lower().startswith("zh")
    w: list[str] = []
    width, height = meta.get("width"), meta.get("height")
    if width and height:
        if width < 854 or height < 480:
            w.append(f"分辨率偏低 {width}x{height}：界面小字可能看不清，"
                     "条件允许请以 1280x720 或更高分辨率重录" if zh else
                     f"low resolution {width}x{height}: small UI text "
                     "may be unreadable; re-record at >=1280x720 if possible")
        if height > width:
            w.append("竖屏录制：手机流程没问题，但桌面 SOP 截图会偏窄"
                     if zh else
                     "portrait recording: fine for phone flows, but "
                     "desktop SOP screenshots will be narrow")
    dur = meta.get("duration_s")
    if dur is not None:
        if dur < 5:
            w.append(f"录制太短（{dur:.0f} 秒）：步骤可能太少，"
                     "请录完整流程，从开始到结果" if zh else
                     f"very short recording ({dur:.0f}s): likely too few "
                     "steps; include the full flow from start to result")
        elif dur > 600:
            w.append(f"录制较长（{dur / 60:.0f} 分钟）：关键帧上限会稀释"
                     "步骤；请按任务拆分，或调高 --max-frames" if zh else
                     f"long recording ({dur / 60:.0f} min): keyframe cap "
                     "will thin steps; split per task or raise --max-frames")
    fps = meta.get("fps")
    if fps is not None and 0 < fps < 10:
        w.append(f"帧率偏低（{fps:g} fps）：短暂出现的弹窗/菜单"
                 "可能落在两帧之间被漏掉" if zh else
                 f"low frame rate ({fps:g} fps): short-lived popups/menus "
                 "may fall between frames")
    if meta and not meta.get("has_audio"):
        w.append("无音轨：旁白/字幕能让步骤措辞更准，"
                 "但无声录屏也能正常生成" if zh else
                 "no audio track: narration/subtitles improve step "
                 "wording, but silent recordings still work")
    return w

# ---------------------------------------------------------- sensitive scan

_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("api_key", re.compile(r"\b(?:sk|rk|pk)-[A-Za-z0-9_-]{16,}\b")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._-]{16,}")),
    ("jwt", re.compile(
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
        r"\.[A-Za-z0-9_-]{8,}\b")),
    ("password_assignment",
     re.compile(r"(?i)\b(?:password|passwd|pwd|密码)\s*[:=：]\s*"
                r"(?!\[redacted\])\S+")),
    ("credential_assignment", re.compile(
        r"(?i)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|"
        r"secret|token|密钥|令牌)\s*[:=：]\s*"
        r"(?!\[redacted\])\S{8,}")),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("cn_mobile", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("cn_id_card", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("url_credentials", re.compile(r"://[^\s/:@]+:[^\s/@]+@")),
    ("private_ip", re.compile(
        r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))"
        r"(?:\.\d{1,3}){2}\b")),
]


def _mask(value: str) -> str:
    value = value.strip()
    if len(value) <= 4:
        return "****"
    return value[:2] + "****" + value[-2:]


def scan_sensitive_text(texts) -> list[dict]:
    """Findings as {kind, count, sample(masked)}; values never echoed."""
    findings: dict[str, dict] = {}
    for text in texts:
        if not text:
            continue
        for kind, pat in _PATTERNS:
            for m in pat.finditer(str(text)):
                f = findings.setdefault(
                    kind, {"kind": kind, "count": 0,
                           "sample": _mask(m.group(0))})
                f["count"] += 1
    return [findings[k] for k in sorted(findings)]


def sensitive_warnings(findings: list[dict]) -> list[str]:
    return [
        f"sensitive-looking text in generated SOP/transcript: "
        f"{f['kind']} x{f['count']} (e.g. {f['sample']}) — review and "
        "redact before sharing; export-time redaction does not undo "
        "frames already sent to the model"
        for f in findings]


# Pre-send text redaction: subtitle/OCR text reaches the model
# verbatim, so masking only the frames (pre-redact regions) still
# leaks a narrated password or an OCR'd email. Mask the same
# sensitive-looking shapes BEFORE the prompt is built, with
# placeholders that keep the step semantics ("enter [email]").
# Deterministic regexes only — a value shaped differently still
# goes through, and text visible in the frames themselves is
# untouched; the docs say both.
_REDACTORS: list[tuple[str, re.Pattern, str]] = [
    ("url_credentials",
     re.compile(r"(://)[^\s/:@]+:[^\s/@]+@"), r"\1[redacted]@"),
    ("bearer_token",
     re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._-]{16,}"),
     r"\1 [redacted]"),
    ("jwt", _PATTERNS[2][1], "[token]"),
    ("api_key", _PATTERNS[0][1], "[api-key]"),
    ("password_assignment", re.compile(
        r"(?i)\b(password|passwd|pwd|密码)(\s*[:=：]\s*)"
        r"(?!\[redacted\])\S+"),
     r"\1\2[redacted]"),
    # Narration shape: "密码是 hunter2secret" / "password is X" —
    # no '=' for the assignment pattern above to catch.
    ("password_assignment", re.compile(
        r"(?i)(密码)(\s*是\s*)(?!\[redacted\])\S{4,}"),
     r"\1\2[redacted]"),
    ("password_assignment", re.compile(
        r"(?i)\b(password|passwd|pwd)(\s+is\s+)"
        r"(?!\[redacted\])\S{4,}"),
     r"\1\2[redacted]"),
    ("credential_assignment", re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|"
        r"secret|token|密钥|令牌)(\s*[:=：]\s*)"
        r"(?!\[redacted\])\S{8,}"),
     r"\1\2[redacted]"),
    ("email", _PATTERNS[5][1], "[email]"),
    ("cn_id_card", _PATTERNS[7][1], "[id-card]"),
    ("cn_mobile", _PATTERNS[6][1], "[mobile]"),
    ("private_ip", _PATTERNS[9][1], "[private-ip]"),
]


def redact_sensitive_text(text: str) -> tuple[str, list[dict]]:
    """Mask sensitive-looking values; findings are {kind, count}.

    Values are never returned or logged. Idempotent: placeholders
    do not re-match, so re-running reports no findings.
    """
    counts: dict[str, int] = {}
    out = str(text or "")
    for kind, pat, repl in _REDACTORS:
        out, n = pat.subn(repl, out)
        if n:
            counts[kind] = counts.get(kind, 0) + n
    return out, [{"kind": k, "count": counts[k]} for k in sorted(counts)]


def redact_sensitive_texts(texts) -> tuple[list[str], list[dict]]:
    """redact_sensitive_text over a list, findings merged."""
    merged: dict[str, int] = {}
    out = []
    for text in texts:
        masked, findings = redact_sensitive_text(text)
        out.append(masked)
        for f in findings:
            merged[f["kind"]] = merged.get(f["kind"], 0) + f["count"]
    return out, [{"kind": k, "count": merged[k]} for k in sorted(merged)]

# ------------------------------------------------------- pre-send redaction

MAX_PRE_REDACT_BOXES = 20


def parse_pre_redact_boxes(specs, label: str = "--pre-redact") -> list[dict]:
    """Parse ``x,y,w,h`` normalized box specs; ValueError on bad input.

    Pre-send redaction masks fixed screen regions (browser chrome,
    account name corner, notification area) on every keyframe BEFORE
    OCR and before the model call — unlike export-time redaction,
    which cannot un-send a frame. Regions are user-specified: there
    is no automatic sensitive-region detection, and the docs say so.
    """
    boxes: list[dict] = []
    for spec in specs or []:
        parts = str(spec).split(",")
        if len(parts) != 4:
            raise ValueError(
                f"{label} expects x,y,w,h (normalized 0..1)")
        try:
            x, y, w, h = (float(p) for p in parts)
        except ValueError:
            raise ValueError(
                f"{label} values must be numbers") from None
        import math
        if not all(math.isfinite(v) for v in (x, y, w, h)):
            raise ValueError(f"{label} values must be finite")
        if not (0.0 <= x < 1.0 and 0.0 <= y < 1.0
                and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
            raise ValueError(
                f"{label} x,y must be in [0,1) and w,h in (0,1]")
        # Clamp overflow past the right/bottom edge instead of
        # rejecting: 0.9,0,0.2,0.1 plainly means "to the edge".
        w = min(w, 1.0 - x)
        h = min(h, 1.0 - y)
        boxes.append({"x": x, "y": y, "w": w, "h": h})
    if len(boxes) > MAX_PRE_REDACT_BOXES:
        raise ValueError(
            f"at most {MAX_PRE_REDACT_BOXES} {label} boxes")
    return boxes


def apply_pre_redaction(frame_paths, boxes: list[dict]) -> int:
    """Solid-fill ``boxes`` on each frame file, in place.

    Solid black, not pixelate/blur: pre-send masking must leave
    nothing recoverable for the model (or OCR) to read. The masked
    frames are also what screenshots render from, so exports inherit
    the masking. Returns the number of frames masked.
    """
    if not boxes:
        return 0
    from PIL import Image, ImageDraw
    from .export import _clamp_box
    masked = 0
    for path in frame_paths:
        path = Path(path)
        with Image.open(path) as img:
            out = img.convert("RGB")
        draw = ImageDraw.Draw(out)
        for box in boxes:
            rect = _clamp_box(box, out.width, out.height)
            if rect is not None:
                draw.rectangle(
                    [rect[0], rect[1], rect[2] - 1, rect[3] - 1],
                    fill=(0, 0, 0))
        fmt = "PNG" if path.suffix.lower() == ".png" else "JPEG"
        out.save(path, format=fmt,
                 **({"quality": 90} if fmt == "JPEG" else {}))
        masked += 1
    return masked


# ------------------------------------------------------------ error scrub
_ABS_PATH_RE = re.compile(
    r"(?<![\w.\-])(?:[A-Za-z]:[\\/]|\\\\|~/|/(?:[^\s/'\"<>\[\](){}]+/)+)"
    r"[^\s'\"<>\[\](){}]*")
# Relative directory part of a media path (fixtures\fake.mp4,
# out/frames/step-01.jpg): the directories go, the basename the
# user themselves typed stays -- BUG-02: replacing the filename
# with a literal <file> left users unable to tell which input
# failed. Absolute paths (above) still lose the basename too:
# a recording's full location/name is not ours to echo.
_REL_MEDIA_PATH_RE = re.compile(
    r"(?<![\w.\-])(?:[^\s'\"<>/\\]+[/\\])+"
    r"([^\s'\"<>/\\]+\.(?:mp4|mov|webm|mkv|avi|m4v|jpg|jpeg|png|srt|vtt))\b",
    re.IGNORECASE)


def scrub_error_text(text) -> str:
    """Make an exception message safe for responses / CLI / logs.

    Absolute paths and sensitive-shaped values are replaced with
    placeholders: an error must explain what failed without
    echoing where the user's recording lives or anything read out
    of it. A bare or relative media filename is kept (directories
    stripped): the user typed that name themselves, and an error
    that cannot name the failing file is useless (BUG-02).
    """
    msg = str(text)
    msg = _ABS_PATH_RE.sub("<path>", msg)
    msg = _REL_MEDIA_PATH_RE.sub(r"\1", msg)
    masked, _ = redact_sensitive_texts([msg])
    msg = masked[0] if masked else msg
    return msg[:500]
