"""Export an edited SOP to Markdown (zip), standalone HTML, or PDF.

Steps are dicts: {title, detail, frame_index, timestamp?,
click?: {x, y} | None, redactions?: [{x, y, w, h}]} where click and
redaction boxes use normalized 0..1 coordinates relative to the
screenshot. Redaction pixelates + blurs the boxed regions (faces,
account names, tokens) before export; the click point is drawn as a
numbered marker so readers see exactly where to click. The original
frames on disk are never modified.

No new dependencies: zipfile/html from the stdlib, Pillow (already a
dependency) for image work and PDF page rendering.
"""
from __future__ import annotations
import base64
import html
import io
import math
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .i18n import HTML_LANG, normalize_lang, step_heading, strings

# ---------------------------------------------------------------- redaction

def _clamp_box(box: dict, width: int, height: int) -> tuple[int, int, int, int] | None:
    try:
        x, y = float(box["x"]), float(box["y"])
        w, h = float(box["w"]), float(box["h"])
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        return None  # inf/NaN from a client payload must not crash
    if w < 0:  # dragged right-to-left: normalize instead of 1px box
        x, w = x + w, -w
    if h < 0:
        y, h = y + h, -h
    x0 = max(0, min(width - 1, int(round(x * width))))
    y0 = max(0, min(height - 1, int(round(y * height))))
    x1 = max(x0 + 1, min(width, int(round((x + w) * width))))
    y1 = max(y0 + 1, min(height, int(round((y + h) * height))))
    return x0, y0, x1, y1


def redact_image(img: Image.Image, boxes: list[dict] | None) -> Image.Image:
    """Return a copy with each normalized box pixelated + blurred."""
    if not boxes or not isinstance(boxes, list):
        return img
    out = img.convert("RGB").copy()
    for box in boxes:
        if not isinstance(box, dict):
            continue
        rect = _clamp_box(box, out.width, out.height)
        if rect is None:
            continue
        x0, y0, x1, y1 = rect
        region = out.crop(rect)
        # Pixelate hard (downscale to ~1/24) then blur: text/faces are
        # unrecoverable, unlike a light gaussian alone.
        small = region.resize(
            (max(1, region.width // 24), max(1, region.height // 24)),
            Image.Resampling.BILINEAR)
        region = small.resize(region.size, Image.Resampling.NEAREST)
        region = region.filter(ImageFilter.GaussianBlur(radius=6))
        out.paste(region, (x0, y0))
    return out


# ------------------------------------------------------------ click marker

def valid_click(click) -> tuple[float, float] | None:
    """Normalize a step's click point; None if absent/invalid.

    Accepts {x, y} dicts with 0..1 floats (what the model and the web
    UI produce). Slightly out-of-range values are clamped; anything
    non-numeric is dropped rather than crashing an export.
    """
    if not isinstance(click, dict):
        return None
    if isinstance(click.get("x"), bool) or isinstance(click.get("y"), bool):
        return None
    try:
        x, y = float(click["x"]), float(click["y"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None  # NaN/inf: drop, never clamp inf to the edge
    return min(1.0, max(0.0, x)), min(1.0, max(0.0, y))


def annotate_click(img: Image.Image, click, number: int | None = None,
                   ) -> Image.Image:
    """Return a copy with a numbered ring marker at the click point.

    Ring + center dot + step-number badge, sized relative to the image
    so it stays legible from phone screenshots to 4K captures. Drawn
    after redaction so the marker is never blurred away.
    """
    point = valid_click(click)
    if point is None:
        return img
    out = img.convert("RGB").copy()
    draw = ImageDraw.Draw(out, "RGBA")
    cx, cy = point[0] * out.width, point[1] * out.height
    r = max(16, round(min(out.width, out.height) * 0.045))
    width = max(3, r // 6)
    red = (220, 38, 38, 255)
    # white halo first so the ring reads on any background
    draw.ellipse([cx - r - width, cy - r - width,
                  cx + r + width, cy + r + width],
                 outline=(255, 255, 255, 235), width=width + 2)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                 outline=red, width=width)
    dot = max(3, r // 5)
    draw.ellipse([cx - dot, cy - dot, cx + dot, cy + dot], fill=red)
    if number is not None:
        label = str(number)
        # two-digit step numbers must still fit inside the badge
        font = _font(max(13, round(r * (0.62 if len(label) == 1 else 0.48))),
                     bold=True)
        # badge at the ring's top-right, clamped inside the image
        bx = min(out.width - r, cx + r * 0.55)
        by = max(0.0, cy - r * 1.55)
        draw.ellipse([bx, by, bx + r, by + r], fill=red,
                     outline=(255, 255, 255, 255), width=max(2, width - 1))
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((bx + (r - tw) / 2 - bbox[0],
                   by + (r - th) / 2 - bbox[1]), label,
                  font=font, fill=(255, 255, 255, 255))
    return out


MAX_FRAME_PIXELS = 50_000_000  # >8K; a crafted frame must not OOM export


def md_escape(text) -> str:
    """Defang model/hand-edited text for Markdown output.

    Step text is untrusted (a recording can prompt-inject the model,
    steps.json can be hand-crafted): raw HTML (``<script>``,
    ``<img onerror>``), image embeds (tracking pixels / local-file
    references in some renderers) and link destinations must render
    as literal text, not markup. Plain formatting the model writes
    (bold, lists, code) is left alone.
    """
    out = str(text).replace("<", "&lt;")
    out = out.replace("![", "!\\[").replace("](", "]\\(")
    # Reference-style link definitions ([label]: url) would arm
    # [text][label] links/images elsewhere in the step text.
    import re
    return re.sub(r"(?m)^(\s{0,3})\[", r"\1\\[", out)


def screenshot_image(frame_path: Path, step: dict | None = None,
                     number: int | None = None,
                     annotate: bool = True) -> Image.Image:
    """Load a frame, apply the step's redactions, then its click marker."""
    step = step or {}
    with Image.open(frame_path) as img:
        if img.width * img.height > MAX_FRAME_PIXELS:
            raise ValueError(
                f"frame {frame_path.name} is {img.width}x{img.height} "
                f"(> {MAX_FRAME_PIXELS // 1_000_000} MP); refusing to "
                "decode it")
        out = redact_image(img.convert("RGB"), step.get("redactions"))
        solid = step.get("solid_redactions")
        if solid:
            # Pre-send redaction boxes: solid black, matching
            # apply_pre_redaction — pixelate/blur is the weaker
            # per-step editor redaction, not this promise.
            from PIL import ImageDraw
            draw = ImageDraw.Draw(out)
            for box in solid:
                if isinstance(box, dict):
                    rect = _clamp_box(box, out.width, out.height)
                    if rect is not None:
                        draw.rectangle(
                            [rect[0], rect[1], rect[2] - 1, rect[3] - 1],
                            fill=(0, 0, 0))
    if annotate:
        out = annotate_click(out, step.get("click"), number)
    return out


def screenshot_bytes(frame_path: Path, boxes: list[dict] | None,
                     quality: int = 88, click=None,
                     number: int | None = None,
                     annotate: bool = True,
                     solid_boxes: list[dict] | None = None) -> bytes:
    step = {"redactions": boxes, "click": click,
            "solid_redactions": solid_boxes}
    img = screenshot_image(frame_path, step, number=number,
                           annotate=annotate)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def _step_frame(frames: list[Path], step: dict) -> Path:
    try:
        raw = int(step.get("frame_index", 1))
    except (TypeError, ValueError):
        raw = 1  # client-supplied steps must not crash an export
    idx = min(max(raw, 1), len(frames)) - 1
    return frames[idx]


def _title(lang: str, title: str | None) -> str:
    if not isinstance(title, str) or not title.strip():
        return strings(lang)["doc_title"]
    return " ".join(title.split())


def _step_heading(i: int, step: dict, lang: str) -> str:
    try:
        ts = float(step["timestamp"])
    except (KeyError, TypeError, ValueError):
        ts = None
    if ts is not None and not (math.isfinite(ts) and ts >= 0):
        ts = None  # inf/NaN/negative from a crafted payload: no "(infs)"
    from .status import status_marker
    marker = status_marker(step)
    return step_heading(
        i, " ".join(str(step.get("title", "")).split()), lang, ts) \
        + (f" {marker}" if marker else "")


# ------------------------------------------------------------------ exports

def export_markdown_zip(frames: list[Path], steps: list[dict],
                        title: str | None = None, lang: str = "zh",
                        annotate: bool = True,
                        template: str | None = None,
                        transcript: str = "",
                        source: str = "") -> bytes:
    """sop.md + screenshots/step-NN.jpg in one zip (template-aware)."""
    lang = normalize_lang(lang)
    shots: list[tuple[str, bytes]] = []
    blocks, checklist = [], []
    for i, s in enumerate(steps, 1):
        name = f"screenshots/step-{i:02d}.jpg"
        shots.append((name, screenshot_bytes(
            _step_frame(frames, s), s.get("redactions"),
            click=s.get("click"), number=i, annotate=annotate,
            solid_boxes=s.get("solid_redactions"))))
        blocks.append(f"## {md_escape(_step_heading(i, s, lang))}\n\n"
                      f"{md_escape(s.get('detail', ''))}\n\n"
                      f"![step {i}]({name})")
        detail = md_escape(" ".join(str(s.get("detail", "")).split()))
        clean_title = md_escape(
            " ".join(str(s.get("title", "")).split()))
        checklist.append(f"- [ ] {clean_title}"
                         + (f" — {detail}" if detail else ""))
    from datetime import date
    from .templates import render_template
    md = render_template(template, {
        "title": _title(lang, title), "source": source,
        "frame_count": len(frames), "step_count": len(steps),
        "date": date.today().isoformat(),
        "steps": "\n\n".join(blocks),
        "checklist": "\n".join(checklist), "transcript": transcript,
    }, lang=lang)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("sop.md", md)
        for name, data in shots:
            zf.writestr(name, data)
    return buf.getvalue()


def export_html(frames: list[Path], steps: list[dict],
                title: str | None = None, lang: str = "zh",
                annotate: bool = True, transcript: str = "") -> bytes:
    """Single self-contained HTML file, screenshots as data URIs."""
    t = html.escape(_title(lang, title))
    parts = [
        "<!DOCTYPE html>",
        f'<html lang="{HTML_LANG[normalize_lang(lang)]}">',
        "<head>", '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{t}</title>",
        "<style>body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;"
        "max-width:860px;margin:2rem auto;padding:0 1rem;line-height:1.65;"
        "color:#1a1a1a}img{max-width:100%;border:1px solid #ddd;"
        "border-radius:8px}h2{margin-top:2.2rem}</style>",
        "</head><body>", f"<h1>{t}</h1>",
    ]
    for i, s in enumerate(steps, 1):
        b64 = base64.b64encode(screenshot_bytes(
            _step_frame(frames, s), s.get("redactions"),
            solid_boxes=s.get("solid_redactions"),
            click=s.get("click"), number=i, annotate=annotate)).decode()
        detail_html = html.escape(str(s.get("detail", ""))).replace(
            "\n", "<br>")
        parts += [f"<h2>{html.escape(_step_heading(i, s, lang))}</h2>",
                  f"<p>{detail_html}</p>",
                  f'<img alt="step {i}" src="data:image/jpeg;base64,{b64}">']
    if transcript.strip():
        lines = "<br>".join(html.escape(ln) for ln in
                             transcript.strip().splitlines())
        parts += [f"<h2>{html.escape(strings(lang)['transcript'])}</h2>",
                  f"<p>{lines}</p>"]
    parts += ["</body></html>"]
    return "\n".join(parts).encode("utf-8")


_FONT_CANDIDATES = [
    # Linux
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    # macOS
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    # Windows
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/arial.ttf",
]
_FONT_BOLD_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/arialbd.ttf",
]


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    for cand in (_FONT_BOLD_CANDIDATES if bold else _FONT_CANDIDATES):
        if Path(cand).is_file():
            try:
                return ImageFont.truetype(cand, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str,
          font: ImageFont.ImageFont, max_width: int) -> list[str]:
    """Wrap by character width (works for CJK without spaces)."""
    lines: list[str] = []
    for para in str(text).split("\n"):
        if not para:
            lines.append("")
            continue
        cur = ""
        for ch in para:
            if draw.textlength(cur + ch, font=font) > max_width and cur:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        lines.append(cur)
    return lines


def export_pdf(frames: list[Path], steps: list[dict],
               title: str | None = None, lang: str = "zh",
               annotate: bool = True, transcript: str = "") -> bytes:
    """A4-ish pages rendered with Pillow: heading + detail + screenshot.

    Page-as-image keeps CJK rendering correct with zero extra deps
    (reportlab/weasyprint would be heavy); text is not selectable.
    """
    page_w, page_h, margin = 1240, 1754, 90  # A4 @150dpi
    content_w = page_w - 2 * margin
    title_font, head_font, body_font = _font(52, bold=True), _font(40, bold=True), _font(34)
    pages: list[Image.Image] = []

    def new_page() -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
        page = Image.new("RGB", (page_w, page_h), "white")
        return page, ImageDraw.Draw(page), margin

    page, draw, y = new_page()
    for line in _wrap(draw, _title(lang, title), title_font, content_w):
        draw.text((margin, y), line, font=title_font, fill="#111111")
        y += 68
    y += 30

    def flow(lines, font, line_h, fill):
        """Draw text lines, paginating instead of overflowing.

        A long detail (or a step on a fresh page whose block exceeds
        one page) used to draw past the page edge and silently lose
        text; now lines flow onto new pages.
        """
        nonlocal page, draw, y
        for line in lines:
            if y + line_h > page_h - margin:
                pages.append(page)
                page, draw, y = new_page()
            draw.text((margin, y), line, font=font, fill=fill)
            y += line_h

    for i, s in enumerate(steps, 1):
        shot = screenshot_image(_step_frame(frames, s), s, number=i,
                                annotate=annotate)
        if shot.width > content_w:
            shot = shot.resize(
                (content_w, round(shot.height * content_w / shot.width)),
                Image.Resampling.LANCZOS)
        head_lines = _wrap(draw, _step_heading(i, s, lang).replace("⚠️", "[!]"), head_font, content_w)
        body_lines = _wrap(draw, str(s.get("detail", "")), body_font, content_w)
        # Keep the whole step together: heading + body + screenshot
        # are pre-measured as one block. If it fits a fresh page
        # but not the remaining space, break BEFORE the heading so
        # the title never strands away from its screenshot. If the
        # block exceeds a full page, shrink the screenshot to fit
        # with its text (unless the text alone nearly fills a
        # page, where flow() paginates the text as before).
        text_h = len(head_lines) * 54 + len(body_lines) * 48 + 24
        full_h = page_h - 2 * margin
        if text_h + shot.height > full_h and text_h < full_h - 200:
            target_h = full_h - text_h - 56
            shot = shot.resize(
                (max(1, round(shot.width * target_h / shot.height)),
                 target_h), Image.Resampling.LANCZOS)
        block_h = text_h + shot.height + 56
        if y + block_h > page_h - margin and y > margin:
            pages.append(page)
            page, draw, y = new_page()
        flow(head_lines, head_font, 54, "#111111")
        flow(body_lines, body_font, 48, "#333333")
        y += 24
        avail = page_h - margin - y
        if shot.height > avail > 0:
            # Only reachable when text alone overflowed pages.
            shot = shot.resize(
                (max(1, round(shot.width * avail / shot.height)),
                 avail), Image.Resampling.LANCZOS)
        page.paste(shot, (margin, y))
        draw.rectangle([margin, y, margin + shot.width - 1,
                        y + shot.height - 1], outline="#cccccc")
        y += shot.height + 56
    if transcript.strip():
        y += 20
        flow(_wrap(draw, strings(lang)["transcript"], head_font,
                   content_w), head_font, 54, "#111111")
        for ln in transcript.strip().splitlines():
            flow(_wrap(draw, ln, body_font, content_w), body_font, 48,
                 "#333333")
    pages.append(page)

    buf = io.BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:],
                  resolution=150.0)
    return buf.getvalue()


EXPORTERS = {
    "md": (export_markdown_zip, "application/zip", "sop.zip"),
    "html": (export_html, "text/html; charset=utf-8", "sop.html"),
    "pdf": (export_pdf, "application/pdf", "sop.pdf"),
}


# ------------------------------------------------- re-export an existing SOP

def resolve_sop(path: Path) -> tuple[Path, Path, str]:
    """Locate (steps.json, base_dir, default_stem) for `rec2sop export`.

    Accepts a SOP directory (steps.json + frames/), a steps.json file,
    or the .md from file-mode output (intermediates in .<stem>.rec2sop/).
    Raises ValueError with a user-facing message.
    """
    if path.is_dir():
        steps_json = path / "steps.json"
        if steps_json.is_file():
            return steps_json, path, "sop"
        raise ValueError(
            f"no steps.json in {path} (export takes one SOP directory, "
            "a steps.json, or a generated .md; batch output: export "
            "each SOP subdirectory)")
    if path.is_file() and path.suffix.lower() == ".json":
        return path, path.parent, "sop"
    if path.is_file() and path.suffix.lower() == ".md":
        base = path.parent / f".{path.stem}.rec2sop"
        if (base / "steps.json").is_file():
            return base / "steps.json", base, path.stem
        raise ValueError(
            f"no intermediates for {path} (expected {base}/steps.json; "
            "if they were deleted, re-run rec2sop on the recording)")
    raise ValueError(f"no such SOP: {path}")


def load_sop(path: Path) -> dict:
    """Load steps + frame paths for offline re-export. No model call.

    steps.json is the source of truth: hand edits there are honored,
    edits to the rendered .md are not read back.
    """
    import json
    steps_json, base, stem = resolve_sop(path)
    # A shared/crafted SOP folder is untrusted input: cap the JSON
    # and step count (web export caps at 500 steps / 10 MB bodies;
    # CLI is more generous but not unbounded) so export cannot be
    # turned into a memory/zip bomb.
    try:
        if steps_json.stat().st_size > 10 * 1024 * 1024:
            raise ValueError(
                f"{steps_json} is over 10 MB; not a plausible "
                "steps.json, refusing to load it")
        data = json.loads(steps_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"cannot read {steps_json}: {e}") from e
    steps = data.get("steps") if isinstance(data, dict) else None
    if not isinstance(steps, list) or not steps or not all(
            isinstance(s, dict) for s in steps):
        raise ValueError(f"{steps_json} has no usable steps list")
    if len(steps) > 5000:
        raise ValueError(
            f"{steps_json} has {len(steps)} steps (max 5000); "
            "refusing to export")
    for s in steps:
        for field in ("title", "detail"):
            if field in s and len(str(s[field])) > 20000:
                raise ValueError(
                    f"step {field} in {steps_json} is over 20000 "
                    "characters; refusing to export")
    frames_dir = base / "frames"
    if frames_dir.is_symlink():
        raise ValueError(
            f"{frames_dir} is a symlink; refusing to export frames "
            "from outside the SOP directory (copy the real frames in)")
    frames = sorted(frames_dir.glob("frame_*.jpg"))
    linked = [f.name for f in frames if f.is_symlink()]
    if linked:
        raise ValueError(
            f"frame(s) {', '.join(linked[:3])} in {frames_dir} are "
            "symlinks; refusing to embed files from outside the SOP "
            "directory (copy the real frames in)")
    if not frames:
        raise ValueError(
            f"no keyframes in {base}/frames (intermediates deleted? "
            "re-run rec2sop on the recording to regenerate them)")
    # Pre-send redaction recorded in steps.json must survive
    # offline export (R-01): newer runs already store masked
    # frames/, but a legacy directory may still hold originals —
    # merge the boxes into every step's solid_redactions so
    # mask them either way (black on black is a no-op).
    pre = data.get("pre_redaction")
    boxes = pre.get("boxes") if isinstance(pre, dict) else None
    if isinstance(boxes, list) and boxes:
        valid = [b for b in boxes if isinstance(b, dict) and all(
            isinstance(b.get(k), (int, float))
            and not isinstance(b.get(k), bool)
            for k in ("x", "y", "w", "h"))]
        if valid:
            for s in steps:
                existing = s.get("solid_redactions")
                merged = list(existing) if isinstance(
                    existing, list) else []
                for b in valid:
                    if b not in merged:
                        merged.append(dict(b))
                s["solid_redactions"] = merged
    warnings = []
    declared = data.get("frames")
    if isinstance(declared, int) and declared != len(frames):
        warnings.append(
            f"steps.json declares {declared} frames but "
            f"{len(frames)} found; step screenshots are clamped")
    transcript = ""
    cues = data.get("transcript")
    if isinstance(cues, list) and cues:
        from .subtitles import Cue, transcript_markdown
        parsed = []
        for c in cues:
            if isinstance(c, dict) and isinstance(c.get("text"), str):
                try:
                    parsed.append(Cue(float(c.get("start", 0)),
                                      float(c.get("end", 0)), c["text"]))
                except (TypeError, ValueError):
                    continue
        transcript = transcript_markdown(parsed)
    return {"data": data, "steps": steps, "frames": frames,
            "base": base, "stem": stem, "transcript": transcript,
            "warnings": warnings}
