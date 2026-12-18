"""Optional local OCR fallback (tesseract if installed; never required).

Hardening over a bare ``tesseract img stdout``:
- Language packs are probed once (``--list-langs``); if ``chi_sim`` is
  missing we fall back to whatever is installed instead of failing
  every frame with an opaque error.
- Frames are preprocessed (grayscale, contrast stretch, upscale when
  small) which measurably helps tesseract on UI screenshots.
- ``ocr_frames`` runs frames concurrently and drops lines already seen
  in earlier frames (sidebars/topbars repeat verbatim), so the prompt
  only carries new text per frame.
"""
from __future__ import annotations
import io
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path


def _rapidocr_engine():
    """Lazily build a RapidOCR engine (optional pip backend).

    RapidOCR (``pip install rapidocr-onnxruntime``) ships Chinese+
    English models in the wheel, so it works where no system
    tesseract exists (sandbox, plain Windows). Returns None when the
    package is absent or fails to initialise.
    """
    global _RAPIDOCR
    try:
        return _RAPIDOCR
    except NameError:
        pass
    try:
        from rapidocr_onnxruntime import RapidOCR
        _RAPIDOCR = RapidOCR()
    except Exception:
        _RAPIDOCR = None
    return _RAPIDOCR


def ocr_backend() -> str | None:
    """'tesseract', 'rapidocr', or None — tesseract preferred."""
    if shutil.which("tesseract") is not None:
        return "tesseract"
    if _rapidocr_engine() is not None:
        return "rapidocr"
    return None


def ocr_available() -> bool:
    return ocr_backend() is not None


@lru_cache(maxsize=1)
def _installed_langs() -> tuple[str, ...]:
    if not ocr_available():
        return ()
    try:
        out = subprocess.run(["tesseract", "--list-langs"],
                             capture_output=True, text=True, timeout=15)
    except (subprocess.SubprocessError, OSError):
        return ()
    lines = [ln.strip() for ln in (out.stdout + out.stderr).splitlines()]
    return tuple(ln for ln in lines
                 if ln and " " not in ln and not ln.endswith(":"))


def resolve_lang(want: str = "chi_sim+eng") -> str:
    """Intersect the wanted languages with installed packs.

    Falls back to eng, then to any installed language, then to the
    original request (tesseract will error and ocr_frame returns "").
    """
    installed = _installed_langs()
    if not installed:
        return want
    picked = [lang for lang in want.split("+") if lang in installed]
    if picked:
        return "+".join(picked)
    if "eng" in installed:
        return "eng"
    return installed[0]


def _preprocess(path: Path) -> bytes | None:
    """Grayscale + autocontrast + upscale small frames, as PNG bytes."""
    try:
        from PIL import Image, ImageOps
        with Image.open(path) as img:
            img = ImageOps.autocontrast(img.convert("L"))
            if img.width < 1600:  # tesseract likes ~300dpi-ish input
                scale = min(2.0, 1600 / max(img.width, 1))
                img = img.resize((round(img.width * scale),
                                  round(img.height * scale)),
                                 Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, "PNG")
            return buf.getvalue()
    except Exception:
        return None


def _ocr_frame_rapid(path: Path) -> str:
    engine = _rapidocr_engine()
    if engine is None:
        return ""
    try:
        result, _ = engine(str(path))
    except Exception:
        return ""
    if not result:
        return ""
    lines = [str(item[1]).strip() for item in result
             if len(item) > 1 and str(item[1]).strip()]
    return "\n".join(lines)[:800]


def ocr_frame(path: Path, lang: str = "chi_sim+eng") -> str:
    """Best-effort OCR text for one frame; empty string on any failure."""
    backend = ocr_backend()
    if backend is None:
        return ""
    if backend == "rapidocr":
        return _ocr_frame_rapid(path)
    data = _preprocess(path)
    cmd = ["tesseract", "stdin" if data else str(path), "stdout",
           "-l", resolve_lang(lang), "--psm", "6"]
    try:
        out = subprocess.run(cmd, input=data, capture_output=True,
                             timeout=30)
        return out.stdout.decode(errors="replace").strip()[:800]
    except (subprocess.SubprocessError, OSError):
        return ""


def ocr_frames(paths: list[Path], lang: str = "chi_sim+eng",
               max_workers: int = 4) -> list[str]:
    """OCR all frames concurrently; drop lines repeated from earlier frames.

    UI chrome (sidebar, topbar, window title) repeats on every frame;
    sending it 24 times wastes prompt tokens and can drown the new
    text that actually marks a step. Each frame keeps only its new
    lines, in order.
    """
    if not paths:
        return []
    with ThreadPoolExecutor(max_workers=min(max_workers, len(paths))) as pool:
        texts = list(pool.map(lambda p: ocr_frame(p, lang), paths))
    seen: set[str] = set()
    cleaned: list[str] = []
    for text in texts:
        fresh = []
        for line in text.splitlines():
            key = " ".join(line.split()).lower()
            if key and key not in seen:
                seen.add(key)
                fresh.append(line.strip())
        cleaned.append("\n".join(fresh)[:800])
    return cleaned
