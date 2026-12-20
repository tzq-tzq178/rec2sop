"""`rec2sop doctor`: first-run environment diagnostics, fully offline.

Checks the things a first run actually trips over -- Python version,
ffmpeg/ffprobe on PATH, Pillow, provider configuration, output-dir
writability -- and prints one ok/warn/fail line each with a one-line
fix. It never makes a network request (no key is spent, no endpoint
is probed) and never echoes a secret: credentials are reported by
env-var *name* and presence only, endpoints by scheme + host only
(a custom base URL can carry userinfo/query credentials).

Status semantics:
  fail  the pipeline cannot run, or the config would be refused
        (missing ffmpeg, Pillow too old, unknown provider, plain
        http endpoint with credentials -- mirroring VisionClient)
  warn  it runs, but degraded or mock-only. A missing API key is a
        warn, not a fail: the zero-key `--mock` path is a supported
        first run, so doctor must not exit non-zero for it.
Exit code: 0 when every check is ok/warn, 1 when any check fails
(argparse usage errors stay 2, quality gates stay 3, as elsewhere).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from .vision import PROVIDER_NAMES, resolve_provider

MIN_PYTHON = (3, 10)
MIN_PILLOW = (10, 0)
_LOOPBACK = ("127.0.0.1", "localhost", "::1")


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    fix: str = ""

    def as_dict(self) -> dict:
        return {"name": self.name, "status": self.status,
                "detail": self.detail, "fix": self.fix}


def _version_tuple(text: str) -> tuple[int, ...]:
    parts = []
    for chunk in text.split("."):
        digits = ""
        for ch in chunk:
            if not ch.isdigit():
                break
            digits += ch
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def _check_python(version_info=None) -> Check:
    v = tuple(version_info or sys.version_info[:3])
    shown = ".".join(str(n) for n in v)
    if v[:2] >= MIN_PYTHON:
        return Check("python", "ok",
                     f"Python {shown} (>= {'.'.join(map(str, MIN_PYTHON))})")
    return Check(
        "python", "fail", f"Python {shown} is too old",
        f"install Python >= {'.'.join(map(str, MIN_PYTHON))} and "
        "reinstall rec2sop into it (pip install -e .)")


def _probe_tool(name: str) -> tuple[str | None, str | None]:
    """(path, version first line); version None = found but unrunnable."""
    path = shutil.which(name)
    if path is None:
        return None, None
    try:
        out = subprocess.run([path, "-version"], capture_output=True,
                             text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return path, None
    lines = (out.stdout or out.stderr or "").strip().splitlines()
    if out.returncode != 0 or not lines:
        return path, None
    return path, lines[0].strip()[:80]


def _check_tool(name: str) -> Check:
    path, version = _probe_tool(name)
    if path is None:
        return Check(
            name, "fail", f"{name} not found in PATH",
            "install ffmpeg (macOS: brew install ffmpeg; "
            "Debian/Ubuntu: sudo apt install ffmpeg; Windows: "
            "winget install Gyan.FFmpeg), then reopen the terminal")
    if version is None:
        return Check(
            name, "fail", f"{name} found at {path} but not runnable",
            f"reinstall ffmpeg or fix the {name} on PATH, then "
            f"check `{name} -version` works")
    return Check(name, "ok", f"{version} ({path})")


def _check_tesseract() -> Check:
    """Optional OCR engine: missing is a warn, never a fail."""
    path = shutil.which("tesseract")
    if path is None:
        from .ocr import ocr_backend
        if ocr_backend() == "rapidocr":
            return Check("tesseract", "ok",
                         "rapidocr backend available (pip package; "
                         "tesseract not needed)")
        return Check(
            "tesseract", "warn",
            "no OCR backend found (optional; only --ocr "
            "needs it, generation works without OCR)",
            "pip install rapidocr-onnxruntime, or install tesseract "
            "(Windows: winget install UB-Mannheim.TesseractOCR; "
            "macOS: brew install tesseract; Debian/Ubuntu: sudo apt "
            "install tesseract-ocr)")
    return Check("tesseract", "ok", f"tesseract found ({path})")


def _check_pillow() -> Check:
    try:
        import PIL
    except ImportError:
        return Check(
            "pillow", "fail", "Pillow is not importable",
            "pip install 'Pillow>=10' (or reinstall: pip install -e .)")
    version = getattr(PIL, "__version__", "unknown")
    if _version_tuple(str(version))[:2] < MIN_PILLOW:
        return Check(
            "pillow", "fail",
            f"Pillow {version} is older than "
            f"{'.'.join(map(str, MIN_PILLOW))}",
            "pip install -U 'Pillow>=10'")
    return Check("pillow", "ok", f"Pillow {version} importable")


def _env_set(name: str) -> bool:
    """Set and non-blank. A whitespace-only key would be sent as-is
    by a real run and 401, so doctor treats it as missing."""
    return bool(os.environ.get(name, "").strip())


def _is_private_host(host: str) -> bool:
    """True for private/link-local IP literals (not loopback)."""
    import ipaddress
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (ip.is_private or ip.is_link_local) and not ip.is_loopback


def _check_provider(provider: str | None) -> list[Check]:
    """Provider + credentials checks; names/hosts only, never values."""
    try:
        preset = resolve_provider(provider)
    except ValueError:
        # Do not echo the offending value: a key pasted into
        # REC2SOP_PROVIDER by mistake must not land in doctor output.
        return [Check(
            "provider", "fail",
            "selected provider is not a known preset",
            "set REC2SOP_PROVIDER (or --provider) to one of: "
            + ", ".join(PROVIDER_NAMES))]
    model = (os.environ.get("REC2SOP_MODEL")
             or preset.default_model).strip()
    base_url = (os.environ.get("REC2SOP_BASE_URL")
                or preset.base_url).strip().rstrip("/")
    parsed = urlparse(base_url)
    host = (parsed.hostname or "").lower()
    endpoint = f"{parsed.scheme}://{host}" if host else parsed.scheme
    try:
        port = parsed.port  # raises on out-of-range / non-numeric
    except ValueError:
        port = -1
    if port and port > 0:
        endpoint += f":{port}"
    source = "REC2SOP_BASE_URL" if os.environ.get("REC2SOP_BASE_URL") \
        else "preset"
    detail = (f"{preset.name}, model {model}, "
              f"endpoint {endpoint} ({source})")

    key_env = next((env for env in ("REC2SOP_API_KEY",) + preset.key_envs
                    if _env_set(env)), None)
    hook_set = _env_set("REC2SOP_AUTH_HOOK")

    if not model:
        provider_check = Check(
            "provider", "fail",
            f"{preset.name}, model name is empty/whitespace",
            "fix REC2SOP_MODEL to a real model id, or unset it "
            "to use the preset default")
    elif any(c.isspace() or ord(c) < 0x20 for c in base_url):
        provider_check = Check(
            "provider", "fail",
            f"{preset.name}, model {model}, endpoint URL contains "
            "whitespace or control characters",
            "fix REC2SOP_BASE_URL to a plain http(s) endpoint, "
            "e.g. https://api.openai.com/v1")
    elif port == -1 or parsed.fragment:
        provider_check = Check(
            "provider", "fail",
            f"{detail} -- invalid port or fragment in endpoint URL",
            "use a plain https://host[:port]/path base URL")
    elif parsed.scheme not in ("http", "https") or not host:
        provider_check = Check(
            "provider", "fail",
            f"{preset.name}, model {model}, endpoint is not a "
            "valid http(s) URL",
            "fix REC2SOP_BASE_URL to an http(s) endpoint, e.g. "
            "https://api.openai.com/v1")
    elif parsed.scheme == "http" and host not in _LOOPBACK \
            and (key_env or hook_set):
        # Same refusal VisionClient makes, surfaced before a run.
        provider_check = Check(
            "provider", "fail",
            f"{detail} -- credentials would go over plain http",
            "use an https endpoint (or a loopback one for local "
            "models); rec2sop refuses to send keys over plain http")
    elif parsed.scheme == "http" and host not in _LOOPBACK:
        provider_check = Check(
            "provider", "warn",
            f"{detail} -- plain http, frames would be unencrypted",
            "prefer an https endpoint unless this is a trusted LAN "
            "test server")
    elif _is_private_host(host):
        # BYOK: a LAN/self-hosted endpoint is legitimate, so warn,
        # never block -- but frames+key go to that machine, and a
        # base URL copied from a tutorial could point at cloud
        # metadata (169.254.169.254) or an internal service.
        provider_check = Check(
            "provider", "warn",
            f"{detail} -- private/link-local endpoint",
            "fine for a self-hosted/LAN model you trust; otherwise "
            "this sends keyframes and your key to an internal "
            "address -- check REC2SOP_BASE_URL")
    elif parsed.username or parsed.password or parsed.query:
        # Allowed (some gateways), never echoed -- but URL-borne
        # credentials leak into shell history / process lists.
        provider_check = Check(
            "provider", "warn",
            f"{detail} -- endpoint URL carries credentials/query",
            "prefer env-var keys; URL credentials can leak via "
            "shell history and are never shown by rec2sop")
    elif preset.name == "custom" and not (
            os.environ.get("REC2SOP_BASE_URL")
            and os.environ.get("REC2SOP_MODEL")):
        missing = " and ".join(
            env for env in ("REC2SOP_BASE_URL", "REC2SOP_MODEL")
            if not os.environ.get(env))
        provider_check = Check(
            "provider", "fail",
            f"{detail} -- custom without {missing} is not "
            "configured (no fallback; runs will refuse)",
            f"set {missing} to your endpoint / vision model")
    else:
        provider_check = Check("provider", "ok", detail)

    if not preset.needs_key:
        creds = Check("credentials", "ok",
                      f"no API key needed for {preset.name} "
                      "(local/offline provider)")
    elif hook_set:
        spec = os.environ["REC2SOP_AUTH_HOOK"].strip()
        module, sep, func = spec.partition(":")
        if sep and module and func:
            # Format only: doctor does not import user code.
            creds = Check(
                "credentials", "ok",
                "REC2SOP_AUTH_HOOK is set (value not shown; "
                "doctor does not import it)")
        else:
            creds = Check(
                "credentials", "fail",
                "REC2SOP_AUTH_HOOK is set but not module:function",
                "set REC2SOP_AUTH_HOOK=module:function pointing at "
                "your local callable")
    elif key_env:
        creds = Check("credentials", "ok",
                      f"{key_env} is set (value not shown)")
    else:
        names = " / ".join(("REC2SOP_API_KEY",) + preset.key_envs)
        creds = Check(
            "credentials", "warn",
            f"no API key set for {preset.name} (checked {names})",
            f"export one of {names} for real runs, or keep using "
            "the zero-key --mock demo / --provider ollama")
    return [provider_check, creds]


def _check_output(out: Path) -> Check:
    target = out
    while not target.exists() and target.parent != target:
        target = target.parent
    if target.exists() and not target.is_dir():
        return Check(
            "output", "fail", f"{out} exists and is not a directory",
            "pass --out with a directory path (or remove that file)")
    try:
        # A real probe beats os.access (root/ACLs lie); the temp
        # file is removed immediately, nothing is left behind.
        with tempfile.NamedTemporaryFile(dir=target, delete=True):
            pass
    except OSError as e:
        return Check(
            "output", "fail", f"{target} is not writable ({e.strerror})",
            "choose a writable --out directory or fix permissions")
    if out.exists():
        return Check("output", "ok", f"{out} is writable")
    return Check("output", "ok",
                 f"{out} does not exist yet; {target} is writable, "
                 "it will be created on the first run")


def _check_mock(tools_ok: bool) -> Check:
    try:
        from .vision import MockVisionClient  # noqa: F401
    except Exception as e:  # broken install: report, don't crash
        return Check("mock", "fail",
                     f"zero-key mock client not importable ({e})",
                     "reinstall rec2sop (pip install -e .)")
    if not tools_ok:
        return Check(
            "mock", "warn",
            "zero-key --mock needs no API key, but still needs "
            "ffmpeg/ffprobe for keyframe extraction",
            "install ffmpeg (see above), then: "
            "rec2sop <video> --mock")
    return Check(
        "mock", "ok",
        "zero-key path available: rec2sop <video> --mock "
        "(placeholder steps, full pipeline, no model call)")


def run_checks(provider: str | None = None,
               out: Path = Path(".")) -> list[Check]:
    """All doctor checks, in report order. No network, no key use."""
    ffmpeg = _check_tool("ffmpeg")
    ffprobe = _check_tool("ffprobe")
    checks = [_check_python(), ffmpeg, ffprobe, _check_pillow(),
              _check_tesseract()]
    checks += _check_provider(provider)
    checks.append(_check_output(out))
    checks.append(_check_mock(
        ffmpeg.status == "ok" and ffprobe.status == "ok"))
    return checks


def exit_code(checks: list[Check]) -> int:
    return 1 if any(c.status == "fail" for c in checks) else 0


def render_text(checks: list[Check], version: str) -> str:
    lines = [f"rec2sop doctor (rec2sop {version}) -- offline checks, "
             "no network request, no key used"]
    for c in checks:
        lines.append(f"[{c.status}] {c.name}: {c.detail}")
        if c.fix and c.status != "ok":
            lines.append(f"       fix: {c.fix}")
    counts = {s: sum(1 for c in checks if c.status == s)
              for s in ("ok", "warn", "fail")}
    lines.append(f"summary: {counts['ok']} ok, {counts['warn']} warn, "
                 f"{counts['fail']} fail")
    if counts["fail"]:
        lines.append("not ready: fix the [fail] items above, then "
                     "re-run `rec2sop doctor`")
    elif counts["warn"]:
        lines.append("ready with warnings: the zero-key demo works "
                     "now (`rec2sop <video> --mock`); address "
                     "[warn] items for real runs")
    else:
        lines.append("ready: try `rec2sop <video> --mock` or a "
                     "real run with your key")
    return "\n".join(lines)


def render_json(checks: list[Check], version: str) -> dict:
    return {
        "version": version,
        "ok": exit_code(checks) == 0,
        "checks": [c.as_dict() for c in checks],
    }
