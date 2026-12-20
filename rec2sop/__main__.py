"""CLI: rec2sop input.mp4 -o sop.md  (batch: rec2sop dir/ -o library/)"""
from __future__ import annotations
import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from . import __version__
from .i18n import LANGS
from .pipeline import run
from .preflight import scrub_error_text
from .templates import BUILTIN_TEMPLATES
from .vision import PROVIDER_NAMES, MockVisionClient, VisionClient

# Extensions that are plainly not recordings. A file passed directly
# with one of these used to reach ffmpeg and fail with its raw English
# "Invalid data found when processing input"; name the real problem
# instead. Unknown extensions still go to ffmpeg (it reads far more
# containers than the batch-scan list).
_NON_VIDEO_EXTS = {".txt", ".md", ".json", ".csv", ".html", ".htm",
                   ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt",
                   ".pptx", ".png", ".jpg", ".jpeg", ".gif", ".bmp",
                   ".webp", ".mp3", ".wav", ".flac", ".srt", ".vtt",
                   ".zip", ".rar", ".7z", ".exe", ".dmg"}


def _input_problems(paths: list[Path], recursive: bool,
                    lang: str) -> tuple[list[str], list[str]]:
    """Classify unusable input paths for a helpful error/warning.

    Returns (fatal, skipped) message lines: ``fatal`` describes paths
    the user named explicitly that cannot be recordings at all,
    ``skipped`` describes missing/empty paths. zh localizes (the CLI
    default SOP language); anything else keeps English, matching
    preflight warnings.
    """
    from .batch import VIDEO_EXTS, collect_inputs
    zh = str(lang or "").lower().startswith("zh")
    exts = "/".join(sorted(VIDEO_EXTS))
    fatal: list[str] = []
    skipped: list[str] = []
    for path in paths:
        if not path.exists():
            skipped.append(
                f"路径不存在：{path}（检查拼写，或先 cd 到录屏所在目录）"
                if zh else
                f"path does not exist: {path} "
                f"(check the spelling, or cd to the recording first)")
        elif path.is_dir() and not collect_inputs([path],
                                                  recursive=recursive):
            nested = (not recursive
                      and bool(collect_inputs([path], recursive=True)))
            if zh:
                msg = f"目录里没有支持的录屏文件（{exts}）：{path}"
                if nested:
                    msg += "；子目录里有录屏，加 --recursive 一并处理"
            else:
                msg = (f"no supported recording ({exts}) in "
                       f"directory: {path}")
                if nested:
                    msg += ("; recordings exist in subdirectories, "
                            "add --recursive to include them")
            skipped.append(msg)
        elif path.is_file() and path.suffix.lower() in _NON_VIDEO_EXTS:
            fatal.append(
                f"这不是录屏文件：{path}（支持 {exts} 等视频格式；"
                f"若确实是录屏被改了扩展名，改回视频扩展名再试）"
                if zh else
                f"not a recording file: {path} (supported: {exts} "
                f"and other video formats; if it really is a "
                f"recording with a renamed extension, rename it back)")
    return fatal, skipped


def _output_problem(out: Path, lang: str, *,
                    batch: bool = False,
                    plain_file: bool = False) -> str | None:
    """Name an unusable -o path before extraction / any model call.

    A bad output path used to surface only at write time -- after
    keyframe extraction and a paid model call -- as a raw English
    errno naming an internal staging dir (``[Errno 20] Not a
    directory: 'afile/.sub.rec2sop'``); ``export -o afile/x.html``
    even raised a traceback. Structural checks only (a file where a
    directory must go, a directory where a file must go); permission
    problems still surface at write time.
    """
    zh = str(lang or "").lower().startswith("zh")
    if plain_file:
        dir_targets, file_targets = [out.parent], [out]
    elif batch:
        dir_targets = [out]
        file_targets = [out / "index.md", out / "batch-summary.json"]
    elif out.suffix.lower() == ".md":
        parent = out.parent if str(out.parent) else Path(".")
        dir_targets = [parent, parent / f"{out.stem}_screenshots",
                       parent / f".{out.stem}.rec2sop"]
        file_targets = [out]
    else:
        dir_targets = [out, out / "screenshots", out / "frames"]
        file_targets = [out / "sop.md", out / "steps.json"]
    for target in dir_targets:
        for cand in (target, *target.parents):
            if cand.is_symlink() or cand.exists():
                if not cand.is_dir():
                    return (
                        f"输出路径不可用：{cand} 已存在且不是目录，"
                        f"无法写入 {out}（换一个 -o 输出位置，"
                        f"或先移走/改名 {cand}）" if zh else
                        f"output path unusable: {cand} exists and is "
                        f"not a directory, so {out} cannot be written "
                        f"(choose a different -o, or move/rename "
                        f"{cand} first)")
                break
    for target in file_targets:
        if target.is_dir():
            return (
                f"输出路径不可用：{target} 已存在且是目录，"
                f"无法写入文件（换一个 -o 输出位置，"
                f"或先移走/改名 {target}）" if zh else
                f"output path unusable: {target} exists and is a "
                f"directory, so the file cannot be written (choose "
                f"a different -o, or move/rename {target} first)")
    # Writability: a read-only output directory used to fail at
    # write time with a raw "[WinError 5] 拒绝访问" / "[Errno 13]".
    # Check the nearest existing ancestor of each directory target
    # (and existing file targets) up front. Mode bits are checked
    # as well as os.access so the answer is the same for root,
    # whose access check bypasses permission bits.
    def _writable(p: Path) -> bool:
        try:
            mode = p.stat().st_mode
        except OSError:
            return True
        if p.is_dir():
            if not mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH):
                return False
        elif not mode & stat.S_IWRITE:
            return False
        return os.access(p, os.W_OK)

    for target in dir_targets:
        for cand in (target, *target.parents):
            if cand.exists():
                if cand.is_dir() and not _writable(cand):
                    return (
                        f"输出目录不可写（只读）：{cand}，无法写入 "
                        f"{out}（换一个 -o 输出位置，或先解除该目录"
                        f"的只读/权限限制）" if zh else
                        f"output directory is read-only / not "
                        f"writable: {cand}, so {out} cannot be "
                        f"written (choose a different -o, or fix "
                        f"the directory permissions first)")
                break
    for target in file_targets:
        if target.is_file() and not _writable(target):
            return (
                f"输出文件不可写（只读）：{target}（换一个 -o 输出"
                f"位置，或先解除该文件的只读属性）" if zh else
                f"output file is read-only / not writable: "
                f"{target} (choose a different -o, or clear its "
                f"read-only attribute first)")
    return None


def _cleanup_failed_output(out: Path, existed_before: bool) -> None:
    """Remove an output tree this run created when the run failed.

    A failed first run used to leave an empty sop-out/ (or one
    holding only staging frames) behind, which looks like a result
    and confuses the next run. Only a tree that did not exist
    before the run is removed -- anything pre-existing, including
    a previous good SOP, is never touched here (pipeline rollback
    owns that case).
    """
    if existed_before:
        return
    try:
        if out.is_dir():
            shutil.rmtree(out, ignore_errors=True)
        elif out.exists():
            out.unlink()
    except OSError:
        pass


def _has_subtitle_stream(video: Path) -> bool:
    """True when ffprobe sees an embedded subtitle stream."""
    if shutil.which("ffprobe") is None:
        return False
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "s",
             "-show_entries", "stream=index", "-of", "csv=p=0",
             str(video)],
            capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _drop_audio_warning(warnings, video: Path, transcript_source=None):
    """Drop the no-audio warning when subtitles already cover it.

    Preflight warns "no audio track" from stream metadata alone;
    a recording with embedded subtitles (or a fused transcript)
    already gives the model the wording help the warning asks
    for, so repeating it is noise.
    """
    if not warnings:
        return warnings
    if not transcript_source and not _has_subtitle_stream(video):
        return warnings
    return [w for w in warnings
            if "无音轨" not in str(w) and "no audio" not in str(w)]


def _serve(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="rec2sop serve",
        description="Local web UI: drag-drop a recording, edit steps, "
                    "redact screenshots, export Markdown/HTML/PDF.")
    ap.add_argument("--host", default="127.0.0.1",
                    help="bind host (default: 127.0.0.1, local only)")
    ap.add_argument("--port", type=int, default=8765,
                    help="bind port (default: 8765)")
    ap.add_argument("--mock", action="store_true",
                    help="force zero-key mock mode in the UI")
    ap.add_argument("--api-token", default=None,
                    help="require this bearer token on /api/* "
                         "(or REC2SOP_SERVE_TOKEN); set one before "
                         "binding beyond localhost")
    ap.add_argument("--cors-origin", default=None,
                    help="allow this CORS origin (browser extension), "
                         "e.g. chrome-extension://<id> or *")
    args = ap.parse_args(argv)
    if not 0 <= args.port <= 65535:
        ap.error("--port must be between 0 and 65535 "
                 "(0 picks a free port)")
    from .web import serve
    return serve(host=args.host, port=args.port, force_mock=args.mock,
                 api_token=args.api_token, cors_origin=args.cors_origin)


def _demo(argv: list[str]) -> int:
    """Zero-key offline demo from the bundled simulated recording.

    Always the mock client: no API key is read and no provider call
    is made. If the bundled asset is missing/corrupt this fails
    explicitly instead of falling back to a real model.
    """
    ap = argparse.ArgumentParser(
        prog="rec2sop demo",
        description="Offline zero-key demo: run the bundled simulated "
                    "recording through the mock pipeline and write a "
                    "sample SOP. No API key, no network, no model "
                    "call -- the steps are placeholders showing the "
                    "output shape, not real analysis.")
    ap.add_argument("-o", "--out", type=Path, default=Path("sop-out"),
                    help="output .md file or directory "
                         "(default: sop-out)")
    ap.add_argument("--lang", choices=list(LANGS), default="zh",
                    help="SOP language (default: zh)")
    ap.add_argument("--quiet", action="store_true",
                    help="suppress progress on stderr (stdout stays "
                         "machine-readable JSON)")
    ap.add_argument("--ocr", action="store_true",
                    help="also run local OCR (tesseract or RapidOCR) "
                         "on the demo frames, as in a real run; "
                         "still zero-key and offline")
    args = ap.parse_args(argv)
    problem = _output_problem(args.out, args.lang)
    if problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2
    from .web import _demo_video
    demo = _demo_video()
    if demo is None:
        print("error: offline demo asset unavailable in this "
              "install; no model call was made", file=sys.stderr)
        return 2
    def progress(msg: str) -> None:
        if not args.quiet:
            print(f"[rec2sop demo] {msg}", file=sys.stderr, flush=True)
    existed_before = args.out.exists()
    if existed_before and not args.quiet:
        print(f"warning: {args.out} already exists and will be "
              f"overwritten （将覆盖已有输出）", file=sys.stderr)
    try:
        result = run(demo, args.out,
                     client=MockVisionClient(lang=args.lang),
                     progress=progress, lang=args.lang,
                     use_ocr=args.ocr,
                     title="rec2sop offline demo (simulated recording)")
    except (RuntimeError, ValueError, OSError) as e:
        _cleanup_failed_output(args.out, existed_before)
        print(f"error: offline demo failed; no model call was made: "
              f"{scrub_error_text(e)}", file=sys.stderr)
        return 1
    print(json.dumps({"demo": True, "offline": True,
                      "mock": True, "model_calls": 0,
                      "frames": result["frames"],
                      "steps": len(result["steps"]),
                      "quality": result["quality"],
                      "warnings": result.get("warnings", []),
                      "sop": result["sop_path"]},
                     ensure_ascii=False, indent=2))
    return 0


def _desktop(argv: list[str]) -> int:
    """Desktop-app mode: local server + open the UI in the browser."""
    ap = argparse.ArgumentParser(
        prog="rec2sop desktop",
        description="Start the local UI and open it in your browser "
                    "(what the packaged desktop build runs).")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--no-browser", action="store_true",
                    help="do not open a browser window")
    args = ap.parse_args(argv)
    if not 0 <= args.port <= 65535:
        ap.error("--port must be between 0 and 65535 "
                 "(0 picks a free port)")
    from .web import serve
    return serve(host="127.0.0.1", port=args.port, force_mock=args.mock,
                 open_browser=not args.no_browser)


def _doctor(argv: list[str]) -> int:
    """Offline first-run diagnostics: Python, ffmpeg/ffprobe,
    Pillow, provider config (env names/host only, never key values),
    output writability, zero-key mock path. No network request."""
    ap = argparse.ArgumentParser(
        prog="rec2sop doctor",
        description="Check this machine is ready to run rec2sop: "
                    "Python version, ffmpeg/ffprobe in PATH, Pillow, "
                    "provider configuration (reports env-var names "
                    "and endpoint host only, never key values), "
                    "output-directory writability, and the zero-key "
                    "--mock path. Fully offline: no network request, "
                    "no key is used. Exit 0 if every check is ok/warn "
                    "(a missing API key is a warn -- --mock still "
                    "works), 1 if any check fails.")
    ap.add_argument("--provider", choices=list(PROVIDER_NAMES),
                    default=None,
                    help="vision provider preset to check (default: "
                         "bailian, or REC2SOP_PROVIDER)")
    ap.add_argument("-o", "--out", type=Path, default=Path("."),
                    help="output directory to test for writability "
                         "(default: current directory)")
    ap.add_argument("--json", action="store_true",
                    help="print a JSON report instead of text")
    args = ap.parse_args(argv)
    from .doctor import exit_code, render_json, render_text, run_checks
    checks = run_checks(provider=args.provider, out=args.out)
    if args.json:
        print(json.dumps(render_json(checks, __version__),
                         ensure_ascii=False, indent=2))
    else:
        print(render_text(checks, __version__))
    return exit_code(checks)


def _check(argv: list[str]) -> int:
    """Offline quality self-check of an existing steps.json / SOP dir."""
    ap = argparse.ArgumentParser(
        prog="rec2sop check",
        description="Score an existing steps.json (or a directory "
                    "containing one) without any model call.")
    ap.add_argument("path", type=Path)
    ap.add_argument("--min-quality", type=int, default=0,
                    help="exit 3 if the score is below this")
    args = ap.parse_args(argv)
    if not 0 <= args.min_quality <= 100:
        ap.error("--min-quality must be between 0 and 100")
    path = args.path
    if path.is_dir():
        for cand in (path / "steps.json",):
            if cand.is_file():
                path = cand
                break
    if not path.is_file():
        print("error: no steps.json at the given path", file=sys.stderr)
        return 2
    try:
        if path.stat().st_size > 10 * 1024 * 1024:
            print("error: steps.json is over 10 MB; refusing to load it",
                  file=sys.stderr)
            return 2
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"error: cannot read steps.json: {scrub_error_text(e)}",
              file=sys.stderr)
        return 2
    if not isinstance(data, dict) or not isinstance(
            data.get("steps", []), list) or not all(
            isinstance(s, dict) for s in data.get("steps", [])):
        print("error: the given file is not a rec2sop steps.json",
              file=sys.stderr)
        return 2
    from .quality import evaluate_quality
    report = evaluate_quality(
        data.get("steps", []), frame_count=data.get("frames"),
        frame_timestamps=data.get("frame_timestamps"),
        transcript=data.get("transcript"))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 3 if report["score"] < args.min_quality else 0


def _eval(argv: list[str]) -> int:
    """Score generated steps against a gold SOP (recall/precision/order)."""
    ap = argparse.ArgumentParser(
        prog="rec2sop eval",
        description="Compare a generated steps.json against a gold "
                    "steps JSON: step recall (miss rate), precision, "
                    "F1 and order accuracy, order-preserving matching.")
    ap.add_argument("gold", type=Path, help="gold steps JSON")
    ap.add_argument("generated", type=Path,
                    help="generated steps.json (or SOP dir containing one)")
    ap.add_argument("--threshold", type=float, default=0.35,
                    help="token-overlap match threshold (default: 0.35)")
    ap.add_argument("--markdown", action="store_true",
                    help="print a Markdown report instead of JSON")
    ap.add_argument("--min-recall", type=float, default=0.0,
                    help="exit 3 if recall is below this (0-1)")
    ap.add_argument("--screenshot-tolerance", type=float, default=2.0,
                    help="seconds a generated step's evidence "
                         "timestamp may differ from the gold anchor "
                         "and still count as screenshot-matched "
                         "(default: 2.0; only scored when gold "
                         "steps carry timestamp_s/frame_index)")
    args = ap.parse_args(argv)
    if not 0.0 <= args.threshold <= 1.0:
        ap.error("--threshold must be between 0 and 1")
    if not 0.0 <= args.min_recall <= 1.0:
        ap.error("--min-recall must be between 0 and 1")
    import math
    if not math.isfinite(args.screenshot_tolerance) or \
            not 0 <= args.screenshot_tolerance <= 3600:
        ap.error("--screenshot-tolerance must be between 0 and 3600")
    gen = args.generated
    if gen.is_dir():
        gen = gen / "steps.json"
    for p in (args.gold, gen):
        if not p.is_file():
            print("error: no such file (check the given paths)",
              file=sys.stderr)
            return 2
    from .evaluate import evaluate, load_steps, render_markdown
    try:
        result = evaluate(load_steps(args.gold), load_steps(gen),
                          threshold=args.threshold,
                          screenshot_tolerance_s=args.screenshot_tolerance)
    except (OSError, ValueError) as e:
        print(f"error: cannot load steps: {scrub_error_text(e)}",
              file=sys.stderr)
        return 2
    if args.markdown:
        print(render_markdown(args.gold.stem, result))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 3 if result["recall"] < args.min_recall else 0


def _export(argv: list[str]) -> int:
    """Re-export an existing SOP offline: no model call, no re-upload.

    The CLI generation path writes Markdown only; HTML/PDF/zip used to
    require the web UI (and a fresh model run). steps.json + frames/
    already hold everything, so export renders from them directly --
    hand edits to steps.json are honored.
    """
    ap = argparse.ArgumentParser(
        prog="rec2sop export",
        description="Re-export an existing SOP (directory, steps.json "
                    "or generated .md) as Markdown, zip, standalone "
                    "HTML or PDF -- offline, no model call. Edit "
                    "steps.json first if you want changed wording; "
                    "edits to the rendered .md are not read back.")
    ap.add_argument("path", type=Path,
                    help="SOP directory, steps.json, or generated .md")
    ap.add_argument("--format", choices=["md", "zip", "html", "pdf"],
                    default=None,
                    help="output format (default: from -o suffix, "
                         "else html)")
    ap.add_argument("-o", "--out", type=Path, default=None,
                    help="output file (default: sop.<ext> in the SOP "
                         "directory, <name>.<ext> next to a .md)")
    ap.add_argument("--template", default=None,
                    help="document template for md/zip: "
                         + "/".join(BUILTIN_TEMPLATES)
                         + ", or a template file path")
    ap.add_argument("--title", default=None,
                    help="document title (default: stored title)")
    ap.add_argument("--lang", choices=list(LANGS), default=None,
                    help="output language for headings (default: "
                         "stored language, else zh; step text is "
                         "not translated)")
    ap.add_argument("--no-annotate", action="store_true",
                    help="do not draw click-point markers")
    args = ap.parse_args(argv)
    if args.title is not None and not args.title.strip():
        ap.error("--title must not be empty")
    fmt = args.format
    if args.out is not None:
        suffix = args.out.suffix.lower().lstrip(".")
        suffix = "html" if suffix == "htm" else suffix
        if not suffix:
            # "-o exported --format html" used to error out even
            # though the format is unambiguous; append it.
            fmt = fmt or "html"
            args.out = args.out.with_suffix(f".{fmt}")
        elif suffix not in ("md", "zip", "html", "pdf"):
            ap.error("-o must end in .md/.zip/.html/.pdf "
                     "(or omit the extension and pass --format)")
        elif fmt is not None and fmt != suffix:
            ap.error(f"--format {fmt} conflicts with -o suffix "
                     f".{suffix}")
        else:
            fmt = suffix
    fmt = fmt or "html"
    if args.template and fmt in ("html", "pdf"):
        ap.error("--template applies to md/zip export only")
    from .export import (export_html, export_markdown_zip, export_pdf,
                         load_sop)
    try:
        sop = load_sop(args.path)
    except ValueError as e:
        print(f"error: {scrub_error_text(e)}", file=sys.stderr)
        return 2
    data, steps, frames = sop["data"], sop["steps"], sop["frames"]
    lang = args.lang or data.get("lang") or "zh"
    if lang not in LANGS:
        lang = "zh"
    title = args.title or data.get("title") or None
    if args.template:
        from .templates import load_template
        try:
            load_template(args.template, lang=lang)
        except (ValueError, OSError) as e:
            ap.error(scrub_error_text(e))
    out = args.out
    if out is None:
        home = (args.path.parent if args.path.suffix.lower() == ".md"
                else sop["base"])
        out = home / f"{sop['stem']}.{fmt}"
    if args.template and Path(args.template).is_file() and \
            out.resolve() == Path(args.template).resolve():
        ap.error("-o would overwrite the template file; "
                 "choose a different output")
    problem = _output_problem(out, lang, plain_file=True)
    if problem:
        print(f"error: {problem}", file=sys.stderr)
        return 2
    if out.is_file():
        print("warning: the output file exists and will be overwritten",
              file=sys.stderr)
    annotate = not args.no_annotate
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        if fmt == "md":
            from .frames import Frame
            from .pipeline import render_markdown
            stamps = data.get("frame_timestamps") or []
            frame_objs = [
                Frame(path=f, timestamp=float(stamps[i])
                      if i < len(stamps) else 0.0)
                for i, f in enumerate(frames)]
            shots = (out.parent / "screenshots" if out.name == "sop.md"
                     else out.parent / f"{out.stem}_screenshots")
            md = render_markdown(
                Path(str(data.get("source") or "recording")),
                frame_objs, steps, shots, out.parent, lang=lang,
                annotate=annotate, template=args.template,
                title=title, transcript=sop["transcript"])
            out.write_text(md, encoding="utf-8")
        elif fmt == "zip":
            out.write_bytes(export_markdown_zip(
                frames, steps, title=title, lang=lang,
                annotate=annotate, template=args.template,
                transcript=sop["transcript"],
                source=str(data.get("source") or "")))
        elif fmt == "html":
            out.write_bytes(export_html(
                frames, steps, title=title, lang=lang,
                annotate=annotate, transcript=sop["transcript"]))
        else:
            out.write_bytes(export_pdf(
                frames, steps, title=title, lang=lang,
                annotate=annotate, transcript=sop["transcript"]))
    except (OSError, ValueError) as e:
        print(f"error: export failed: {scrub_error_text(e)}",
              file=sys.stderr)
        return 2
    print(json.dumps({"path": str(out), "format": fmt,
                      "steps": len(steps), "frames": len(frames),
                      "warnings": sop["warnings"]},
                     ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    # Windows consoles/pipes default to cp1252/cp936; Chinese JSON
    # output must not crash with UnicodeEncodeError.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    _SUBCOMMANDS = ("demo", "serve", "desktop", "doctor", "check",
                    "eval", "export")
    if argv and argv[0] not in _SUBCOMMANDS \
            and not argv[0].startswith("-") \
            and "/" not in argv[0] and "\\" not in argv[0] \
            and "." not in argv[0] and not Path(argv[0]).exists():
        # A bare word that is neither a subcommand nor an existing
        # file is almost certainly a mistyped subcommand; it used
        # to fall through to "path does not exist", which sends
        # users hunting for a file they never meant to name.
        print(f"error: unknown command '{argv[0]}' （未知命令）; "
              f"available subcommands: {', '.join(_SUBCOMMANDS)} "
              f"(or pass a recording file path, e.g. "
              f"rec2sop recording.mp4)", file=sys.stderr)
        return 2
    if argv and argv[0] == "demo":
        return _demo(argv[1:])
    if argv and argv[0] == "serve":
        return _serve(argv[1:])
    if argv and argv[0] == "desktop":
        return _desktop(argv[1:])
    if argv and argv[0] == "doctor":
        return _doctor(argv[1:])
    if argv and argv[0] == "check":
        return _check(argv[1:])
    if argv and argv[0] == "eval":
        return _eval(argv[1:])
    if argv and argv[0] == "export":
        return _export(argv[1:])
    ap = argparse.ArgumentParser(
        prog="rec2sop",
        description="Turn a screen recording into a Markdown SOP with "
                    "screenshots. Multiple videos or a directory = batch "
                    "mode (one SOP each + index.md). Use `rec2sop serve` "
                    "for the local web UI, `rec2sop doctor` to check "
                    "your setup offline, `rec2sop export` to re-export "
                    "an existing SOP as HTML/PDF/zip without a model "
                    "call. Use `rec2sop demo` for the zero-key "
                    "offline demo with the bundled simulated "
                    "recording.")
    ap.add_argument("video", type=Path, nargs="+",
                    help="input recording(s) (mp4/mov/webm...) or a "
                         "directory of recordings (batch mode)")
    ap.add_argument("-o", "--out", type=Path, default=Path("sop-out"),
                    help="output .md file (screenshots go to "
                         "<name>_screenshots/) or output directory "
                         "(default: sop-out; batch mode needs a directory)")
    ap.add_argument("--mock", action="store_true",
                    help="zero-key demo: placeholder steps, no model call")
    ap.add_argument("--lang", choices=list(LANGS), default="zh",
                    help="SOP language (default: zh)")
    ap.add_argument("--provider", choices=list(PROVIDER_NAMES), default=None,
                    help="vision provider preset (default: bailian, or "
                         "REC2SOP_PROVIDER); picks endpoint, default model "
                         "and provider key env var")
    ap.add_argument("--model", default=None, help="vision model id")
    ap.add_argument("--base-url", default=None,
                    help="OpenAI-compatible base URL")
    ap.add_argument("--template", default=None,
                    help="document template: "
                         + "/".join(BUILTIN_TEMPLATES)
                         + ", or a path to a template file ($title/$steps/"
                           "$checklist/$transcript placeholders)")
    ap.add_argument("--title", default=None, help="document title")
    ap.add_argument("--subtitles", type=Path, default=None,
                    help="subtitle/transcript file (.srt/.vtt) to fuse "
                         "into step generation (default: auto-detect "
                         "sidecar or embedded stream)")
    ap.add_argument("--no-subtitles", action="store_true",
                    help="do not auto-detect sidecar/embedded subtitles")
    ap.add_argument("--jobs", type=int, default=2,
                    help="batch parallelism (default: 2)")
    ap.add_argument("--recursive", action="store_true",
                    help="batch: scan directories recursively")
    ap.add_argument("--scene-threshold", type=float, default=0.1,
                    help="ffmpeg scene-change threshold (default: 0.1)")
    ap.add_argument("--max-frames", type=int, default=24,
                    help="max keyframes extracted (default: 24)")
    ap.add_argument("--chunk-frames", type=int, default=0,
                    help="split keyframes into overlapping chunks of "
                         "this many frames, one model call each — for "
                         "long recordings raise --max-frames too, e.g. "
                         "--max-frames 72 --chunk-frames 12 "
                         "(default: 0 = single call)")
    ap.add_argument("--min-interval", type=float, default=0.8,
                    help="min seconds between keyframes (default: 0.8)")
    ap.add_argument("--no-annotate", action="store_true",
                    help="do not draw click-point markers on screenshots")
    ap.add_argument("--plugin-dir", type=Path, default=None,
                    help="directory of local .py plugins "
                         "(transform_steps/on_quality hooks; opt-in, "
                         "or REC2SOP_PLUGIN_DIR)")
    ap.add_argument("--min-quality", type=int, default=0,
                    help="exit 3 if the quality self-check score is "
                         "below this (output is still written)")
    ap.add_argument("--quiet", action="store_true",
                    help="suppress progress messages on stderr "
                         "(stdout stays machine-readable JSON)")
    ap.add_argument("--pre-redact", action="append", default=[],
                    metavar="X,Y,W,H",
                    help="mask a fixed normalized region (0..1) on "
                         "every keyframe BEFORE OCR/model call, e.g. "
                         "--pre-redact 0,0,1,0.08 for browser chrome; "
                         "repeatable, solid fill, exports inherit it. "
                         "Regions are manual — no auto-detection")
    ap.add_argument("--pre-redact-top", type=float, default=0.0,
                    metavar="FRAC",
                    help="shortcut: pre-mask the top FRAC of every "
                         "frame (0..0.5), e.g. 0.08 for an address bar")
    ap.add_argument("--no-text-redact", action="store_true",
                    help="do not mask sensitive-looking values "
                         "(keys, passwords, email, phone, ID, "
                         "private IPs) in subtitle/OCR text before "
                         "the model call; masking is on by default "
                         "and placeholders like [email] keep the "
                         "step meaning")
    ap.add_argument("--refine-evidence", action="store_true",
                    help="re-extract each step's screenshot from "
                         "the original video within +-2s of its "
                         "evidence timestamp (frame after the "
                         "largest visual change). Opt-in: blind-test "
                         "anchors did not improve (3/22 -> 2/22), "
                         "so sampled keyframes stay the default")
    ap.add_argument("--ocr", action="store_true",
                    help="add local OCR text to the prompt if a backend "
                         "is available (tesseract, or RapidOCR via "
                         "pip install rapidocr-onnxruntime)")
    ap.add_argument("--version", action="version",
                    version=f"rec2sop {__version__}")
    args = ap.parse_args(argv)
    if not 2 <= args.max_frames <= 1000:
        ap.error("--max-frames must be between 2 and 1000")
    if args.chunk_frames == 1 or not 0 <= args.chunk_frames <= 1000:
        ap.error("--chunk-frames must be 0 (single call) or 2-1000")
    if not 0.0 <= args.scene_threshold <= 1.0:
        ap.error("--scene-threshold must be between 0 and 1")
    import math
    if not math.isfinite(args.min_interval) or \
            not 0 <= args.min_interval <= 3600:
        ap.error("--min-interval must be between 0 and 3600")
    if not 1 <= args.jobs <= 32:
        ap.error("--jobs must be between 1 and 32")
    if not 0 <= args.min_quality <= 100:
        ap.error("--min-quality must be between 0 and 100")
    zh = str(args.lang or "").lower().startswith("zh")
    if args.subtitles and not args.subtitles.is_file():
        ap.error(f"字幕文件不存在：{args.subtitles}" if zh else
                 f"subtitle file not found: {args.subtitles}")
    if args.plugin_dir and not args.plugin_dir.is_dir():
        ap.error(f"插件目录不存在：{args.plugin_dir}" if zh else
                 f"plugin directory not found: {args.plugin_dir}")
    if args.template:
        # Validate now: a typo'd template used to fail only at
        # render time, after extraction + a paid model call.
        from .templates import load_template
        try:
            load_template(args.template, lang=args.lang)
        except (ValueError, OSError) as e:
            ap.error(scrub_error_text(e))
    from .preflight import parse_pre_redact_boxes
    try:
        pre_redact_boxes = parse_pre_redact_boxes(args.pre_redact)
    except ValueError as e:
        ap.error(scrub_error_text(e))
    if not 0.0 <= args.pre_redact_top <= 0.5:
        ap.error("--pre-redact-top must be between 0 and 0.5")
    if args.pre_redact_top:
        pre_redact_boxes = parse_pre_redact_boxes(
            [f"0,0,1,{args.pre_redact_top}"]) + pre_redact_boxes
    if args.title is not None and not args.title.strip():
        ap.error("--title must not be empty")

    from .batch import collect_inputs
    videos = collect_inputs(args.video, recursive=args.recursive)
    # Same recording passed twice used to silently run as one.
    # collect_inputs already dedupes; detect explicit repeats here
    # so the user hears about it, and dedupe again below for the
    # named-explicitly-plus-found-via-directory case.
    named = [p.resolve() for p in args.video if p.is_file()]
    if len(named) != len(set(named)) and not args.quiet:
        print("warning: duplicate input skipped "
              "（重复输入，已去重）", file=sys.stderr)
    seen: set[Path] = set()
    unique_videos: list[Path] = []
    for v in videos:
        key = v.resolve()
        if key in seen:
            if not args.quiet:
                print(f"warning: duplicate input skipped "
                      f"（重复输入，已去重）: {v}", file=sys.stderr)
            continue
        seen.add(key)
        unique_videos.append(v)
    videos = unique_videos
    fatal, skipped = _input_problems(args.video, args.recursive,
                                     args.lang)
    if fatal:
        # Plain one-line error, not ap.error's full usage dump:
        # the problem is the input, not the flag syntax.
        print("error: " + ("；".join(fatal) if zh
                           else "; ".join(fatal)), file=sys.stderr)
        return 2
    if not videos:
        detail = ("；".join(skipped) if zh else "; ".join(skipped))
        print("error: " + (detail or ("没有找到可处理的录屏" if zh
                                      else "no video found at the "
                                           "given path(s)")),
              file=sys.stderr)
        return 2
    for msg in skipped:
        # A typo'd path next to valid ones used to be silently
        # dropped (exit 0, SOP written) -- the user never learned
        # one recording was never processed.
        print(f"warning: {'已跳过' if zh else 'skipped'}: {msg}",
              file=sys.stderr)
    batch = len(videos) > 1 or args.video[0].is_dir()
    if batch and args.out.suffix.lower() == ".md":
        ap.error("batch mode needs an output directory, not a .md file")
    problem = _output_problem(args.out, args.lang, batch=batch)
    if problem:
        # Before extraction and any (paid) model call: a bad -o used
        # to fail only at write time, after both. Plain error, no
        # usage dump -- the flags were fine, the path was not.
        print(f"error: {problem}", file=sys.stderr)
        return 2
    # Overwrite notice for directory/batch outputs (the .md-file
    # case warns below): re-running into an existing SOP used to
    # silently replace it.
    if not args.quiet and args.out.suffix.lower() != ".md":
        existing = [args.out / name for name in
                    ("index.md", "sop.md", "steps.json")]
        if any(p.is_file() for p in existing):
            print(f"warning: {args.out} already contains a SOP and "
                  f"will be overwritten （将覆盖已有输出）",
                  file=sys.stderr)
    # Never destroy an input: -o pointing at the recording itself
    # (e.g. a recording saved as vid.md) used to overwrite it with
    # the SOP after extraction. Same for subtitles/template files.
    if not batch and args.out.suffix.lower() == ".md":
        out_resolved = args.out.resolve()
        protected = [videos[0]] + ([args.subtitles]
                                   if args.subtitles else [])
        if args.template and Path(args.template).is_file():
            protected.append(Path(args.template))
        for src in protected:
            if out_resolved == src.resolve():
                ap.error("-o would overwrite an input file; "
                         "choose a different output")
        if args.out.is_file() and not args.quiet:
            try:
                head = args.out.read_text(
                    encoding="utf-8", errors="replace")[:65536]
            except OSError:
                head = ""
            if "rec2sop:step" not in head:
                print("warning: the output file exists and does not look "
                      "like a generated SOP; it will be overwritten",
                      file=sys.stderr)
            else:
                print("warning: the output file exists and will be "
                      "overwritten （将覆盖已有输出）",
                      file=sys.stderr)
    if args.subtitles and batch:
        ap.error("--subtitles applies to a single video; in batch mode "
                 "sidecar/embedded subtitles are auto-detected per video")

    def make_client():
        if args.mock:
            return MockVisionClient(lang=args.lang)
        return VisionClient(model=args.model, base_url=args.base_url,
                            provider=args.provider)

    if not args.mock:
        try:
            probe = make_client()
        except ValueError as e:
            # unknown provider env / bad auth hook / plain-http key:
            # configuration error, exit 2, no traceback.
            print(f"error: {scrub_error_text(e)}", file=sys.stderr)
            return 2
        if not probe.has_credentials():
            envs = " / ".join(("REC2SOP_API_KEY",) + probe.preset.key_envs)
            print(f"error: no API key for provider {probe.provider}. "
                  f"Set {envs} (BYOK), or try the zero-key demo: "
                  f"rec2sop <video> --mock", file=sys.stderr)
            return 2

    def progress(msg: str) -> None:
        if not args.quiet:
            print(f"[rec2sop] {msg}", file=sys.stderr, flush=True)

    run_kwargs = dict(progress=progress,
                      scene_threshold=args.scene_threshold,
                      max_frames=args.max_frames,
                      min_interval=args.min_interval,
                      lang=args.lang, use_ocr=args.ocr,
                      annotate=not args.no_annotate,
                      template=args.template, title=args.title,
                      use_subtitles=not args.no_subtitles,
                      plugin_dir=args.plugin_dir,
                      chunk_frames=args.chunk_frames,
                      pre_redact_boxes=pre_redact_boxes,
                      redact_text=not args.no_text_redact,
                      refine_evidence=args.refine_evidence)
    existed_before = args.out.exists()
    try:
        if batch:
            from .batch import display_labels, run_batch
            summary = run_batch(videos, args.out, make_client,
                                jobs=args.jobs, **run_kwargs)
            for r in summary["results"]:
                if r.get("warnings"):
                    r["warnings"] = _drop_audio_warning(
                        r["warnings"], Path(r["video"]))
            if summary["failed"] and not summary["succeeded"]:
                _cleanup_failed_output(args.out, existed_before)
            labels = display_labels(
                [Path(r["video"]) for r in summary["results"]])
            for label, r in zip(labels, summary["results"]):
                if not args.quiet:
                    for w in r.get("warnings", []):
                        print(f"warning: {label}: {scrub_error_text(w)}",
                              file=sys.stderr)
                if not r["ok"]:
                    print(f"error: one recording failed ({label}): "
                          f"{scrub_error_text(r['error'])}",
                          file=sys.stderr)
            scores = [r["quality"]["score"] for r in summary["results"]
                       if r.get("quality")]
            print(json.dumps(
                {"total": summary["total"],
                 "quality_min": min(scores) if scores else None,
                 "quality_avg": (round(sum(scores) / len(scores), 1)
                                 if scores else None),
                 "succeeded": summary["succeeded"],
                 "failed": summary["failed"],
                 "warnings": [
                     f"{label}: {w}"
                     for label, r in zip(labels, summary["results"])
                     for w in r.get("warnings", [])],
                 "index": summary["index"]},
                ensure_ascii=False, indent=2))
            return (1 if summary["failed"] else
                    3 if scores and min(scores) < args.min_quality
                    else 0)
        result = run(videos[0], args.out, client=make_client(),
                     subtitles=args.subtitles, **run_kwargs)
        result["warnings"] = _drop_audio_warning(
            result.get("warnings", []), videos[0],
            result.get("transcript_source"))
    except (RuntimeError, ValueError, OSError) as e:
        _cleanup_failed_output(args.out, existed_before)
        if isinstance(e, PermissionError):
            print(f"error: 输出位置不可写（只读/权限不足）："
                  f"{args.out}（换一个 -o 输出位置，或检查该目录"
                  f"权限）" if zh else
                  f"error: output location is not writable "
                  f"(read-only / permission denied): {args.out} "
                  f"(choose a different -o, or check permissions)",
                  file=sys.stderr)
            return 1
        print(f"error: {scrub_error_text(e)}", file=sys.stderr)
        return 1
    if not args.quiet:
        for w in result.get("warnings", []):
            print(f"warning: {w}", file=sys.stderr)
    print(json.dumps({"frames": result["frames"],
                      "quality": result["quality"],
                      "steps": len(result["steps"]),
                      "usage": result["usage"],
                      "model_calls": result.get("model_calls", 1),
                      "mock_calls": result.get("mock_calls", 0),
                      "warnings": result.get("warnings", []),
                      "pre_redaction": result.get("pre_redaction", {}),
                      "text_redaction": result.get(
                          "text_redaction", {}),
                      "transcript_source": result["transcript_source"],
                      "sensitive_findings": result.get(
                          "sensitive_findings", []),
                      "sop": result["sop_path"]},
                     ensure_ascii=False, indent=2))
    if result["quality"]["score"] < args.min_quality:
        print(f"quality {result['quality']['score']}/100 below "
              f"--min-quality {args.min_quality}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
