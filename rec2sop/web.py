"""Local web UI: drag-drop upload -> editable steps -> export.

Zero new dependencies (stdlib http.server). Binds to 127.0.0.1 by
default; the API key stays server-side in env vars, never sent to the
browser. Mock mode works with no key at all.

    rec2sop serve            # http://127.0.0.1:8765
    rec2sop serve --mock     # force zero-key demo mode
"""
from __future__ import annotations
import atexit
import hmac
import ipaddress
import json
import math
import os
import re
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .export import EXPORTERS
from .i18n import LANGS, normalize_lang
from .pipeline import (generate_from_prepared, generate_steps,
                       prepare_send)
from .preflight import (parse_pre_redact_boxes, scan_sensitive_text,
                        scrub_error_text)
from .vision import MockVisionClient, VisionClient

MAX_UPLOAD = 300 * 1024 * 1024  # 300 MB
MAX_JSON_BODY = 10 * 1024 * 1024  # export/quality payloads, not uploads
MAX_STEPS = 500
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
# Jobs hold frames on disk + steps in memory. Without eviction a long
# serve session leaks temp dirs forever; keep the newest few and drop
# anything idle past the TTL (the UI restores via GET, so a dropped
# job simply reads as "server restarted" and the user re-uploads).
MAX_JOBS = 8
JOB_TTL_SECONDS = 2 * 60 * 60
# CSRF: every state-changing / quota-spending /api/* call must carry
# this custom header (a cross-site form or no-cors fetch cannot set
# it) AND a loopback Origin for this exact server port (or the one
# exact --cors-origin the owner configured, e.g. the extension).
CSRF_HEADER = "X-Rec2SOP-Request"
CSRF_HEADER_VALUE = "1"
# Temp job dirs: removed on exit/signal; SIGKILL/power loss cannot run
# cleanup, so the next start deletes dirs whose owner heartbeat is
# older than this retention. A live owner's fresh heartbeat is never
# deleted, however old the directory itself is.
TEMP_RETENTION_SECONDS = JOB_TTL_SECONDS
# R1 owner/heartbeat/lease/expiry rules for temp job dirs:
# - owner: marker {pid, instance, created, heartbeat}; a running
#   instance refreshes heartbeat every HEARTBEAT_INTERVAL_SECONDS
#   for every dir it owns, however long the user edits in-browser.
# - expiry: heartbeat older than TEMP_RETENTION_SECONDS and owner
#   pid dead -> swept at next startup.
# - live-pid grace: pid alive but heartbeat stale (hung owner, an
#   older build without the heartbeat thread, or a reused pid) is
#   kept only until OWNER_HARD_RETENTION_SECONDS past the last
#   heartbeat, then swept anyway -- a live pid never retains a
#   directory forever, so TTL reclamation and PID-reuse safety hold.
# - marker writes are atomic (same-dir temp file + os.replace), so
#   a concurrent sweep never reads a half-written marker (F-01).
# - corrupt/unreadable or missing marker is NOT proof of expiry
#   (F-02): the dir is kept, first discovery is recorded in a
#   sidecar, and it is reclaimed only after the hard retention
#   past that discovery with no recent marker write -- bounded
#   recovery, never indefinite retention, and directory mtime is
#   never the sole evidence an owner is gone.
HEARTBEAT_INTERVAL_SECONDS = 60
OWNER_HARD_RETENTION_SECONDS = 24 * 60 * 60
OWNER_MARKER = ".rec2sop-owner.json"
OWNER_CORRUPT_SIDECAR = ".rec2sop-owner-corrupt.json"
_MARKER_TMP_PREFIX = OWNER_MARKER + ".tmp-"
_INSTANCE_ID = uuid.uuid4().hex
_heartbeat_stop = threading.Event()
# Rate / concurrency defaults (documented in docs/API.md): creation
# endpoints spend model quota, so they are tighter than export etc.
RATE_CREATION_PER_MIN = 30
RATE_SENSITIVE_PER_MIN = 240
# Failed token guesses (any method, GET included): beyond loopback
# the token is the only lock, so brute force gets its own bucket.
RATE_AUTH_FAIL_PER_MIN = 30
# Minimum token length for non-loopback binds; "--api-token x" on a
# LAN was guessable in seconds.
MIN_API_TOKEN_LENGTH = 16
MAX_CONCURRENT_CREATIONS = 2
REQUEST_TIMEOUT_SECONDS = 120

_jobs: dict[str, dict] = {}
# Pre-send previews: extracted frames + masked text awaiting the
# user's confirm/cancel. No model call has happened for these yet;
# cancelling deletes the temp dir with model_calls == 0.
_previews: dict[str, dict] = {}
_jobs_lock = threading.Lock()


class PreviewConflict(Exception):
    """Preview already claimed by a concurrent confirm (HTTP 409)."""
_active_dirs: set[Path] = set()
_active_dirs_lock = threading.Lock()
# W01: dirs whose removal failed once; retried on later sweeps
# instead of being reported deleted while files remain.
_pending_removals: set[Path] = set()
_rate_hits: dict[tuple[str, str], deque] = {}
_rate_lock = threading.Lock()
_creation_semaphore = threading.BoundedSemaphore(MAX_CONCURRENT_CREATIONS)
# BUG-01 (Windows): a just-uploaded file in %TEMP% can be briefly
# locked by antivirus/indexer scanning, so the first ffprobe sees
# an unreadable/empty file and reports "cannot read ... as a
# video" for a perfectly good recording (Linux never reproduces).
# Retry that one probe-stage error a couple of times before
# failing; it happens before any model call, so retrying is free.
# WKBD Windows retest 2026-12-21: lock outlived (0.3, 1.0);
# widen to ~7.5s total before giving up.
_CANNOT_READ_RETRY_DELAYS = (0.5, 1.0, 2.0, 4.0)
_CANNOT_READ_RE = re.compile(r"cannot read .* as a video")



def _humanize_error(msg: str) -> str:
    """Scrubbed, Chinese, actionable web error text.

    Newbie retest 2026-12-21: a bad upload surfaced as
    "cannot read bad.mp4 as a video: <path> Invalid data..." --
    the <path> is scrub_error_text's absolute-path placeholder
    leaking into the ffmpeg detail, and the whole sentence was
    English with no next step. Strip placeholder tokens and
    translate the two errors a first-time user actually hits.
    CLI errors are untouched (they already name the real path).
    """
    text = scrub_error_text(msg)
    text = re.sub(r"<path>[:：]?\s*", "", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    m = re.match(r"cannot read (\S+) as a video(?:: (.*))?$", text)
    if m:
        name, detail = m.group(1), m.group(2)
        out = f"无法读取 {name}：它不是有效视频文件"
        if detail and "no video stream" in detail:
            out += "（没有视频流，疑似纯音频）"
        out += ("。请确认文件能在播放器里正常打开、不是改了扩展名的"
                "文本/音频，换一个 mp4/mov/webm/mkv/avi/m4v 录屏再试")
        return out
    if text.startswith("unsupported file type"):
        return ("不支持的文件类型：请上传 mp4/mov/webm/mkv/avi/m4v "
                "格式的录屏")
    return text


def _retry_cannot_read(fn, source: str, internal: str):
    """Run ``fn``; retry transient cannot-read, rename in errors.

    The upload lives on disk as ``input<ext>``; errors must name
    the user's file (BUG-02), not the internal temp name.
    """
    delays = list(_CANNOT_READ_RETRY_DELAYS)
    while True:
        try:
            return fn()
        except (RuntimeError, ValueError) as e:
            if not _CANNOT_READ_RE.search(str(e)):
                raise
            if not delays:
                name = _source_name(source)
                if name and internal and internal != name:
                    raise type(e)(
                        str(e).replace(internal, name)) from e
                raise
            delay = delays.pop(0)
            print(f"warning: transient cannot-read for upload "
                  f"({source}); retrying in {delay}s",
                  file=sys.stderr)
            time.sleep(delay)


def _discard_state_for_dir(work: Path) -> None:
    """Drop any job/preview entries pointing at ``work``.

    Failure isolation (BUG-01): a failed creation must leave no
    half-registered state behind for later requests to trip over.
    """
    with _jobs_lock:
        for store in (_jobs, _previews):
            for key in [k for k, v in store.items()
                        if v.get("dir") == work]:
                store.pop(key, None)
# Bounded server-side record of CSRF rejections (endpoint + reason
# only, never headers/bodies): no-cors responses are opaque in the
# browser, so this log + model-call counts are the rejection proof.
_csrf_rejections: deque = deque(maxlen=100)
_force_mock = False
_api_token: str | None = None   # REC2SOP_SERVE_TOKEN / serve --api-token
_cors_origin: str | None = None  # opt-in, for the browser extension
_bind_host = "127.0.0.1"


def _atomic_write_json(path: Path, payload: dict) -> bool:
    """Write JSON so concurrent readers see old or new, never half.

    F-01: same-directory temp file, flush+fsync, os.replace. The
    temp name is unique per writer; a failed write removes its
    temp file, and the previous complete file stays readable.
    """
    tmp = path.with_name(
        f"{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex}")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def _write_owner_marker(work: Path) -> None:
    created = None
    try:
        old = json.loads((work / OWNER_MARKER).read_text(
            encoding="utf-8"))
        if old.get("instance") == _INSTANCE_ID:
            created = float(old.get("created"))
    except (OSError, ValueError, TypeError, AttributeError):
        created = None
    now = time.time()
    if _atomic_write_json(work / OWNER_MARKER,
                          {"pid": os.getpid(),
                           "instance": _INSTANCE_ID,
                           "created": created if created is not None
                           else now, "heartbeat": now}):
        try:  # marker healthy again: drop any corrupt record
            (work / OWNER_CORRUPT_SIDECAR).unlink()
        except OSError:
            pass


def _heartbeat_loop() -> None:
    """Keep owned dirs' heartbeats fresh while this instance lives.

    R1: browser-side editing makes no server calls, so endpoint
    touches alone let an active job look stale after 2 h and a
    second instance's startup sweep deleted it. The owner, not
    user activity, is what proves the dir is still in use.
    """
    while not _heartbeat_stop.wait(HEARTBEAT_INTERVAL_SECONDS):
        with _active_dirs_lock:
            dirs = list(_active_dirs)
        for d in dirs:
            if d.is_dir():
                _write_owner_marker(d)


def _start_heartbeat() -> threading.Thread:
    _heartbeat_stop.clear()
    t = threading.Thread(target=_heartbeat_loop, daemon=True,
                         name="rec2sop-heartbeat")
    t.start()
    return t


def _touch_owner(work: Path) -> None:
    _write_owner_marker(work)


def _new_job_dir() -> Path:
    work = Path(tempfile.mkdtemp(prefix="rec2sop-job-"))
    _write_owner_marker(work)
    with _active_dirs_lock:
        _active_dirs.add(work)
    return work


def _remove_job_dir(work) -> bool:
    """Remove a temp job dir; True only if it is actually gone.

    W01: callers must not report deletion on False. A failed
    removal is remembered in _pending_removals and retried by
    later sweeps (a file held open by an exporter/antivirus often
    frees up seconds later).
    """
    work = Path(work)
    with _active_dirs_lock:
        _active_dirs.discard(work)
    # Windows: a just-exited ffmpeg/ffprobe or an AV scan can hold
    # a file in the tree for a moment; retry briefly before giving
    # up to _pending_removals (BUG-01 cleanup hardening).
    for delay in (0, 0.1, 0.3):
        if delay:
            time.sleep(delay)
        try:
            shutil.rmtree(work)
            break
        except FileNotFoundError:
            break
        except OSError:  # no paths in logs, ever
            if not work.exists():
                break
    else:
        print("warning: could not fully remove a temporary job "
              "directory", file=sys.stderr)
    if work.exists():
        with _active_dirs_lock:
            _pending_removals.add(work)
        return False
    with _active_dirs_lock:
        _pending_removals.discard(work)
    return True


def _retry_pending_removals() -> int:
    """Retry previously failed removals; returns how many cleared.

    A pending path that is back in _active_dirs is a live job dir
    (temp-name reuse after the original was finally removed):
    never delete it out from under its job (BUG-01 pollution
    vector); just forget the stale pending entry.
    """
    with _active_dirs_lock:
        pending = [d for d in _pending_removals
                   if d not in _active_dirs]
        _pending_removals.intersection_update(pending)
    return sum(1 for d in pending if _remove_job_dir(d))


def cleanup_all_jobs() -> None:
    """Remove every job/active temp dir (exit, signal, atexit)."""
    with _jobs_lock:
        dirs = [job["dir"] for job in _jobs.values()]
        dirs += [p["dir"] for p in _previews.values()]
        _jobs.clear()
        _previews.clear()
    with _active_dirs_lock:
        dirs += list(_active_dirs)
    for d in dict.fromkeys(dirs):
        _remove_job_dir(d)


def _pid_alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        # os.kill(pid, 0) on Windows terminates the target instead of
        # probing it; query the process handle instead.
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.GetLastError() == 5  # access denied: exists
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


_TIMESTAMP_FUTURE_SKEW_SECONDS = 300


def _valid_timestamp(value, now: float):
    """Epoch seconds from JSON, or None if not a sane timestamp.

    Python's json accepts NaN/Infinity literals; a NaN heartbeat
    or first_seen would make every age comparison False and drop
    the dir straight into reclaim. Reject non-numbers (bool/str
    included), non-finite values, pre-epoch/negative values and
    far-future values (small clock skew is tolerated).
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        ts = float(value)
    except OverflowError:
        # Huge int from JSON (e.g. 10**400) overflows float.
        return None
    if not math.isfinite(ts) or ts <= 0:
        return None
    if ts > now + _TIMESTAMP_FUTURE_SKEW_SECONDS:
        return None
    return ts


def _read_owner_marker(cand: Path, now: float | None = None):
    """(heartbeat, pid, state); state ok|corrupt|missing."""
    try:
        raw = (cand / OWNER_MARKER).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, None, "missing"
    except OSError:
        return None, None, "corrupt"
    try:
        marker = json.loads(raw)
        heartbeat = _valid_timestamp(
            marker.get("heartbeat"),
            time.time() if now is None else now)
        if heartbeat is None:
            return None, None, "corrupt"
        return heartbeat, marker.get("pid"), "ok"
    except (ValueError, TypeError, AttributeError):
        return None, None, "corrupt"


def _cleanup_marker_tmps(cand: Path, now: float) -> None:
    """Drop orphaned atomic-write temp files (crashed writers).

    Only files older than the retention: a younger one may be a
    live writer mid-replace, and deleting it would just lose one
    heartbeat -- still avoided.
    """
    try:
        tmps = list(cand.glob(_MARKER_TMP_PREFIX + "*"))
        tmps += list(cand.glob(OWNER_CORRUPT_SIDECAR + ".tmp-*"))
    except OSError:
        return
    for tmp in tmps:
        try:
            if now - tmp.stat().st_mtime > TEMP_RETENTION_SECONDS:
                tmp.unlink()
        except OSError:
            pass


def _record_first_seen(cand: Path, now: float, state: str):
    """First-discovery time for a corrupt/missing marker, or None.

    The sidecar is created with O_EXCL: when several instances
    discover the same dir at once, the first record wins and no
    instance overwrites or resets another's discovery time.
    An existing but unreadable/corrupt record is never rewritten
    (that would reset the retention clock); its own mtime is the
    discovery evidence. A failed write returns None and the
    caller keeps the dir -- never a fallback to directory mtime.
    """
    sidecar = cand / OWNER_CORRUPT_SIDECAR
    # N-01: O_EXCL creates the sidecar empty, then the winner
    # writes; a concurrent reader can see an empty or partial
    # file. That is a record being written, not a corrupt one:
    # while the sidecar is freshly modified, retry briefly so
    # the reader returns the recorded time instead of the mtime
    # fallback (which differs by milliseconds and flaked tests).
    # A genuinely corrupt record outlives the retry window and
    # still falls back to its mtime evidence below.
    for attempt in range(50):
        try:
            first_seen = _valid_timestamp(json.loads(
                sidecar.read_text(encoding="utf-8")).get("first_seen"),
                now)
        except FileNotFoundError:
            break  # not recorded yet: create it below
        except (OSError, ValueError, TypeError, AttributeError):
            try:
                mtime = sidecar.stat().st_mtime
            except OSError:
                return None
            if (attempt < 49
                    and abs(time.time() - mtime) < 2.0):
                time.sleep(0.004)
                continue
            return mtime if math.isfinite(mtime) and mtime > 0 else None
        if first_seen is not None:
            return first_seen
        # Invalid timestamp (NaN/Infinity/negative/far-future):
        # corrupt-record path -- keep the dir on sidecar-mtime
        # evidence, never reclaim on a non-finite comparison.
        try:
            mtime = sidecar.stat().st_mtime
        except OSError:
            return None
        return mtime if math.isfinite(mtime) and mtime > 0 else None
    try:
        fd = os.open(sidecar, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                     0o600)
    except FileExistsError:  # another instance recorded it first
        return _record_first_seen(cand, now, state)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"first_seen": now, "state": state}))
            fh.flush()
            os.fsync(fh.fileno())
    except OSError:
        return None  # record may be partial; kept, not reset
    print("rec2sop: keeping a temporary job directory with "
          f"a {state} owner marker; bounded recovery applies",
          file=sys.stderr)
    return now


def _corrupt_marker_reclaimable(cand: Path, now: float,
                                state: str) -> bool:
    """Bounded recovery for corrupt/missing markers (F-02).

    Corrupt and missing markers share one rule: the retention
    clock starts at first discovery (recorded in the sidecar),
    never at the directory's own age -- a markerless legacy dir
    discovered today is kept the full hard retention, exactly
    like a corrupt one. The dir is reclaimed only after that
    retention AND with no marker write within the normal
    retention (a live owner rewriting its marker, even
    corruptly, keeps the dir). Bounded, never indefinite.
    """
    first_seen = _record_first_seen(cand, now, state)
    if first_seen is None:
        return False  # cannot record: keep, retry next sweep
    if now - first_seen <= OWNER_HARD_RETENTION_SECONDS:
        return False
    try:
        marker_age = now - (cand / OWNER_MARKER).stat().st_mtime
    except OSError:
        marker_age = None  # missing: sidecar age is the evidence
    return marker_age is None or marker_age > TEMP_RETENTION_SECONDS


def cleanup_stale_temp_dirs(now: float | None = None,
                            root: Path | None = None) -> int:
    """Startup TTL sweep for SIGKILL/crash/power-loss leftovers.

    Deletes ``rec2sop-job-*`` leftovers per the R1 rules above:
    fresh heartbeat kept; stale heartbeat + dead pid swept; stale
    heartbeat + live pid kept only within the hard-retention grace
    (bounded, so PID reuse cannot retain a dir forever).
    """
    now = time.time() if now is None else now
    _retry_pending_removals()
    root = Path(root) if root is not None else Path(tempfile.gettempdir())
    with _jobs_lock:
        known = {Path(j["dir"]) for j in _jobs.values()}
    with _active_dirs_lock:
        known |= set(_active_dirs)
    removed = 0
    try:
        candidates = list(root.glob("rec2sop-job-*"))
    except OSError:
        return 0
    for cand in candidates:
        if cand in known or cand.is_symlink() or not cand.is_dir():
            continue
        _cleanup_marker_tmps(cand, now)
        heartbeat, pid, marker_state = _read_owner_marker(cand, now)
        if marker_state != "ok":
            # F-02: corrupt/missing marker != expired. Keep the
            # dir; reclaim only via the bounded recovery rule.
            if _corrupt_marker_reclaimable(cand, now, marker_state):
                if _remove_job_dir(cand):
                    removed += 1
            continue
        age = now - heartbeat
        if age <= TEMP_RETENTION_SECONDS:
            continue  # within retention, owner state irrelevant
        if age <= OWNER_HARD_RETENTION_SECONDS and _pid_alive(pid):
            continue  # live owner (or reused pid) within grace
        if _remove_job_dir(cand):  # W01: count only real removals
            removed += 1
    if removed:
        print(f"rec2sop: removed {removed} stale temporary job "
              f"director{'y' if removed == 1 else 'ies'}",
              file=sys.stderr)
    return removed


def _evict_jobs(now: float | None = None) -> None:
    """Drop expired / excess jobs and their temp dirs. Caller holds lock.

    W04: a job with an in-use lease (export in flight) is never
    evicted — its frames are being read outside the lock. It is
    reconsidered on the next sweep after the lease is released;
    the cap may be exceeded briefly rather than corrupting an
    export.
    """
    now = time.time() if now is None else now
    _retry_pending_removals()
    expired = [jid for jid, job in _jobs.items()
               if now - job.get("created", now) > JOB_TTL_SECONDS
               and not job.get("in_use")]
    for jid in expired:
        _remove_job_dir(_jobs.pop(jid)["dir"])
    while len(_jobs) > MAX_JOBS:
        candidates = [jid for jid, job in _jobs.items()
                      if not job.get("in_use")]
        if not candidates:
            break
        oldest = min(candidates,
                     key=lambda jid: _jobs[jid].get("created", 0))
        _remove_job_dir(_jobs.pop(oldest)["dir"])


def _evict_previews(now: float | None = None) -> None:
    """Same TTL/cap discipline as jobs. Caller holds _jobs_lock."""
    now = time.time() if now is None else now
    # A preview claimed by an in-flight confirm is never evicted:
    # its dir is being turned into a job right now.
    expired = [pid for pid, p in _previews.items()
               if not p.get("confirming")
               and now - p.get("created", now) > JOB_TTL_SECONDS]
    for pid in expired:
        _remove_job_dir(_previews.pop(pid)["dir"])
    while len(_previews) > MAX_JOBS:
        candidates = [pid for pid, p in _previews.items()
                      if not p.get("confirming")]
        if not candidates:
            break
        oldest = min(candidates,
                     key=lambda pid: _previews[pid].get("created", 0))
        _remove_job_dir(_previews.pop(oldest)["dir"])


def _job_payload(job_id: str, job: dict) -> dict:
    return {
        "job_id": job_id,
        "frames": [{"index": i + 1,
                    "timestamp": round(job["timestamps"][i], 2),
                    "url": f"/api/jobs/{job_id}/frames/{i + 1}.jpg"}
                   for i in range(len(job["frames"]))],
        "steps": job["steps"],
        "quality": job.get("quality"),
        "usage": job.get("usage", {}),
        "warnings": job.get("warnings", []),
        "pre_redaction": job.get("pre_redaction",
                                 {"boxes": [], "frames_masked": 0}),
        "text_redaction": job.get(
            "text_redaction",
            {"enabled": True, "findings": [], "total": 0}),
    }


def _demo_video() -> Path | None:
    """Bundled offline demo (wheel package-data), dev-tree fallback.

    The demo is a simulated recording shipped inside the package so
    ``pip install`` + zero key works from any directory. It is only
    ever run through the mock client; failure never falls back to a
    real provider call.
    """
    try:
        from importlib import resources
        cand = resources.files("rec2sop.assets").joinpath("demo.mp4")
        if cand.is_file():
            return Path(str(cand))
    except (ImportError, ModuleNotFoundError, TypeError):
        pass
    for cand in (Path.cwd() / "examples" / "demo.mp4",
                 Path(__file__).resolve().parent.parent / "examples" / "demo.mp4"):
        if cand.is_file():
            return cand
    return None


def _parse_pre_redact_params(qs) -> list[dict]:
    """Pre-send redaction from query params; ValueError on bad input.

    ``pre_redact=x,y,w,h`` (repeatable, ``;``-separated also accepted)
    and ``pre_redact_top=FRAC`` mirror the CLI ``--pre-redact`` /
    ``--pre-redact-top`` and reuse the same parser/validation, so the
    web path masks frames before OCR/model exactly like the CLI.
    Parsed *before* the upload body is read: a bad region fails fast
    with 400 instead of after a 300 MB upload (and never reaches the
    model)."""
    specs: list[str] = []
    for raw in qs.get("pre_redact", []):
        specs += [s.strip() for s in str(raw).split(";")]
    top_raw = qs.get("pre_redact_top", [None])[0]
    if top_raw not in (None, ""):
        try:
            top = float(top_raw)
        except (TypeError, ValueError):
            raise ValueError(
                "pre_redact_top must be a number") from None
        import math
        if not math.isfinite(top) or not 0.0 <= top <= 0.5:
            raise ValueError("pre_redact_top must be between 0 and 0.5")
        if top:
            specs.insert(0, f"0,0,1,{top}")
    return parse_pre_redact_boxes(specs, label="pre_redact")


def _create_job(video: Path, work: Path, filename: str, mock: bool,
                lang: str, pre_redact_boxes=None) -> dict:
    """Generate steps for an already-saved upload in ``work``.

    The caller streams the upload to disk first, so a 300 MB recording
    never sits in RAM. On failure the work dir is removed here.
    """
    ext = Path(filename).suffix.lower()
    if ext not in VIDEO_EXTS:
        _remove_job_dir(work)
        raise ValueError("unsupported file type (use mp4/mov/webm/"
                         "mkv/avi/m4v)")
    job_id = uuid.uuid4().hex[:16]
    try:
        if mock or _force_mock:
            client = MockVisionClient(lang=lang)
        else:
            client = VisionClient()
            if not client.has_credentials():
                raise ValueError("no API key on server; enable mock mode "
                                 "or set REC2SOP_API_KEY and restart")
        gen = _retry_cannot_read(
            lambda: generate_steps(
                video, work, client=client, lang=lang,
                pre_redact_boxes=pre_redact_boxes),
            filename, video.name)
    except Exception:
        _discard_state_for_dir(work)
        _remove_job_dir(work)
        raise
    return _store_job(job_id, work, gen, lang, source=filename)


def _source_name(filename: str) -> str:
    """Bare upload name for the export source line (B-01).

    Strip any directory part (both separators: a Windows client may
    send a backslash path to a POSIX server) and cap the length;
    the template additionally collapses whitespace/backticks.
    """
    name = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    return name.strip()[:255]


def _store_job(job_id: str, work: Path, gen: dict, lang: str,
               source: str = "") -> dict:
    _touch_owner(work)
    frames = gen["frames"]
    job = {"dir": work, "source": _source_name(source),
           "frames": [f.path for f in frames],
           "timestamps": [f.timestamp for f in frames],
           "steps": gen["steps"], "lang": lang,
           "quality": gen.get("quality"),
           "usage": gen["usage"], "warnings": gen["warnings"],
           "pre_redaction": gen.get("pre_redaction", {}),
           "text_redaction": gen.get("text_redaction", {}),
           "created": time.time()}
    with _jobs_lock:
        _jobs[job_id] = job
        _evict_jobs()
    return _job_payload(job_id, job)


def _preview_payload(preview_id: str, preview: dict) -> dict:
    prepared = preview["prepared"]
    cues = [{"start": round(c.start, 2), "end": round(c.end, 2),
             "text": c.text} for c in prepared["cues"]]
    ocr_texts = list(prepared.get("ocr_texts") or [])
    texts = [c["text"] for c in cues] + ocr_texts
    placeholders = sorted({m for t in texts
                           for m in re.findall(r"\[[a-z][a-z-]*\]", t)})
    return {
        "preview_id": preview_id,
        "state": "awaiting-confirm",
        "model_calls": 0,
        "mock": preview["mock"],
        "lang": preview["lang"],
        "frames": [{"index": i + 1,
                    "timestamp": round(f.timestamp, 2),
                    "url": f"/api/previews/{preview_id}/frames/"
                           f"{i + 1}.jpg"}
                   for i, f in enumerate(prepared["frames"])],
        "boxes": prepared.get("pre_redact_boxes") or [],
        "cues": cues,
        "ocr_texts": ocr_texts,
        "text_redaction": prepared.get("text_redaction",
                                       {"enabled": True,
                                        "findings": [], "total": 0}),
        # Residual sensitive shapes still visible in the masked
        # text (masked samples only) + the placeholders that mark
        # where values were removed, so hits are visible in place.
        "sensitive_findings": scan_sensitive_text(texts),
        "placeholders": placeholders,
        "warnings": prepared.get("warnings", []),
    }


def _create_preview(video: Path, work: Path, filename: str,
                    mock: bool, lang: str,
                    pre_redact_boxes=None) -> dict:
    """Extract + mask text, but do NOT call the model.

    The preview holds the exact frames/text that would be sent;
    confirm applies the user's edited boxes/text and only then
    generates. Cancel deletes the temp dir, model never called.
    """
    ext = Path(filename).suffix.lower()
    if ext not in VIDEO_EXTS:
        _remove_job_dir(work)
        raise ValueError("unsupported file type (use mp4/mov/webm/"
                         "mkv/avi/m4v)")
    if not (mock or _force_mock):
        # Fail before extraction, not after the user reviewed a
        # preview they cannot confirm.
        client = VisionClient()
        if not client.has_credentials():
            _remove_job_dir(work)
            raise ValueError("no API key on server; enable mock mode "
                             "or set REC2SOP_API_KEY and restart")
    preview_id = uuid.uuid4().hex[:16]
    try:
        prepared = _retry_cannot_read(
            lambda: prepare_send(
                video, work, lang=lang,
                pre_redact_boxes=pre_redact_boxes),
            filename, video.name)
    except Exception:
        _discard_state_for_dir(work)
        _remove_job_dir(work)
        raise
    _touch_owner(work)
    preview = {"dir": work, "prepared": prepared,
               "source": _source_name(filename),
               "mock": bool(mock or _force_mock), "lang": lang,
               "created": time.time()}
    with _jobs_lock:
        _previews[preview_id] = preview
        _evict_previews()
    return _preview_payload(preview_id, preview)


def _payload_boxes(payload) -> list[dict]:
    """Edited preview boxes; ValueError (400, no model call) if bad."""
    boxes = payload.get("boxes", [])
    if not isinstance(boxes, list) or len(boxes) > 20:
        raise ValueError("boxes must be a list of at most 20 "
                         "{x,y,w,h} regions")
    import math
    out = []
    for b in boxes:
        if not isinstance(b, dict) or not all(
                isinstance(b.get(k), (int, float))
                and not isinstance(b.get(k), bool)
                and math.isfinite(b[k]) for k in ("x", "y", "w", "h")):
            raise ValueError("boxes must be {x,y,w,h} numbers")
        x, y, w, h = (float(b[k]) for k in ("x", "y", "w", "h"))
        if not (0.0 <= x < 1.0 and 0.0 <= y < 1.0
                and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
            raise ValueError("box x,y must be in [0,1) and "
                             "w,h in (0,1]")
        out.append({"x": x, "y": y, "w": min(w, 1.0 - x),
                    "h": min(h, 1.0 - y)})
    return out


def _payload_texts(payload, key: str, expected: int):
    """Edited cue/OCR texts; None when the field is absent."""
    if key not in payload or payload[key] is None:
        return None
    texts = payload[key]
    if (not isinstance(texts, list) or len(texts) != expected
            or not all(isinstance(t, str) and len(t) <= 4000
                       for t in texts)):
        raise ValueError(f"{key} must be {expected} short strings")
    return texts


def _confirm_preview(preview_id: str, payload) -> dict:
    """Apply preview edits and generate; the first model call.

    Validation happens before the client is created, so a bad
    payload is a 400 with zero model calls and the preview stays
    alive for correction. The preview is then claimed atomically
    (``confirming`` under the lock) before generation: a second
    concurrent confirm gets 409 instead of a second job/model
    call, and cancel/expiry cannot delete the dir mid-generation.
    A generation failure releases the claim and keeps the preview
    (retry or cancel); success consumes it into a job.
    """
    if not isinstance(payload, dict):
        raise ValueError("JSON body must be an object")
    with _jobs_lock:
        _evict_previews()
        preview = _previews.get(preview_id)
    if not preview:
        raise LookupError("preview not found (expired or cancelled?)")
    prepared = preview["prepared"]
    boxes = _payload_boxes(payload)
    cue_texts = _payload_texts(payload, "cue_texts",
                               len(prepared["cues"]))
    ocr_texts = _payload_texts(
        payload, "ocr_texts", len(prepared.get("ocr_texts") or []))
    lang = preview["lang"]
    if preview["mock"]:
        client = MockVisionClient(lang=lang)
    else:
        client = VisionClient()
        if not client.has_credentials():
            raise ValueError("no API key on server; enable mock mode "
                             "or set REC2SOP_API_KEY and restart")
    with _jobs_lock:
        if _previews.get(preview_id) is not preview:
            raise LookupError(
                "preview not found (expired or cancelled?)")
        if preview.get("confirming"):
            raise PreviewConflict(
                "preview is already being confirmed")
        preview["confirming"] = True
    try:
        gen = generate_from_prepared(
            prepared, preview["dir"], client=client, lang=lang,
            pre_redact_boxes=boxes, cue_texts=cue_texts,
            ocr_texts=ocr_texts)
    except BaseException:
        with _jobs_lock:
            preview["confirming"] = False
        raise
    with _jobs_lock:
        _previews.pop(preview_id, None)
    return _store_job(uuid.uuid4().hex[:16], preview["dir"], gen, lang,
                      source=preview.get("source", ""))


def _save_upload(handler, filename: str) -> tuple[Path, Path] | None:
    """Stream the request body to a temp file; None if too large.

    Returns (video_path, work_dir). Chunked copy keeps memory flat
    regardless of upload size.
    """
    length = handler._content_length()
    if length is None:
        handler._error(400, "invalid Content-Length")
        return None
    if length > MAX_UPLOAD:
        handler._error(413, f"file too large (max {MAX_UPLOAD // 1024 // 1024} MB)")
        return None
    ext = Path(filename).suffix.lower()
    work = _new_job_dir()
    video = work / f"input{ext if ext in VIDEO_EXTS else '.mp4'}"
    remaining = length
    with video.open("wb") as fh:
        while remaining > 0:
            chunk = handler.rfile.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            fh.write(chunk)
            remaining -= len(chunk)
        fh.flush()
        # Windows: make the bytes durable/visible before ffprobe
        # opens the file in a child process (BUG-01).
        os.fsync(fh.fileno())
    if remaining == 0:
        try:
            remaining = length - video.stat().st_size
        except OSError:
            remaining = length
    if remaining > 0:
        # Client disconnected mid-upload: a truncated recording
        # would fail later with a confusing ffmpeg error (or worse,
        # silently generate steps from half a flow).
        _remove_job_dir(work)
        handler._error(400, "upload truncated (connection closed early)")
        return None
    return video, work


def _is_loopback_hostname(hostname: str | None) -> bool:
    """True for localhost / loopback IPs, parsed -- never string-prefix.

    ``localhost``, ``127.0.0.1`` (the whole 127.0.0.0/8) and ``::1``
    are equivalent; lookalikes (``localhost.evil.example``,
    ``0x7f000001``, ``127.1``) do not parse as loopback and fail.
    """
    if not hostname:
        return False
    host = hostname.strip().lower().rstrip(".")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _parse_host_header(value: str | None):
    """(hostname, port|None) or None when malformed/hostile.

    Rejects userinfo, fragments, paths, schemes, bad brackets and
    out-of-range ports instead of guessing.
    """
    if not value or value.strip() != value or any(
            c in value for c in " \t\r\n/@#?\\"):
        return None
    if "://" in value:
        return None
    try:
        parsed = urlparse("//" + value)
        hostname, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    if not hostname or parsed.username or parsed.password:
        return None
    return hostname.lower(), port


def _parse_origin(value: str | None):
    """(scheme, hostname, port) or None. Origin is scheme://host[:port]
    with no userinfo/path/query/fragment; anything else is rejected."""
    if not value or value.strip() != value:
        return None
    try:
        parsed = urlparse(value)
        hostname, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not hostname:
        return None
    if parsed.username or parsed.password or parsed.query \
            or parsed.fragment or parsed.path not in ("", "/"):
        return None
    if port is None:
        port = 443 if parsed.scheme == "https" else 80
    return parsed.scheme, hostname.lower(), port


def _rate_ok(bucket: str, client: str, limit: int,
             now: float | None = None) -> bool:
    now = time.time() if now is None else now
    with _rate_lock:
        hits = _rate_hits.setdefault((bucket, client), deque())
        while hits and now - hits[0] >= 60:
            hits.popleft()
        if len(hits) >= limit:
            return False
        hits.append(now)
        return True


def openapi_spec() -> dict:
    """Machine-readable API description (GET /api/openapi.json)."""
    job = {"type": "object", "properties": {
        "job_id": {"type": "string"}, "steps": {"type": "array"},
        "frames": {"type": "array"}, "quality": {"type": "object"},
        "warnings": {"type": "array"}}}
    from . import __version__
    return {"openapi": "3.1.0",
            "info": {"title": "rec2sop API", "version": __version__,
                     "description": "Local screen-recording -> SOP service. "
                                    "State-changing calls require header "
                                    "X-Rec2SOP-Request: 1 and a loopback "
                                    "Origin for this port (CSRF guard). "
                                    "Bearer token required when the server "
                                    "was started with --api-token."},
            "paths": {
                "/api/health": {"get": {"summary": "liveness + version"}},
                "/api/config": {"get": {"summary": "provider/model/langs, "
                                                   "never the key"}},
                "/api/jobs": {"post": {"summary": "upload recording "
                                        "(raw body, ?filename=&mock=&lang="
                                        "&pre_redact=x,y,w,h (repeatable)"
                                        "&pre_redact_top=FRAC; pre-send "
                                        "regions masked before OCR/model)",
                                        "responses": {"200": job}}},
                "/api/demo": {"post": {"summary": "zero-key demo job"}},
                "/api/preview": {"post": {
                    "summary": "upload -> pre-send preview (frames + "
                               "masked subtitle/OCR text + boxes); "
                               "no model call yet"}},
                "/api/demo/preview": {"post": {
                    "summary": "zero-key demo pre-send preview"}},
                "/api/previews/{id}": {
                    "get": {"summary": "fetch pre-send preview"},
                    "delete": {"summary": "cancel preview; temp files "
                                          "removed, model_calls=0"}},
                "/api/previews/{id}/confirm": {"post": {
                    "summary": "confirm edited {boxes, cue_texts, "
                               "ocr_texts}; first model call, "
                               "returns job"}},
                "/api/previews/{id}/frames/{n}.jpg": {"get": {
                    "summary": "preview keyframe image (original; "
                               "boxes are overlays until confirm)"}},
                "/api/jobs/{id}": {
                    "get": {"summary": "fetch job (steps/frames/quality)"},
                    "delete": {"summary": "delete job + temp files"}},
                "/api/jobs/{id}/quality": {"post": {
                    "summary": "re-score edited steps {steps:[...]}"}},
                "/api/jobs/{id}/export": {"post": {
                    "summary": "export {format: md|html|pdf, steps, "
                               "title, lang, template, annotate}"}},
                "/api/jobs/{id}/frames/{n}.jpg": {"get": {
                    "summary": "keyframe image"}}},
            "components": {"securitySchemes": {"bearer": {
                "type": "http", "scheme": "bearer"}}},
            "security": [{"bearer": []}]}


class Handler(BaseHTTPRequestHandler):
    # Idle-connection timeout: a client that trickles (or never
    # finishes) an upload must not pin a thread forever.
    timeout = REQUEST_TIMEOUT_SECONDS
    server_version = "rec2sop"

    def log_message(self, fmt, *args):  # keep terminal quiet
        pass

    # -- helpers ------------------------------------------------------
    def _send(self, code: int, body: bytes, ctype: str,
              extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        if _cors_origin == "*":
            # Readable cross-origin, but sensitive calls still need
            # the CSRF header + loopback/exact Origin (see _csrf_ok):
            # '*' alone never authorizes spending the owner's quota.
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods",
                             "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers",
                             "Authorization, Content-Type, X-API-Key, "
                             + CSRF_HEADER)
        elif _cors_origin and \
                self.headers.get("Origin") == _cors_origin:
            self.send_header("Access-Control-Allow-Origin", _cors_origin)
            self.send_header("Access-Control-Allow-Methods",
                             "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers",
                             "Authorization, Content-Type, X-API-Key, "
                             + CSRF_HEADER)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: dict):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(),
                   "application/json; charset=utf-8")

    def _error(self, code: int, msg: str):
        # Scrubbed centrally: no absolute paths, media filenames or
        # recording content in any error response.
        self._json(code, {"error": _humanize_error(msg)})

    def _content_length(self) -> int | None:
        raw = self.headers.get("Content-Length")
        if raw is None:
            return 0
        try:
            length = int(raw)
        except ValueError:
            return None
        return length if length >= 0 else None

    def _authorized(self, parsed) -> bool:
        if not _api_token:
            return True
        auth = self.headers.get("Authorization", "")
        given = auth[7:] if auth.startswith("Bearer ") \
            else self.headers.get("X-API-Key", "")
        if not given and re.fullmatch(
                r"/api/(jobs|previews)/[0-9a-f]+/frames/\d+\.jpg",
                parsed.path):
            # <img> tags cannot send headers; query token is accepted
            # for frame images only (URLs leak into history/logs, so
            # it must not unlock the rest of the API).
            given = parse_qs(parsed.query).get("token", [""])[0]
        # encode: compare_digest(str, str) raises on non-ASCII,
        # so a token with e.g. an umlaut crashed the handler.
        return hmac.compare_digest(given.encode(),
                                   _api_token.encode())

    def _server_port(self) -> int:
        return self.server.server_address[1]

    def _host_ok(self) -> bool:
        """DNS-rebinding guard for loopback binds.

        A malicious page can resolve its own hostname to 127.0.0.1
        and POST to this server (spending the owner's API budget)
        even though CORS blocks reading responses. When bound to
        loopback, only a parsed loopback Host for this port is
        legitimate -- localhost / 127.0.0.1 / [::1] behave alike.
        """
        if not _is_loopback_hostname(_bind_host):
            return True
        parsed = _parse_host_header(self.headers.get("Host"))
        if parsed is None:
            return False
        hostname, port = parsed
        return _is_loopback_hostname(hostname) and \
            port in (None, self._server_port())

    def _origin_ok(self) -> tuple[bool, str]:
        origin = self.headers.get("Origin")
        if origin is None:
            return False, "missing-origin"
        if _cors_origin and _cors_origin != "*" \
                and origin == _cors_origin:
            return True, "configured-origin"  # e.g. the extension
        parsed = _parse_origin(origin)
        if parsed is None:
            return False, "malformed-origin"
        scheme, hostname, port = parsed
        # This server speaks plain http on one port: another scheme
        # or another local port is a different origin, not the UI.
        if scheme != "http" or port != self._server_port():
            return False, "origin-port-or-scheme"
        if not _is_loopback_hostname(hostname):
            return False, "cross-site-origin"
        return True, "loopback-origin"

    def _csrf_ok(self, parsed) -> bool:
        """All POST/DELETE /api/*: custom header + Origin + fetch
        metadata. A cross-site form / no-cors fetch can set none of
        these, so it is rejected before any job or model call."""
        reason = None
        if self.headers.get(CSRF_HEADER) != CSRF_HEADER_VALUE:
            reason = "missing-csrf-header"
        else:
            ok, why = self._origin_ok()
            if not ok:
                reason = why
            elif why == "loopback-origin":
                site = self.headers.get("Sec-Fetch-Site")
                if site is not None and site not in ("same-origin",
                                                     "none"):
                    reason = "sec-fetch-site"
        if reason is None:
            return True
        _csrf_rejections.append(
            {"path": parsed.path, "reason": reason, "at": time.time()})
        print(f"rec2sop: rejected cross-site request to "
              f"{parsed.path} ({reason})", file=sys.stderr)
        self._error(403, "cross-site request rejected (CSRF guard: "
                         f"send {CSRF_HEADER}: {CSRF_HEADER_VALUE} "
                         "from the local UI origin)")
        return False

    def _guard(self, parsed, method: str = "GET") -> bool:
        """True if the request may proceed; sends 401/403/429 else."""
        if not self._host_ok():
            self._error(403, "host not allowed (DNS-rebinding guard)")
            return False
        if parsed.path == "/api/health" or \
                not parsed.path.startswith("/api/"):
            return True
        sensitive = method in ("POST", "DELETE")
        if sensitive and not self._csrf_ok(parsed):
            return False
        if not self._authorized(parsed):
            client = self.client_address[0] if self.client_address \
                else "unknown"
            if not _rate_ok("auth-fail", client,
                            RATE_AUTH_FAIL_PER_MIN):
                self._error(429, "too many failed token attempts; "
                                 "retry in a minute")
                return False
            self._error(401, "missing or wrong API token "
                             "(Authorization: Bearer <token>)")
            return False
        if sensitive:
            creation = method == "POST" and (
                parsed.path in ("/api/jobs", "/api/demo",
                                "/api/preview", "/api/demo/preview")
                or re.fullmatch(r"/api/previews/[0-9a-f]+/confirm",
                                parsed.path))
            bucket = "creation" if creation else "sensitive"
            limit = RATE_CREATION_PER_MIN if creation \
                else RATE_SENSITIVE_PER_MIN
            client = self.client_address[0] if self.client_address \
                else "unknown"
            if not _rate_ok(bucket, client, limit):
                self._error(429, f"rate limit exceeded "
                                 f"({limit}/min for {bucket} calls); "
                                 "retry in a minute")
                return False
        return True

    def do_OPTIONS(self):
        if not self._host_ok():
            return self._error(403, "host not allowed")
        origin = self.headers.get("Origin")
        if origin is not None:
            ok, _ = self._origin_ok()
            if not ok and _cors_origin != "*":
                return self._error(403, "origin not allowed")
        self._send(204, b"", "text/plain")

    def _read_body(self) -> bytes | None:
        """JSON request body (export/quality), capped well below the
        upload limit so a huge payload cannot exhaust memory."""
        length = self._content_length()
        if length is None:
            self._error(400, "invalid Content-Length")
            return None
        if length > MAX_JSON_BODY:
            # Drain (bounded, flat memory) so the client finishes its
            # send and actually sees the 413 instead of a broken pipe.
            remaining = min(length, MAX_UPLOAD)
            while remaining > 0:
                chunk = self.rfile.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
            self._error(413, f"body too large (max "
                             f"{MAX_JSON_BODY // 1024 // 1024} MB)")
            return None
        return self.rfile.read(length) if length else b""

    def _payload_steps(self, payload, job) -> list | None:
        """Validate client-supplied steps; None (400 sent) if invalid."""
        if not isinstance(payload, dict):
            self._error(400, "JSON body must be an object")
            return None
        # Missing steps = use the job's; explicit [] is a client bug,
        # not a silent fallback to generated steps.
        steps = payload["steps"] if "steps" in payload else job["steps"]
        if (not isinstance(steps, list) or not steps
                or len(steps) > MAX_STEPS
                or not all(isinstance(s, dict) for s in steps)):
            self._error(400, f"steps must be a list of 1-{MAX_STEPS} objects")
            return None
        import math
        for s in steps:
            for field in ("title", "detail"):
                if field in s and (not isinstance(s[field], str)
                                   or len(s[field]) > 20000):
                    self._error(400, f"step {field} must be a short string")
                    return None
            fi = s.get("frame_index", 1)
            if isinstance(fi, bool) or not isinstance(fi, (int, float)) \
                    or not math.isfinite(fi):
                self._error(400, "step frame_index must be a number")
                return None
            ts = s.get("timestamp")
            if ts is not None and (isinstance(ts, bool)
                                   or not isinstance(ts, (int, float))
                                   or not math.isfinite(ts)):
                self._error(400, "step timestamp must be a number")
                return None
            click = s.get("click")
            if click is not None and not (
                    isinstance(click, dict)
                    and all(isinstance(click.get(k), (int, float))
                            and not isinstance(click.get(k), bool)
                            and math.isfinite(click[k])
                            for k in ("x", "y"))):
                self._error(400, "step click must be {x, y} numbers or null")
                return None
            boxes = s.get("redactions")
            if boxes is not None and not (
                    isinstance(boxes, list) and len(boxes) <= 50
                    and all(isinstance(b, dict) and all(
                        isinstance(b.get(k), (int, float))
                        and not isinstance(b.get(k), bool)
                        and math.isfinite(b[k])
                        for k in ("x", "y", "w", "h")) for b in boxes)):
                self._error(400, "step redactions must be <=50 {x,y,w,h} boxes")
                return None
        return steps

    # -- routes -------------------------------------------------------
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if not self._guard(parsed):
            return
        if path == "/":
            self._send(200, INDEX_HTML.encode(), "text/html; charset=utf-8",
                       {"Content-Security-Policy":
                        "default-src 'self'; img-src 'self' data: blob:; "
                        "style-src 'unsafe-inline'; "
                        "script-src 'unsafe-inline'; connect-src 'self'; "
                        "frame-ancestors 'none'; base-uri 'none'"})
        elif path == "/favicon.ico":
            # Browsers ask on every load; a 404 here is console
            # noise that looks like a broken page (WKBD BUG-09).
            self._send(204, b"", "image/x-icon")
        elif path == "/api/health":
            from . import __version__
            self._json(200, {"ok": True, "version": __version__,
                             "auth_required": bool(_api_token)})
        elif path == "/api/openapi.json":
            self._json(200, openapi_spec())
        elif path == "/api/config":
            try:
                client = VisionClient()
            except ValueError as e:
                return self._error(500, f"server misconfigured: {e}")
            from . import __version__
            self._json(200, {
                "version": __version__,
                "has_key": client.has_credentials(),
                "provider": client.provider,
                "model": client.model,
                "langs": list(LANGS),
                "force_mock": _force_mock,
                "auth_required": bool(_api_token),
                "demo": _demo_video() is not None,
            })
        elif m := re.fullmatch(r"/api/jobs/([0-9a-f]+)", path):
            with _jobs_lock:
                _evict_jobs()
                job = _jobs.get(m.group(1))
            if not job:
                return self._error(404, "job not found (server restarted?)")
            _touch_owner(job["dir"])  # keep active-owner heartbeat fresh
            self._json(200, _job_payload(m.group(1), job))
        elif m := re.fullmatch(r"/api/jobs/([0-9a-f]+)/frames/(\d+)\.jpg", path):
            with _jobs_lock:
                job = _jobs.get(m.group(1))
            n = int(m.group(2))
            if not job or not (1 <= n <= len(job["frames"])):
                return self._error(404, "frame not found")
            try:
                data = job["frames"][n - 1].read_bytes()
            except OSError:
                return self._error(404, "frame not found (job expired?)")
            self._send(200, data, "image/jpeg")
        elif m := re.fullmatch(r"/api/previews/([0-9a-f]+)", path):
            with _jobs_lock:
                _evict_previews()
                preview = _previews.get(m.group(1))
            if not preview:
                return self._error(
                    404, "preview not found (expired or cancelled?)")
            _touch_owner(preview["dir"])
            self._json(200, _preview_payload(m.group(1), preview))
        elif m := re.fullmatch(
                r"/api/previews/([0-9a-f]+)/frames/(\d+)\.jpg", path):
            with _jobs_lock:
                preview = _previews.get(m.group(1))
            n = int(m.group(2))
            frames = preview["prepared"]["frames"] if preview else []
            if not preview or not (1 <= n <= len(frames)):
                return self._error(404, "frame not found")
            try:
                data = frames[n - 1].path.read_bytes()
            except OSError:
                return self._error(404,
                                   "frame not found (preview expired?)")
            self._send(200, data, "image/jpeg")
        else:
            self._error(404, "not found")

    def do_DELETE(self):
        if not self._guard(urlparse(self.path), "DELETE"):
            return
        path = urlparse(self.path).path
        if m := re.fullmatch(r"/api/previews/([0-9a-f]+)", path):
            # Cancel a pre-send preview: temp dir (recording +
            # frames) removed, model was never called.
            with _jobs_lock:
                current = _previews.get(m.group(1))
                if current is not None and current.get("confirming"):
                    return self._error(
                        409, "preview is being confirmed; "
                             "it can no longer be cancelled")
                preview = _previews.pop(m.group(1), None)
            if not preview:
                return self._error(
                    404, "preview not found (expired or cancelled?)")
            if not _remove_job_dir(preview["dir"]):
                # W01: unregistered, but files remain — say so.
                return self._json(500, {
                    "cancelled": m.group(1), "model_calls": 0,
                    "files_removed": False,
                    "error": "preview cancelled but its temporary "
                             "files could not be removed yet; "
                             "cleanup will retry"})
            return self._json(200, {"cancelled": m.group(1),
                                    "model_calls": 0,
                                    "files_removed": True})
        m = re.fullmatch(r"/api/jobs/([0-9a-f]+)", path)
        if not m:
            return self._error(404, "not found")
        with _jobs_lock:
            job = _jobs.get(m.group(1))
            if job and job.get("in_use"):
                return self._error(
                    409, "job is in use (export in flight); "
                         "retry after it finishes")
            job = _jobs.pop(m.group(1), None)
        if not job:
            return self._error(404, "job not found")
        if not _remove_job_dir(job["dir"]):
            return self._json(500, {
                "deleted": m.group(1), "files_removed": False,
                "error": "job unregistered but its temporary files "
                         "could not be removed yet; cleanup will "
                         "retry"})
        self._json(200, {"deleted": m.group(1),
                         "files_removed": True})

    def do_POST(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        path = parsed.path
        if not self._guard(parsed, "POST"):
            return
        creation = path in ("/api/jobs", "/api/demo", "/api/preview",
                            "/api/demo/preview") or bool(re.fullmatch(
                                r"/api/previews/[0-9a-f]+/confirm", path))
        acquired = creation and _creation_semaphore.acquire(
            blocking=False)
        if creation and not acquired:
            return self._error(
                429, f"too many concurrent creations "
                     f"(max {MAX_CONCURRENT_CREATIONS}); retry shortly")
        try:
            if path == "/api/jobs":
                filename = qs.get("filename", ["recording.mp4"])[0]
                if Path(filename).suffix.lower() not in VIDEO_EXTS:
                    # drain nothing: reject before reading the body
                    return self._error(
                        400, "unsupported file type (use mp4/mov/"
                             "webm/mkv/avi/m4v)")
                # Validate pre-send regions before reading the body:
                # bad params are a 400 up front, never a model call.
                pre_redact_boxes = _parse_pre_redact_params(qs)
                if not self._content_length():
                    return self._error(400, "empty upload")
                saved = _save_upload(self, filename)
                if saved is None:
                    return
                video, work = saved
                mock = qs.get("mock", ["0"])[0] == "1"
                lang = normalize_lang(qs.get("lang", ["zh"])[0])
                self._json(200, _create_job(
                    video, work, filename, mock, lang,
                    pre_redact_boxes=pre_redact_boxes))
            elif path == "/api/demo":
                # Offline demo only: mock client, bundled simulated
                # recording. Missing/corrupt demo is an explicit
                # error -- never a silent real-provider call.
                demo = _demo_video()
                if demo is None:
                    return self._error(
                        404, "offline demo unavailable in this "
                             "install; no model call was made")
                lang = qs.get("lang", ["zh"])[0]
                pre_redact_boxes = _parse_pre_redact_params(qs)
                work = _new_job_dir()
                video = work / "input.mp4"
                try:
                    shutil.copy(demo, video)
                except OSError:
                    _remove_job_dir(work)
                    return self._error(
                        500, "offline demo unavailable; "
                             "no model call was made")
                self._json(200, _create_job(
                    video, work, "demo.mp4", mock=True,
                    lang=normalize_lang(lang),
                    pre_redact_boxes=pre_redact_boxes))
            elif path == "/api/preview":
                # Pre-send preview: extract + mask text only. The
                # model is called solely by .../confirm; cancelling
                # (DELETE) proves zero model calls.
                filename = qs.get("filename", ["recording.mp4"])[0]
                if Path(filename).suffix.lower() not in VIDEO_EXTS:
                    return self._error(
                        400, "unsupported file type (use mp4/mov/"
                             "webm/mkv/avi/m4v)")
                pre_redact_boxes = _parse_pre_redact_params(qs)
                if not self._content_length():
                    return self._error(400, "empty upload")
                saved = _save_upload(self, filename)
                if saved is None:
                    return
                video, work = saved
                mock = qs.get("mock", ["0"])[0] == "1"
                lang = normalize_lang(qs.get("lang", ["zh"])[0])
                self._json(200, _create_preview(
                    video, work, filename, mock, lang,
                    pre_redact_boxes=pre_redact_boxes))
            elif path == "/api/demo/preview":
                demo = _demo_video()
                if demo is None:
                    return self._error(
                        404, "offline demo unavailable in this "
                             "install; no model call was made")
                lang = qs.get("lang", ["zh"])[0]
                pre_redact_boxes = _parse_pre_redact_params(qs)
                work = _new_job_dir()
                video = work / "input.mp4"
                try:
                    shutil.copy(demo, video)
                except OSError:
                    _remove_job_dir(work)
                    return self._error(
                        500, "offline demo unavailable; "
                             "no model call was made")
                self._json(200, _create_preview(
                    video, work, "demo.mp4", mock=True,
                    lang=normalize_lang(lang),
                    pre_redact_boxes=pre_redact_boxes))
            elif m := re.fullmatch(
                    r"/api/previews/([0-9a-f]+)/confirm", path):
                body = self._read_body()
                if body is None:
                    return
                try:
                    payload = json.loads(body or b"{}")
                except ValueError:
                    return self._error(400, "invalid JSON body")
                try:
                    result = _confirm_preview(m.group(1), payload)
                except PreviewConflict as e:
                    return self._error(409, str(e))
                except LookupError as e:
                    return self._error(404, str(e))
                self._json(200, result)
            elif m := re.fullmatch(r"/api/jobs/([0-9a-f]+)/quality", path):
                body = self._read_body()
                if body is None:
                    return
                with _jobs_lock:
                    job = _jobs.get(m.group(1))
                if not job:
                    return self._error(404, "job not found (server restarted?)")
                payload = json.loads(body or b"{}")
                steps = self._payload_steps(payload, job)
                if steps is None:
                    return
                from .quality import evaluate_quality
                self._json(200, evaluate_quality(
                    steps, frame_count=len(job["frames"]),
                    frame_timestamps=job["timestamps"]))
            elif m := re.fullmatch(r"/api/jobs/([0-9a-f]+)/export", path):
                body = self._read_body()
                if body is None:
                    return
                with _jobs_lock:
                    job = _jobs.get(m.group(1))
                    if job:
                        # W04 lease: eviction/deletion skip this
                        # job until do_POST's finally releases it;
                        # the exporter reads frame files lock-free.
                        job["in_use"] = job.get("in_use", 0) + 1
                        self._leased_job = job
                        _touch_owner(job["dir"])  # R1 export lease
                if not job:
                    return self._error(404, "job not found (server restarted?)")
                payload = json.loads(body or b"{}")
                if not isinstance(payload, dict):
                    return self._error(400, "JSON body must be an object")
                fmt = payload.get("format", "md")
                if fmt not in EXPORTERS:
                    return self._error(
                        400, "unknown format (use md, html or pdf; "
                             "md downloads as a zip)")
                steps = self._payload_steps(payload, job)
                if steps is None:
                    return
                # Built-in templates only over HTTP: the CLI accepts a
                # template *file path*, which here would let a caller
                # read arbitrary local files into the export.
                from .templates import BUILTIN_TEMPLATES
                template = payload.get("template") or None
                if template is not None and template not in BUILTIN_TEMPLATES:
                    return self._error(400, "template must be one of: "
                                       + ", ".join(BUILTIN_TEMPLATES))
                title = payload.get("title")
                if title is not None and (not isinstance(title, str)
                                          or len(title) > 500):
                    return self._error(
                        400, "title must be a string of <=500 chars")
                annotate = payload.get("annotate", True)
                if not isinstance(annotate, bool):
                    return self._error(400, "annotate must be a boolean")
                exporter, ctype, fname = EXPORTERS[fmt]
                # B-01: md renders a source-video line; html/pdf
                # exporters take no source argument.
                extra = ({"template": template,
                          "source": job.get("source", "")}
                         if fmt == "md" else {})
                data = exporter(job["frames"], steps,
                                title=title or None,
                                lang=normalize_lang(
                                    payload.get("lang", job["lang"])),
                                annotate=annotate, **extra)
                self._send(200, data, ctype,
                           {"Content-Disposition": f'attachment; filename="{fname}"'})
            else:
                self._error(404, "not found")
        except (ValueError, RuntimeError) as e:
            # includes json.JSONDecodeError (a ValueError): malformed
            # client JSON is a 400, never a 500 traceback shape.
            # _error scrubs paths/filenames from the message.
            self._error(400, str(e))
        except Exception:  # generic: internals stay server-side
            self._error(500, "internal error; the request was not "
                             "completed")
        finally:
            leased = getattr(self, "_leased_job", None)
            if leased is not None:
                with _jobs_lock:
                    leased["in_use"] = max(
                        0, leased.get("in_use", 1) - 1)
                self._leased_job = None
            if acquired:
                # Release exactly what this request acquired: a
                # failed creation must never drain (or over-fill)
                # the shared semaphore for later requests.
                _creation_semaphore.release()


class _Terminated(Exception):
    """SIGTERM received: unwind serve() so finally-cleanup runs."""


def _make_server(host: str, port: int) -> ThreadingHTTPServer:
    cls = ThreadingHTTPServer
    if ":" in host:  # IPv6 literal, e.g. ::1
        cls = type("ThreadingHTTPServerV6", (ThreadingHTTPServer,),
                   {"address_family": socket.AF_INET6})
    httpd = cls((host, port), Handler)
    httpd.daemon_threads = True  # stuck clients don't block exit
    return httpd


def _non_loopback_warning(host: str) -> str:
    return (f"warning: binding {host} beyond localhost over plain "
            f"HTTP -- traffic (including your API token and "
            f"recordings) is not encrypted and anyone on the network "
            f"can try to reach this server. Prefer 127.0.0.1, or put "
            f"it behind a TLS reverse proxy / VPN.")


def serve(host: str = "127.0.0.1", port: int = 8765,
          force_mock: bool = False, api_token: str | None = None,
          cors_origin: str | None = None,
          open_browser: bool = False) -> int:
    global _force_mock, _api_token, _cors_origin, _bind_host
    token = api_token or os.environ.get('REC2SOP_SERVE_TOKEN')
    if not _is_loopback_hostname(host) and not token:
        # Fail closed: a non-loopback bind without a token would let
        # the whole network spend the owner's vision budget.
        print("error: refusing to bind beyond localhost without "
              "--api-token (or REC2SOP_SERVE_TOKEN); set a token or "
              "bind 127.0.0.1", file=sys.stderr)
        return 2
    if not _is_loopback_hostname(host) and token \
            and len(token) < MIN_API_TOKEN_LENGTH:
        print(f"error: --api-token is too short for a non-loopback "
              f"bind (minimum {MIN_API_TOKEN_LENGTH} characters); "
              f"use a long random token or bind 127.0.0.1",
              file=sys.stderr)
        return 2
    _bind_host = host
    _force_mock = force_mock
    _api_token = api_token or os.environ.get("REC2SOP_SERVE_TOKEN") or None
    _cors_origin = cors_origin or os.environ.get("REC2SOP_CORS_ORIGIN")
    if not _is_loopback_hostname(host):
        print(_non_loopback_warning(host), file=sys.stderr)
    try:
        probe = VisionClient()
    except ValueError as e:
        print(f"error: {scrub_error_text(e)}", file=sys.stderr)
        return 2
    # SIGKILL/crash/power-loss leftovers from previous runs.
    cleanup_stale_temp_dirs()
    try:
        httpd = _make_server(host, port)
    except OSError as e:
        print(f"error: cannot bind {host}:{port}: "
              f"{scrub_error_text(e)}", file=sys.stderr)
        return 2
    mode = "mock (zero-key)" if force_mock else (
        "BYOK" if probe.has_credentials() else "no key -> mock in UI")
    auth = "token auth on" if _api_token else "no auth (local only!)"
    shown = f"[{host}]" if ":" in host else host
    print(f"rec2sop web UI: http://{shown}:{httpd.server_address[1]}  "
          f"[{mode}; {auth}]  Ctrl+C to stop", flush=True)
    if _cors_origin == "*":
        print("warning: --cors-origin '*' makes responses readable "
              "cross-origin; state-changing calls still require the "
              "CSRF header and a loopback or exact configured Origin. "
              "Prefer the extension's exact origin, and set "
              "--api-token", file=sys.stderr)
    if open_browser:
        import webbrowser
        webbrowser.open(f"http://{shown}:{httpd.server_address[1]}")
    _start_heartbeat()
    atexit.register(cleanup_all_jobs)
    old_handlers = {}
    if threading.current_thread() is threading.main_thread():
        def _on_sigint(signum, frame):
            raise KeyboardInterrupt
        def _on_sigterm(signum, frame):
            raise _Terminated
        for sig, handler in ((signal.SIGINT, _on_sigint),
                             (signal.SIGTERM, _on_sigterm)):
            try:
                old_handlers[sig] = signal.signal(sig, handler)
            except (ValueError, OSError, AttributeError):
                pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    except _Terminated:
        print("\nbye (SIGTERM)")
    finally:
        # Normal, exception, SIGINT and SIGTERM exits all land here:
        # no job temp dir (with the user's recording) survives us.
        _heartbeat_stop.set()
        cleanup_all_jobs()
        httpd.server_close()
        atexit.unregister(cleanup_all_jobs)
        for sig, handler in old_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
    return 0


INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Crect width='16' height='16' rx='3' fill='%232563eb'/%3E%3Cpath d='M5 4h6M5 8h6M5 12h4' stroke='white' stroke-width='1.6' stroke-linecap='round'/%3E%3C/svg%3E">
<title>rec2sop — 录屏转 SOP</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1a1a1a;--muted:#667;--line:#e2e4e9;
--accent:#2563eb;--accent-ink:#fff;--danger:#dc2626}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font-family:system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:920px;margin:0 auto;padding:28px 18px 80px}
h1{font-size:26px;margin:0 0 4px}
.sub{color:var(--muted);margin:0 0 22px}
#drop{border:2px dashed #b9c2d0;border-radius:14px;background:var(--card);
padding:44px 20px;text-align:center;cursor:pointer;transition:.15s}
#drop.over{border-color:var(--accent);background:#eff4ff}
#drop b{font-size:17px}
#drop p{color:var(--muted);margin:8px 0 0}
.opts{display:flex;gap:18px;flex-wrap:wrap;align-items:center;margin:16px 2px}
.opts label{display:flex;gap:6px;align-items:center;cursor:pointer}
select,input[type=text],input[type=number]{padding:8px 10px;border:1px solid var(--line);
border-radius:8px;font:inherit;background:#fff}
button{font:inherit;border:1px solid var(--line);background:#fff;border-radius:8px;
padding:8px 14px;cursor:pointer}
button:hover{border-color:#b9c2d0}
button.primary{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
button:disabled{opacity:.5;cursor:default}
#status{margin:14px 2px;color:var(--muted);min-height:1.4em}
#status.err{color:var(--danger)}
.toolbar{display:none;gap:10px;flex-wrap:wrap;align-items:center;margin:22px 0 14px}
.toolbar label{display:inline-flex;gap:6px;align-items:center;white-space:nowrap}
.toolbar input[type=text]{flex:1 1 200px;min-width:160px;font-size:16px;font-weight:600}
.toolbar input[type=checkbox],.toolbar input[type=radio]{flex:none;width:auto;min-width:0}
.human-badge{white-space:nowrap;font-size:12px;border-radius:99px;padding:2px 9px;
border:1px solid #93c5fd;background:#dbeafe}
.human-badge.off{background:#f3f4f6;border-color:#d1d5db;color:var(--muted)}
.status-reason{color:var(--muted);font-size:13px;margin:-4px 0 10px}
#qualitybadge{flex-basis:100%}
@media (max-width:640px){
.wrap{padding:18px 10px 60px}
.opts{gap:10px}
.opts label{flex-wrap:wrap;white-space:normal}
.toolbar label{white-space:normal}
.toolbar input[type=text]{flex-basis:100%;min-width:0}
.step{padding:12px}
.step-head{flex-wrap:wrap}
.step-head input{flex:1 1 140px;min-width:0}
.step-foot{gap:8px}
button{padding:8px 10px}
}
.step{background:var(--card);border:1px solid var(--line);border-radius:14px;
padding:16px;margin:0 0 16px}
.step-head{display:flex;gap:10px;align-items:center;margin-bottom:10px}
.step-head .no{font-weight:700;color:var(--accent);white-space:nowrap}
.step-head input{flex:1;font-weight:600}
.step-head button{padding:5px 10px}
.status-badge{white-space:nowrap;font-size:12px;border-radius:99px;
padding:2px 9px;border:1px solid var(--border,#ccc)}
.status-verified{background:#dcfce7;border-color:#22c55e}
.status-pending{background:#fef3c7;border-color:#f59e0b}
.status-conflict{background:#fee2e2;border-color:#ef4444}
.status-unsupported{background:#e5e7eb;border-color:#6b7280}
.shot{position:relative;line-height:0;border:1px solid var(--line);
border-radius:10px;overflow:hidden;background:#000}
.shot img{width:100%;display:block;user-select:none;-webkit-user-drag:none}
.shot.redact{cursor:crosshair}
.box{position:absolute;border:2px solid var(--danger);background:rgba(220,38,38,.28);
border-radius:3px}
.box span{position:absolute;top:-11px;right:-11px;width:20px;height:20px;
background:var(--danger);color:#fff;border-radius:50%;font-size:13px;
line-height:20px;text-align:center;cursor:pointer}
.drawing{position:absolute;border:2px dashed var(--danger);
background:rgba(220,38,38,.18);pointer-events:none}
textarea{width:100%;margin-top:12px;padding:10px;border:1px solid var(--line);
border-radius:8px;font:inherit;line-height:1.6;resize:vertical;min-height:64px}
.step-foot{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:10px;
color:var(--muted);font-size:14px}
.hint{color:var(--muted);font-size:13px}
.shot.clickmode{cursor:crosshair}
.marker{position:absolute;width:44px;height:44px;margin:-22px 0 0 -22px;
border:3px solid var(--danger);border-radius:50%;pointer-events:none;
box-shadow:0 0 0 2px #fff inset,0 0 0 2px #fff}
.marker::after{content:"";position:absolute;left:50%;top:50%;width:7px;height:7px;
margin:-3.5px 0 0 -3.5px;background:var(--danger);border-radius:50%}
.marker b{position:absolute;top:-14px;right:-14px;width:22px;height:22px;
background:var(--danger);color:#fff;border:2px solid #fff;border-radius:50%;
font-size:13px;line-height:19px;text-align:center}
#progress{display:none;height:8px;background:var(--line);border-radius:99px;
overflow:hidden;margin:10px 2px}
#progress i{display:block;height:100%;width:0;background:var(--accent);
transition:width .15s}
#preview{display:none;background:var(--card);border:2px solid var(--accent);
border-radius:14px;padding:16px;margin:18px 0}
#preview h2{margin:0 0 6px;font-size:19px}
.pv-thumbs{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0}
.pv-thumbs img{width:84px;border:2px solid var(--line);border-radius:6px;cursor:pointer}
.pv-thumbs img.on{border-color:var(--accent)}
.pv-shot{position:relative;line-height:0;border:1px solid var(--line);
border-radius:10px;overflow:hidden;background:#000;cursor:crosshair}
.pv-shot img{width:100%;display:block;user-select:none;-webkit-user-drag:none}
.pv-box{position:absolute;background:#000;border:2px solid var(--danger);
border-radius:3px}
.pv-box span{position:absolute;top:-11px;right:-11px;width:20px;height:20px;
background:var(--danger);color:#fff;border-radius:50%;font-size:13px;
line-height:20px;text-align:center;cursor:pointer;line-height:20px}
.pv-actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:14px}
.chip{display:inline-block;background:#fef3c7;border:1px solid #f59e0b;
border-radius:99px;padding:2px 10px;margin:2px 4px 2px 0;font-size:13px}
.pv-text label{display:block;margin-top:10px;color:var(--muted);font-size:14px}
</style>
</head>
<body>
<div class="wrap">
<h1>rec2sop</h1>
<p class="sub">录一段操作，自动生成带截图的 SOP。拖入录屏即可，步骤可改，导出 Markdown / HTML / PDF。</p>

<div id="drop">
  <b>把录屏拖到这里，或点击选择</b>
  <p>mp4 / mov / webm / mkv / avi / m4v，最大 300 MB。视频在本机抽帧；真实模型模式下，关键帧（及字幕/OCR 文本）会发送到你配置的模型服务，视频本身不上传。下方「发送前打码」会在抽帧后、OCR/模型调用前涂黑固定区域，导出继承；生成后在截图上拖框的导出打码只在导出时生效，不能阻止关键帧发给模型。字幕/OCR 文本中的密钥、邮箱、手机号等敏感形状会在发送前自动替换为占位符。区域外的画面敏感内容仍会发送——含密钥/客户资料且无法涂净的录屏请用 Mock 或本地模型。</p>
  <input type="file" id="file" accept="video/*,.mkv" hidden>
</div>

<div class="opts">
  <label><input type="checkbox" id="mock"> Mock 模式（零 key 演示）</label>
  <label>SOP 语言
    <select id="lang"><option value="zh">中文</option><option value="en">English</option><option value="ja">日本語</option><option value="ko">한국어</option><option value="es">Español</option></select>
  </label>
  <button id="demo" style="display:none">用示例视频试一下</button>
  <span class="hint" id="keyhint"></span>
  <label>API token <input type="password" id="apitoken" size="12"
    placeholder="仅服务器设了 token 时填"></label>
</div>
<div class="opts" id="preredact">
  <b>发送前打码</b>
  <label><input type="checkbox" id="preredact-top-on"> 涂黑顶栏
    <input type="number" id="preredact-top" value="8" min="1" max="50" step="1" size="3"> %</label>
  <label>自定义区域 <input type="text" id="preredact-boxes" size="34"
    placeholder="x,y,w,h; x,y,w,h（归一化 0–1，可多组）"></label>
  <span class="hint">上传前设定：每张关键帧在 OCR/模型调用前涂黑这些固定区域（如浏览器顶栏、账号名角落），步骤截图与导出继承。无自动检测，区域外内容仍会发送。</span>
  <label><input type="checkbox" id="preview-on" checked> 发送前预览确认（先看将发送的帧图与脱敏文本，可改打码/文本或取消，确认后才调用模型）</label>
</div>
<div id="preview"></div>
<div id="progress"><i></i></div>
<div id="status"></div>

<div class="toolbar" id="toolbar">
  <input type="text" id="doctitle" value="操作 SOP">
  <label><input type="radio" name="editmode" id="viewmode" checked> 浏览</label>
  <label><input type="radio" name="editmode" id="redactmode"> 导出打码模式（在截图上拖框，导出时生效）</label>
  <label><input type="radio" name="editmode" id="clickmode"> 标注模式（点截图定点击位置）</label>
  <button id="undobtn" disabled>↩ 撤销</button>
  <button id="redobtn" disabled>↪ 重做</button>
  <label><input type="checkbox" id="annotate" checked> 导出带点击标记</label>
  <label>Markdown 模板
    <select id="template"><option value="sop">SOP</option><option value="tutorial">教程</option><option value="checklist">清单</option><option value="minimal">极简</option></select>
  </label>
  <button data-export="md" class="primary">导出 Markdown 压缩包</button>
  <button data-export="html">导出 HTML</button>
  <button data-export="pdf">导出 PDF</button>
  <label>步骤状态
    <select id="statusfilter"><option value="">全部</option>
    <option value="verified" title="已验证 = 命名实体在证据文本中出现">已验证</option>
    <option value="pending">待确认</option>
    <option value="conflict">有冲突</option>
    <option value="unsupported">无依据</option></select>
  </label>
  <button id="qualitybtn">质量自检</button>
  <span class="hint" id="qualitybadge"></span>
</div>
<div id="steps"></div>
<button id="addstep" style="display:none">＋ 添加步骤</button>
</div>

<script>
const $ = s => document.querySelector(s);
const apiToken = () => { try {
  return localStorage.getItem('rec2sop-token') || ''; } catch (e) { return ''; } };
const authHeaders = extra => Object.assign(
  {'X-Rec2SOP-Request': '1'},
  apiToken() ? {Authorization: 'Bearer ' + apiToken()} : {}, extra || {});
let job = null;       // {job_id, frames, steps}
let preview = null;   // pre-send preview awaiting confirm/cancel
let previewBoxes = [];
let busy = false;
let dirty = false;    // unexported edits exist
const undoStack = [], redoStack = [];

// Three dimensions, never conflated: structure score (local
// structural self-check) / content status (machine four-state on
// the steps) / human review (the user's own sign-off). A 95/A
// structure score must not read as "content verified".
function contentCounts() {
  const c = {verified: 0, pending: 0, conflict: 0, unsupported: 0,
             human: 0, total: 0};
  (job ? job.steps : []).forEach(s => {
    c.total++;
    c[s.status in c ? s.status : 'pending']++;
    if (s.human_reviewed) c.human++;
  });
  return c;
}
function showQuality(q) {
  const c = contentCounts();
  const cats = q && q.error_categories
    ? Object.values(q.error_categories).filter(x => x.count > 0)
        .map(x => `${x.label} ${x.count}`).join(' · ') : '';
  $('#qualitybadge').textContent =
    (q ? `结构检查 ${q.score}/100（${q.grade}，仅结构，不代表内容准确）`
       : '结构检查：旧质量评分已失效，点「质量自检」重算') +
    ` · 内容核对（机器）：已验证 ${c.verified} / 待确认 ${c.pending}` +
    ` / 有冲突 ${c.conflict} / 无依据 ${c.unsupported}` +
    ` · 人工审校：已核对 ${c.human}/${c.total}` +
    (cats ? ' · ' + cats : '') +
    (q && q.issues && q.issues.length
      ? ' · ' + q.issues.slice(0, 3).map(i => i.message).join('；')
      : q ? ' · 无结构问题' : '');
}

// Snapshot undo: steps/order/text/marks/redactions/title and job
// metadata only -- never video or screenshot binaries.
function snapshot() {
  return JSON.parse(JSON.stringify(
    {job, title: $('#doctitle').value, dirty}));
}
function refreshUndoBtns() {
  $('#undobtn').disabled = !undoStack.length;
  $('#redobtn').disabled = !redoStack.length;
}
function pushUndo() {
  if (!job) return;
  undoStack.push(snapshot());
  if (undoStack.length > 50) undoStack.shift();
  redoStack.length = 0;
  refreshUndoBtns();
}
function restoreSnap(snap) {
  job = snap.job;
  job.steps.forEach(s => s.redactions = s.redactions || []);
  $('#doctitle').value = snap.title || '操作 SOP';
  dirty = !!snap.dirty;
  render(); persist(); showQuality(job.quality);
  refreshUndoBtns();
}
function undo() {
  if (!undoStack.length) return;
  redoStack.push(snapshot());
  restoreSnap(undoStack.pop());
  setStatus('已撤销。');
}
function redo() {
  if (!redoStack.length) return;
  undoStack.push(snapshot());
  restoreSnap(redoStack.pop());
  setStatus('已重做。');
}
// Text edits: capture once per focus session, push on first input.
function armTextUndo(el) {
  let captured = null;
  el.addEventListener('focus', () => { captured = snapshot(); });
  el.addEventListener('input', () => {
    if (captured) {
      undoStack.push(captured);
      if (undoStack.length > 50) undoStack.shift();
      redoStack.length = 0; captured = null; refreshUndoBtns();
    }
  });
}
function confirmOverwrite() {
  if (!job || !dirty) return true;
  return confirm('当前 SOP 有未导出的编辑，生成新 SOP 将覆盖它。' +
    '覆盖后可用「撤销」恢复。继续吗？');
}
function adoptJob(data) {
  if (job) pushUndo();  // overwriting the current task is undoable
  job = data;
  job.steps.forEach(s => s.redactions = s.redactions || []);
  dirty = false;
  render(); persist(); showQuality(job.quality);
  setStatus(doneStatus());
}

// W10: any edit invalidates the quality score computed for the
// pre-edit document; a content/evidence edit also downgrades the
// step's verification status to pending until re-checked. Showing
// the old score / 已验证 after an edit would bless unchecked text.
function invalidateQuality() {
  if (!job) return;
  job.quality = null;
  dirty = true;
  showQuality(null);
}
function markEdited(s) {
  if (s) {
    // Machine status and human sign-off are separate: editing
    // clears both, neither is silently carried over.
    if (s.status && s.status !== 'pending') {
      s.status = 'pending';
      s.status_reasons = ['已编辑，旧验证状态失效，待重新确认'];
    }
    s.human_reviewed = false;
  }
  invalidateQuality();
}

function persist() {
  if (!job) return;
  try { localStorage.setItem('rec2sop-last', JSON.stringify(
    {job_id: job.job_id, steps: job.steps,
     title: $('#doctitle').value, lang: $('#lang').value})); } catch (e) {}
}
async function restore() {
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem('rec2sop-last')); } catch (e) {}
  if (!saved || !saved.job_id) return;
  try {
    const r = await fetch('/api/jobs/' + saved.job_id, {headers: authHeaders()});
    if (!r.ok) { localStorage.removeItem('rec2sop-last'); return; }
    job = await r.json();
    // local edits win over the server's generated steps
    const edited = Array.isArray(saved.steps) && saved.steps.length &&
      JSON.stringify(saved.steps) !== JSON.stringify(job.steps);
    if (Array.isArray(saved.steps) && saved.steps.length) job.steps = saved.steps;
    job.steps.forEach(s2 => s2.redactions = s2.redactions || []);
    if (saved.title) $('#doctitle').value = saved.title;
    if (saved.lang) $('#lang').value = saved.lang;
    render();
    // W10: the server score describes the pre-edit document.
    if (edited) invalidateQuality();
    else { dirty = false; showQuality(job.quality); }
    setStatus('已恢复上次的 SOP（' + job.steps.length + ' 步），可继续编辑导出。');
  } catch (e) {}
}
restore();

fetch('/api/config', {headers: authHeaders()}).then(r => r.json()).then(cfg => {
  if (cfg.force_mock || !cfg.has_key) $('#mock').checked = true;
  $('#keyhint').textContent = cfg.force_mock ? '服务器为 mock 模式（帧不离开本机）'
    : cfg.has_key ? '真实模型：' + cfg.provider + '/' + cfg.model +
      '，关键帧将发送到该服务（发送前打码区域除外；生成后拖框打码不阻止发送）'
    : '服务器未配置 key，默认 mock；设置 REC2SOP_API_KEY 后重启可生成真实步骤';
  if (cfg.demo) $('#demo').style.display = '';
  if (cfg.version) document.querySelector('.sub').textContent +=
    '（v' + cfg.version + ' Preview）';
}).catch(() => {});

// Pre-send redaction settings -> query params. Validated here so a
// typo fails before the upload starts; the server re-validates with
// the same rules (400, before any model call) either way.
function preRedactQuery() {
  const q = new URLSearchParams();
  let count = 0;
  if ($('#preredact-top-on').checked) {
    const pct = Number($('#preredact-top').value);
    if (!isFinite(pct) || pct <= 0 || pct > 50)
      throw new Error('发送前打码：顶栏比例须在 1–50% 之间');
    q.set('pre_redact_top', String(pct / 100)); count++;
  }
  const raw = $('#preredact-boxes').value.trim();
  if (raw) {
    raw.split(';').map(s => s.trim()).filter(Boolean).forEach(spec => {
      const v = spec.split(',').map(s => Number(s.trim()));
      if (v.length !== 4 || v.some(n => !isFinite(n)) ||
          !(v[0] >= 0 && v[0] < 1 && v[1] >= 0 && v[1] < 1 &&
            v[2] > 0 && v[2] <= 1 && v[3] > 0 && v[3] <= 1))
        throw new Error('发送前打码：区域须为 x,y,w,h（x,y 在 [0,1)，w,h 在 (0,1]），收到「' + spec + '」');
      q.append('pre_redact', v.join(',')); count++;
    });
  }
  if (count > 20) throw new Error('发送前打码：区域最多 20 个');
  return q;
}
function savePreRedact() {
  try { localStorage.setItem('rec2sop-preredact', JSON.stringify({
    topOn: $('#preredact-top-on').checked,
    top: $('#preredact-top').value,
    boxes: $('#preredact-boxes').value})); } catch (e) {}
}
try {
  const saved = JSON.parse(localStorage.getItem('rec2sop-preredact'));
  if (saved) { $('#preredact-top-on').checked = !!saved.topOn;
    if (saved.top) $('#preredact-top').value = saved.top;
    if (saved.boxes) $('#preredact-boxes').value = saved.boxes; }
} catch (e) {}
['preredact-top-on', 'preredact-top', 'preredact-boxes'].forEach(id =>
  document.getElementById(id).addEventListener('change', savePreRedact));
function doneStatus() {
  const pre = job.pre_redaction;
  return `完成：${job.frames.length} 张关键帧，${job.steps.length} 步。` +
    (pre && pre.boxes && pre.boxes.length
      ? `发送前已涂黑 ${pre.boxes.length} 个区域（${pre.frames_masked} 帧，导出继承）。` : '') +
    (job.warnings && job.warnings.length ? ' ' + job.warnings.join('；') : '');
}
function setStatus(msg, err) {
  const el = $('#status'); el.textContent = msg || '';
  el.className = err ? 'err' : '';
}

const drop = $('#drop'), fileInput = $('#file');
drop.onclick = () => fileInput.click();
['dragenter','dragover'].forEach(e => drop.addEventListener(e, ev => {
  ev.preventDefault(); drop.classList.add('over');
}));
['dragleave','drop'].forEach(e => drop.addEventListener(e, ev => {
  ev.preventDefault(); drop.classList.remove('over');
}));
drop.addEventListener('drop', ev => {
  const f = ev.dataTransfer.files[0]; if (f) upload(f);
});
fileInput.onchange = () => { if (fileInput.files[0]) upload(fileInput.files[0]); };
$('#demo').onclick = () => {
  if (!confirmOverwrite()) return;
  let pre; try { pre = preRedactQuery(); }
  catch (e) { setStatus('失败：' + e.message, true); return; }
  pre.set('lang', $('#lang').value);
  generate(($('#preview-on').checked ? '/api/demo/preview?' : '/api/demo?') + pre, null);
};

function upload(file) {
  if (busy || !confirmOverwrite()) return;
  let q;
  try { q = preRedactQuery(); }
  catch (e) { setStatus('失败：' + e.message, true); return; }
  busy = true;
  q.set('filename', file.name);
  q.set('mock', $('#mock').checked ? '1' : '0');
  q.set('lang', $('#lang').value);
  const bar = $('#progress'), fill = bar.querySelector('i');
  bar.style.display = 'block'; fill.style.width = '0';
  const t0 = Date.now();
  const tick = setInterval(() => {
    if (fill.style.width === '100%')
      setStatus('上传完成，抽帧 + 生成步骤中…已等 ' +
        Math.round((Date.now() - t0) / 1000) + 's（真实模型约需几十秒）');
  }, 1000);
  const xhr = new XMLHttpRequest();
  xhr.open('POST', ($('#preview-on').checked ? '/api/preview?' : '/api/jobs?') + q);
  xhr.setRequestHeader('X-Rec2SOP-Request', '1');
  if (apiToken()) xhr.setRequestHeader('Authorization', 'Bearer ' + apiToken());
  xhr.upload.onprogress = ev => {
    if (!ev.lengthComputable) return;
    const pct = Math.round(ev.loaded / ev.total * 100);
    fill.style.width = pct + '%';
    setStatus('上传中 ' + pct + '%（' +
      (ev.loaded / 1048576).toFixed(1) + ' / ' +
      (ev.total / 1048576).toFixed(1) + ' MB）');
  };
  xhr.onload = () => {
    clearInterval(tick); bar.style.display = 'none'; busy = false;
    let data = {};
    try { data = JSON.parse(xhr.responseText); } catch (e) {}
    if (xhr.status !== 200) {
      setStatus('失败：' + (data.error || xhr.status), true); return;
    }
    if (data.preview_id) { renderPreview(data); return; }
    adoptJob(data);
  };
  xhr.onerror = () => {
    clearInterval(tick); bar.style.display = 'none'; busy = false;
    setStatus('失败：网络错误，服务器还在运行吗？', true);
  };
  xhr.send(file);
}

async function generate(url, body) {
  if (busy) return; busy = true;
  setStatus(url.includes('preview') ? '抽帧中，生成发送前预览（尚未调用模型）…'
    : '抽帧 + 生成步骤中，真实模型约需几十秒…');
  try {
    const r = await fetch(url, {method: 'POST', body, headers: authHeaders()});
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || r.status);
    if (data.preview_id) { renderPreview(data); busy = false; return; }
    adoptJob(data);
  } catch (e) { setStatus('失败：' + e.message, true); }
  busy = false;
}

// ---- pre-send preview: inspect/edit exactly what would be sent,
// confirm is the first model call, cancel proves zero calls ----
function previewFrameUrl(f) {
  return apiToken() ? f.url + '?token=' + encodeURIComponent(apiToken()) : f.url;
}
function renderPreview(data) {
  preview = data;
  previewBoxes = JSON.parse(JSON.stringify(data.boxes || []));
  const host = $('#preview');
  host.style.display = 'block';
  host.innerHTML = '';
  const h = document.createElement('h2');
  h.textContent = '发送前预览 — 尚未调用模型';
  host.appendChild(h);
  const intro = document.createElement('p');
  intro.className = 'hint';
  intro.textContent = '下面是将发送给模型的 ' + data.frames.length +
    ' 张关键帧与脱敏后文本。黑框区域确认后在每帧涂黑（在图上拖框新增，点红圈删除）；' +
    '字幕/OCR 文本可直接改，占位符如 [email] 是已脱敏位置。取消则删除临时文件，模型零调用。';
  host.appendChild(intro);
  const findings = (data.text_redaction && data.text_redaction.findings) || [];
  if (findings.length || (data.sensitive_findings || []).length) {
    const row = document.createElement('div');
    findings.forEach(f => {
      const c = document.createElement('span'); c.className = 'chip';
      c.textContent = '已脱敏 ' + f.kind + ' ×' + f.count;
      row.appendChild(c);
    });
    (data.sensitive_findings || []).forEach(f => {
      const c = document.createElement('span'); c.className = 'chip';
      c.textContent = '仍检出 ' + f.kind + ' ×' + f.count + '（' + f.sample + '）';
      row.appendChild(c);
    });
    host.appendChild(row);
  }
  const thumbs = document.createElement('div'); thumbs.className = 'pv-thumbs';
  const shot = document.createElement('div'); shot.className = 'pv-shot';
  shot.id = 'pv-shot';
  const img = document.createElement('img'); img.alt = ''; img.id = 'pv-img';
  shot.appendChild(img);
  let cur = 0;
  function drawPreviewBoxes() {
    shot.querySelectorAll('.pv-box').forEach(b => b.remove());
    previewBoxes.forEach((b, bi) => {
      const d = document.createElement('div'); d.className = 'pv-box';
      d.style.left = b.x * 100 + '%'; d.style.top = b.y * 100 + '%';
      d.style.width = b.w * 100 + '%'; d.style.height = b.h * 100 + '%';
      const x = document.createElement('span'); x.textContent = '×';
      x.title = '删除这个打码框';
      x.onmousedown = ev => ev.stopPropagation();
      x.onclick = () => { previewBoxes.splice(bi, 1); drawPreviewBoxes(); };
      d.appendChild(x); shot.appendChild(d);
    });
  }
  function showFrame(i) {
    cur = i;
    img.src = previewFrameUrl(data.frames[i]);
    thumbs.querySelectorAll('img').forEach((t, ti) =>
      t.className = ti === i ? 'on' : '');
    drawPreviewBoxes();
  }
  data.frames.forEach((f, i) => {
    const t = document.createElement('img');
    t.src = previewFrameUrl(f); t.alt = '帧 ' + f.index;
    t.title = '帧 ' + f.index + '（' + f.timestamp.toFixed(1) + 's）';
    t.onclick = () => showFrame(i);
    thumbs.appendChild(t);
  });
  host.appendChild(thumbs);
  host.appendChild(shot);
  shot.addEventListener('mousedown', ev => {
    if (ev.button !== 0) return;
    ev.preventDefault();
    const r = shot.getBoundingClientRect();
    const x0 = (ev.clientX - r.left) / r.width, y0 = (ev.clientY - r.top) / r.height;
    const ghost = document.createElement('div'); ghost.className = 'drawing';
    shot.appendChild(ghost);
    const move = e2 => {
      const x1 = (e2.clientX - r.left) / r.width, y1 = (e2.clientY - r.top) / r.height;
      ghost.style.left = Math.min(x0, x1) * 100 + '%';
      ghost.style.top = Math.min(y0, y1) * 100 + '%';
      ghost.style.width = Math.abs(x1 - x0) * 100 + '%';
      ghost.style.height = Math.abs(y1 - y0) * 100 + '%';
    };
    const up = e2 => {
      document.removeEventListener('mousemove', move);
      document.removeEventListener('mouseup', up);
      ghost.remove();
      const x1 = (e2.clientX - r.left) / r.width, y1 = (e2.clientY - r.top) / r.height;
      const box = {x: Math.max(0, Math.min(x0, x1)), y: Math.max(0, Math.min(y0, y1)),
                   w: Math.abs(x1 - x0), h: Math.abs(y1 - y0)};
      if (box.w > 0.01 && box.h > 0.01) {
        if (previewBoxes.length >= 20) { setStatus('打码区域最多 20 个。', true); return; }
        previewBoxes.push(box); drawPreviewBoxes();
        setStatus('已新增打码区域（共 ' + previewBoxes.length + ' 个，确认后每帧涂黑）。');
      }
    };
    document.addEventListener('mousemove', move);
    document.addEventListener('mouseup', up);
  });
  const textHost = document.createElement('div'); textHost.className = 'pv-text';
  (data.cues || []).forEach((c, i) => {
    const lab = document.createElement('label');
    lab.textContent = '字幕 ' + c.start.toFixed(1) + '–' + c.end.toFixed(1) + 's（脱敏后，可改）';
    const ta = document.createElement('textarea');
    ta.className = 'pv-cue'; ta.value = c.text; ta.rows = 2;
    lab.appendChild(ta); textHost.appendChild(lab);
  });
  (data.ocr_texts || []).forEach((t, i) => {
    if (!t) return;
    const lab = document.createElement('label');
    lab.textContent = '帧 ' + (i + 1) + ' OCR（脱敏后，可改）';
    const ta = document.createElement('textarea');
    ta.className = 'pv-ocr'; ta.dataset.index = i; ta.value = t; ta.rows = 2;
    lab.appendChild(ta); textHost.appendChild(lab);
  });
  if (!textHost.children.length) {
    const p = document.createElement('p'); p.className = 'hint';
    p.textContent = '无字幕/OCR 文本将发送。';
    textHost.appendChild(p);
  }
  host.appendChild(textHost);
  const actions = document.createElement('div'); actions.className = 'pv-actions';
  const confirmBtn = document.createElement('button');
  confirmBtn.id = 'pv-confirm'; confirmBtn.className = 'primary';
  confirmBtn.textContent = data.mock ? '确认，生成步骤（Mock，不出本机）'
    : '确认发送给模型并生成';
  confirmBtn.onclick = confirmPreview;
  const cancelBtn = document.createElement('button');
  cancelBtn.id = 'pv-cancel';
  cancelBtn.textContent = '取消（不调用模型）';
  cancelBtn.onclick = cancelPreview;
  actions.appendChild(confirmBtn); actions.appendChild(cancelBtn);
  host.appendChild(actions);
  showFrame(0);
  setStatus('发送前预览就绪：' + data.frames.length + ' 帧，模型尚未调用。确认或取消。');
  host.scrollIntoView({behavior: 'smooth'});
}
async function confirmPreview() {
  if (!preview || busy) return; busy = true;
  const cueTexts = [...document.querySelectorAll('.pv-cue')].map(t => t.value);
  let ocrTexts = null;
  if ((preview.ocr_texts || []).length) {
    ocrTexts = preview.ocr_texts.slice();
    document.querySelectorAll('.pv-ocr').forEach(t => {
      ocrTexts[+t.dataset.index] = t.value;
    });
  }
  setStatus('已确认，生成步骤中，真实模型约需几十秒…');
  try {
    const r = await fetch('/api/previews/' + preview.preview_id + '/confirm', {
      method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
      body: JSON.stringify({boxes: previewBoxes, cue_texts: cueTexts,
                            ocr_texts: ocrTexts})});
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || r.status);
    preview = null; previewBoxes = [];
    $('#preview').style.display = 'none'; $('#preview').innerHTML = '';
    adoptJob(data);
  } catch (e) {
    setStatus('失败：' + e.message + '（预览保留，可修正后重试或取消）', true);
  }
  busy = false;
}
async function cancelPreview() {
  if (!preview || busy) return; busy = true;
  try {
    const r = await fetch('/api/previews/' + preview.preview_id, {
      method: 'DELETE', headers: authHeaders()});
    const data = await r.json();
    if (!r.ok && data.files_removed !== false)
      throw new Error(data.error || r.status);
    preview = null; previewBoxes = [];
    $('#preview').style.display = 'none'; $('#preview').innerHTML = '';
    setStatus(data.files_removed === false
      ? '已取消发送，模型零调用；临时文件暂未删净，服务器会重试清理。'
      : '已取消发送，临时文件已删除，模型零调用。',
      data.files_removed === false);
  } catch (e) { setStatus('取消失败：' + e.message, true); }
  busy = false;
}

function frameUrl(idx) { const u = job.frames[idx - 1].url;
  return apiToken() ? u + '?token=' + encodeURIComponent(apiToken()) : u; }

const STATUS_LABELS = {verified: '已验证', pending: '待确认',
  conflict: '有冲突', unsupported: '无依据'};
function render() {
  $('#toolbar').style.display = 'flex';
  $('#addstep').style.display = '';
  const host = $('#steps'); host.innerHTML = '';
  const filter = $('#statusfilter').value;
  let shown = 0;
  job.steps.forEach((s, i) => {
    if (filter && s.status !== filter) return;
    shown++;
    host.appendChild(stepCard(s, i));
  });
  if (!shown) {
    const empty = document.createElement('p');
    empty.className = 'sub';
    empty.textContent = '该状态下暂无步骤，换个筛选试试。';
    host.appendChild(empty);
  }
}

function stepCard(s, i) {
  const card = document.createElement('div'); card.className = 'step';
  const redact = $('#redactmode').checked;
  const clickmode = $('#clickmode').checked;
  card.innerHTML = `
    <div class="step-head">
      <span class="no">步骤 ${i + 1}</span>
      <span class="status-badge status-${s.status || 'pending'}"
        title=""></span>
      <span class="human-badge${s.human_reviewed ? '' : ' off'}"></span>
      <input type="text" class="title">
      <button data-act="up" ${i === 0 ? 'disabled title="已是第一步"' : 'title="上移"'}>↑</button>
      <button data-act="down" ${i === job.steps.length - 1 ? 'disabled title="已是最后一步"' : 'title="下移"'}>↓</button>
      <button data-act="dup" title="复制这一步">⧉</button>
      <button data-act="del" title="删除">✕</button>
    </div>
    <p class="status-reason"></p>
    <div class="shot${redact ? ' redact' : ''}${clickmode ? ' clickmode' : ''}"><img alt=""></div>
    <textarea class="detail"></textarea>
    <div class="step-foot">
      <label>截图 <select class="frame"></select></label>
      <span class="ts"></span>
      <button data-act="clearclick">清除点击标记</button>
      <button data-act="clearbox">清除打码</button>
      <button data-act="applyall">打码应用到全部截图</button>
      <button data-act="merge">与下一步合并</button>
      <button data-act="split">拆分这一步</button>
      <button data-act="review"></button>
      <span class="hint">${clickmode ? '点击截图任意位置设置这一步的点击标记'
        : redact ? '在截图上拖框导出打码（导出时生效），点红圈删除'
        : '红圈为点击位置；勾选「标注模式」可改，「导出打码模式」可拖框打码'}</span>
    </div>`;
  const badge = card.querySelector('.status-badge');
  badge.textContent = STATUS_LABELS[s.status] || '待确认';
  // E06 honesty: verified = named entities appear in evidence
  // text, not that the operation semantically succeeded.
  badge.title = (s.status === 'verified'
    ? '已验证 = 命名实体在证据文本中出现，不代表操作结果语义正确。'
    : '') + (s.status_reasons || []).join('；');
  const title = card.querySelector('.title'), detail = card.querySelector('.detail');
  title.value = s.title || ''; detail.value = s.detail || '';
  armTextUndo(title); armTextUndo(detail);
  const humanBadge = card.querySelector('.human-badge');
  const reasonEl = card.querySelector('.status-reason');
  const reviewBtn = card.querySelector('[data-act=review]');
  const refreshBadge = () => {
    badge.textContent = '机器：' + (STATUS_LABELS[s.status] || '待确认');
    badge.className = 'status-badge status-' + (s.status || 'pending');
    badge.title = (s.status_reasons || []).join('；');
    humanBadge.textContent = s.human_reviewed ? '人工：已核对' : '人工：未核对';
    humanBadge.className = 'human-badge' + (s.human_reviewed ? '' : ' off');
    reviewBtn.textContent = s.human_reviewed ? '取消人工核对' : '我已核对';
    reasonEl.textContent = (s.status === 'verified'
      ? '已验证 = 命名实体在证据文本中出现，不代表操作结果语义正确。'
      : '') + (s.status_reasons || []).join('；');
  };
  refreshBadge();
  title.oninput = () => { s.title = title.value; markEdited(s); refreshBadge(); persist(); };
  detail.oninput = () => { s.detail = detail.value; markEdited(s); refreshBadge(); persist(); };

  const sel = card.querySelector('.frame');
  job.frames.forEach(f => {
    const o = document.createElement('option');
    o.value = f.index; o.textContent = `帧 ${f.index}（${f.timestamp.toFixed(0)}s）`;
    sel.appendChild(o);
  });
  sel.value = s.frame_index;
  const img = card.querySelector('img'), shot = card.querySelector('.shot');
  const syncShot = () => {
    img.src = frameUrl(s.frame_index);
    card.querySelector('.ts').textContent =
      '时间 ' + job.frames[s.frame_index - 1].timestamp.toFixed(1) + 's';
    drawBoxes();
  };
  sel.onchange = () => { pushUndo(); s.frame_index = +sel.value;
    s.timestamp = job.frames[s.frame_index - 1].timestamp;
    // keep the evidence binding in sync with the chosen frame
    s.evidence = {kind: 'keyframe', frame_index: s.frame_index,
      frame_id: 'frame_' + String(s.frame_index).padStart(4, '0'),
      timestamp_s: s.timestamp, frame_source: 'manual'};
    if (s.click) { s.click = null;
      setStatus('换了截图，旧点击标记已清除，可在标注模式重新点。'); }
    markEdited(s); refreshBadge(); syncShot(); persist(); };

  function drawBoxes() {
    shot.querySelectorAll('.box,.marker').forEach(b => b.remove());
    if (s.click && isFinite(s.click.x) && isFinite(s.click.y)) {
      const mk = document.createElement('div'); mk.className = 'marker';
      mk.style.left = s.click.x * 100 + '%';
      mk.style.top = s.click.y * 100 + '%';
      const badge = document.createElement('b'); badge.textContent = i + 1;
      mk.appendChild(badge); shot.appendChild(mk);
    }
    (s.redactions || []).forEach((b, bi) => {
      const d = document.createElement('div'); d.className = 'box';
      d.style.left = b.x * 100 + '%'; d.style.top = b.y * 100 + '%';
      d.style.width = b.w * 100 + '%'; d.style.height = b.h * 100 + '%';
      const x = document.createElement('span'); x.textContent = '×';
      x.title = '删除这个打码框';
      x.onmousedown = ev => ev.stopPropagation();
      x.onclick = () => { pushUndo(); s.redactions.splice(bi, 1); markEdited(s); refreshBadge(); drawBoxes(); persist(); };
      d.appendChild(x); shot.appendChild(d);
    });
  }
  syncShot();

  // click-to-place the click marker (normalized coords)
  shot.addEventListener('click', ev => {
    if (!$('#clickmode').checked) return;
    pushUndo();
    const r = shot.getBoundingClientRect();
    s.click = {x: Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)),
               y: Math.min(1, Math.max(0, (ev.clientY - r.top) / r.height))};
    drawBoxes(); invalidateQuality(); persist();
    setStatus('步骤 ' + (i + 1) + ' 点击位置已更新，导出时带红圈标记。');
  });

  // drag to draw a redaction box (normalized coords, resolution-free)
  shot.addEventListener('mousedown', ev => {
    if (!$('#redactmode').checked || ev.button !== 0) return;
    ev.preventDefault();
    const r = shot.getBoundingClientRect();
    const x0 = (ev.clientX - r.left) / r.width, y0 = (ev.clientY - r.top) / r.height;
    const ghost = document.createElement('div'); ghost.className = 'drawing';
    shot.appendChild(ghost);
    const move = e2 => {
      const x1 = (e2.clientX - r.left) / r.width, y1 = (e2.clientY - r.top) / r.height;
      ghost.style.left = Math.min(x0, x1) * 100 + '%';
      ghost.style.top = Math.min(y0, y1) * 100 + '%';
      ghost.style.width = Math.abs(x1 - x0) * 100 + '%';
      ghost.style.height = Math.abs(y1 - y0) * 100 + '%';
    };
    const up = e2 => {
      document.removeEventListener('mousemove', move);
      document.removeEventListener('mouseup', up);
      ghost.remove();
      const x1 = (e2.clientX - r.left) / r.width, y1 = (e2.clientY - r.top) / r.height;
      const box = {x: Math.max(0, Math.min(x0, x1)), y: Math.max(0, Math.min(y0, y1)),
                   w: Math.abs(x1 - x0), h: Math.abs(y1 - y0)};
      if (box.w > 0.01 && box.h > 0.01) { pushUndo(); s.redactions.push(box); dirty = true; drawBoxes(); persist(); }
    };
    document.addEventListener('mousemove', move);
    document.addEventListener('mouseup', up);
  });

  card.querySelector('[data-act=up]').onclick = () => {
    if (i > 0) { pushUndo(); [job.steps[i - 1], job.steps[i]] = [job.steps[i], job.steps[i - 1]]; invalidateQuality(); render(); persist(); } };
  card.querySelector('[data-act=down]').onclick = () => {
    if (i < job.steps.length - 1) { pushUndo();
      [job.steps[i + 1], job.steps[i]] = [job.steps[i], job.steps[i + 1]]; invalidateQuality(); render(); persist(); } };
  card.querySelector('[data-act=del]').onclick = () => {
    pushUndo(); job.steps.splice(i, 1); invalidateQuality(); render(); persist();
    setStatus('已删除步骤 ' + (i + 1) + '，可用「撤销」恢复。'); };
  card.querySelector('[data-act=dup]').onclick = () => {
    pushUndo();
    const copy = JSON.parse(JSON.stringify(s));
    copy.status = 'pending'; copy.human_reviewed = false;
    copy.status_reasons = ['复制步骤，待重新确认'];
    job.steps.splice(i + 1, 0, copy);
    invalidateQuality(); render(); persist(); };
  card.querySelector('[data-act=clearclick]').onclick = () => {
    pushUndo(); s.click = null; drawBoxes(); invalidateQuality(); persist(); };
  card.querySelector('[data-act=clearbox]').onclick = () => {
    pushUndo(); s.redactions = []; dirty = true; drawBoxes(); persist();
    setStatus('已清除本步打码，可用「撤销」恢复。'); };
  card.querySelector('[data-act=applyall]').onclick = () => {
    pushUndo();
    job.steps.forEach(o => o.redactions = JSON.parse(JSON.stringify(s.redactions)));
    dirty = true; render(); persist(); setStatus('导出打码框已应用到全部截图（导出时生效，不影响已发送给模型的关键帧），可用「撤销」恢复。'); };
  card.querySelector('[data-act=merge]').onclick = () => {
    if (i >= job.steps.length - 1) { setStatus('已经是最后一步，无法与下一步合并。', true); return; }
    pushUndo();
    const nxt = job.steps[i + 1];
    s.detail = [s.detail, nxt.detail].filter(Boolean).join('\n');
    s.redactions = (s.redactions || []).concat(nxt.redactions || []);
    job.steps.splice(i + 1, 1);
    markEdited(s); render(); persist();
    setStatus('已与下一步合并，可用「撤销」恢复。'); };
  card.querySelector('[data-act=split]').onclick = () => {
    pushUndo();
    const lines = (s.detail || '').split('\n').filter(x => x.trim());
    const half = Math.max(1, Math.floor(lines.length / 2));
    const second = JSON.parse(JSON.stringify(s));
    s.detail = lines.slice(0, half).join('\n');
    second.detail = lines.slice(half).join('\n');
    second.title = (s.title || '步骤') + '（续）';
    second.status = 'pending'; second.human_reviewed = false;
    second.status_reasons = ['拆分步骤，待重新确认'];
    job.steps.splice(i + 1, 0, second);
    markEdited(s); render(); persist();
    setStatus('已拆分这一步，可用「撤销」恢复。'); };
  reviewBtn.onclick = () => {
    pushUndo();
    s.human_reviewed = !s.human_reviewed;
    dirty = true; refreshBadge(); showQuality(job.quality); persist();
    setStatus(s.human_reviewed
      ? '步骤 ' + (i + 1) + ' 已标记人工核对（不改变机器状态）。'
      : '步骤 ' + (i + 1) + ' 已取消人工核对。'); };
  return card;
}

$('#statusfilter').onchange = () => { if (job) render(); };
// Edit modes are mutually exclusive radios: dragging a redaction
// box can never also place a click marker (and vice versa).
['viewmode', 'redactmode', 'clickmode'].forEach(id =>
  document.getElementById(id).onchange = () => { if (job) render(); });
$('#undobtn').onclick = undo;
$('#redobtn').onclick = redo;
document.addEventListener('keydown', ev => {
  if (!(ev.ctrlKey || ev.metaKey)) return;
  const k = ev.key.toLowerCase();
  if (k === 'z' && !ev.shiftKey) { ev.preventDefault(); undo(); }
  else if ((k === 'z' && ev.shiftKey) || k === 'y') {
    ev.preventDefault(); redo(); }
});
armTextUndo($('#doctitle'));
$('#doctitle').oninput = () => { dirty = true; persist(); };
$('#addstep').onclick = () => {
  pushUndo();
  const last = job.steps[job.steps.length - 1];
  const fi = last ? last.frame_index : 1;
  const ts = last ? last.timestamp : 0;
  job.steps.push({title: '新步骤', detail: '',
    frame_index: fi, timestamp: ts,
    evidence: {kind: 'keyframe', frame_index: fi,
      frame_id: 'frame_' + String(fi).padStart(4, '0'),
      timestamp_s: ts, frame_source: 'manual'},
    redactions: [], click: null, status: 'pending',
    status_reasons: ['手动新增步骤，待确认']});
  invalidateQuality(); render(); persist();
};

$('#apitoken').value = apiToken();
$('#apitoken').onchange = () => { try {
  localStorage.setItem('rec2sop-token', $('#apitoken').value.trim());
} catch (e) {} setStatus('token 已保存到本浏览器。'); };
$('#qualitybtn').onclick = async () => {
  if (!job) return;
  try {
    const r = await fetch(`/api/jobs/${job.job_id}/quality`, {
      method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
      body: JSON.stringify({steps: job.steps})});
    const q = await r.json();
    if (!r.ok) throw new Error(q.error || r.status);
    // Self-check is structural only: it must not overwrite the
    // steps' machine status or human sign-off (the backend
    // re-classifies a probe copy; we deliberately ignore that
    // distribution for the per-step badges).
    job.quality = q; showQuality(q);
    setStatus(`结构检查 ${q.score}/100（${q.grade}），共 ${q.issues.length} 条提示。` +
      '仅结构自检，不能验证步骤与录屏是否一致；机器状态与人工核对未被改动。');
  } catch (e) { setStatus('自检失败：' + e.message, true); }
};
function exportChecklist() {
  const c = contentCounts();
  const sensitive = job.quality && job.quality.metrics
    ? (job.quality.metrics.sensitive_findings || []).length : 0;
  const risks = [];
  if (c.pending) risks.push(`待确认 ${c.pending} 步`);
  if (c.conflict) risks.push(`有冲突 ${c.conflict} 步`);
  if (c.unsupported) risks.push(`无依据（缺证据）${c.unsupported} 步`);
  if (c.human < c.total)
    risks.push(`人工未核对 ${c.total - c.human}/${c.total} 步`);
  if (sensitive) risks.push(`敏感文本命中 ${sensitive} 类（见结构检查）`);
  if (!job.quality) risks.push('结构检查已失效/未运行');
  return risks;
}
document.querySelectorAll('[data-export]').forEach(btn => {
  btn.onclick = async () => {
    if (!job || busy) return;
    const risks = exportChecklist();
    if (risks.length && !confirm(
        '导出前检查：\n· ' + risks.join('\n· ') +
        '\n\n仍要以草稿形式导出吗？文件名将带 draft 标记。')) return;
    busy = true; btn.disabled = true;
    setStatus('导出中…');
    try {
      const r = await fetch(`/api/jobs/${job.job_id}/export`, {
        method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
        body: JSON.stringify({format: btn.dataset.export,
          title: $('#doctitle').value, lang: $('#lang').value,
          annotate: $('#annotate').checked, template: $('#template').value,
          steps: job.steps})});
      if (!r.ok) throw new Error((await r.json()).error || r.status);
      const blob = await r.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = {md: 'sop.zip', html: 'sop.html', pdf: 'sop.pdf'}[btn.dataset.export];
      if (risks.length)
        a.download = a.download.replace('sop.', 'sop-draft.');
      a.click(); URL.revokeObjectURL(a.href);
      dirty = false;
      setStatus('已导出 ' + a.download +
        (risks.length ? '（草稿：' + risks.join('；') + '）' : ''));
    } catch (e) { setStatus('导出失败：' + e.message, true); }
    btn.disabled = false; busy = false;
  };
});
</script>
</body>
</html>
"""
