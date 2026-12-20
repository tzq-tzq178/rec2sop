"""Keyframe extraction with ffmpeg + perceptual-hash dedup."""
from __future__ import annotations
import hashlib
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from PIL import Image


@dataclass
class Frame:
    path: Path
    timestamp: float  # seconds into the video
    source: str = "sample"  # "scene" (detected change) | "sample" (periodic)


def probe_duration(video: Path) -> float:
    """Duration in seconds; clean RuntimeError for corrupt inputs.

    A truncated download / wrong file type used to surface as a raw
    CalledProcessError traceback through the CLI. Users need "this
    file is not a readable video", not a stack trace.
    """
    if shutil.which("ffprobe") is None:
        raise RuntimeError("ffprobe not found in PATH; install ffmpeg first")
    # Pure-audio files (an .m4a renamed .mp4, a voice memo) probe a
    # perfectly good duration and used to die at extraction with
    # ffmpeg's raw "Output file does not contain any stream". Name
    # the real problem up front. A probe failure here is not fatal:
    # fall through to the duration check, which reports corruption.
    try:
        streams = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v",
             "-show_entries", "stream=index", "-of", "csv=p=0",
             str(video)],
            capture_output=True, text=True, timeout=60)
        if streams.returncode == 0 and not streams.stdout.strip():
            raise RuntimeError(
                f"{video.name} has no video stream （无视频流，"
                "疑似纯音频文件）: rec2sop needs a screen recording "
                "with picture, not audio only")
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(video)],
            capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"cannot probe {video.name}: {e}") from e
    try:
        duration = float(out.stdout.strip())
    except ValueError:
        duration = 0.0
    if out.returncode != 0 or not (duration > 0) or duration != duration:
        detail = (out.stderr or "").strip().splitlines()
        raise RuntimeError(
            f"cannot read {video.name} as a video"
            + (f": {detail[-1]}" if detail else
               " (corrupt file, or no video stream?)"))
    return duration


_FFMPEG_VERSION: tuple[int, ...] | None = None


def _ffmpeg_version() -> tuple[int, ...]:
    """Parsed ``ffmpeg -version`` (cached); () when unparseable."""
    global _FFMPEG_VERSION
    if _FFMPEG_VERSION is None:
        _FFMPEG_VERSION = ()
        try:
            out = subprocess.run(["ffmpeg", "-version"],
                                 capture_output=True, text=True, timeout=10)
            m = re.search(r"ffmpeg version n?(\d+)\.(\d+)",
                          out.stdout or out.stderr or "")
            if m:
                _FFMPEG_VERSION = (int(m.group(1)), int(m.group(2)))
        except (OSError, subprocess.TimeoutExpired):
            pass
    return _FFMPEG_VERSION


def vfr_args(version: tuple[int, ...] | None = None) -> list[str]:
    """Variable-frame-rate output args for the installed ffmpeg.

    ``-vsync`` was removed in ffmpeg 9.1 (Windows acceptance,
    2026-12-18: demo exit 1, 43 of 48 red tests this root cause);
    its replacement ``-fps_mode`` exists since ffmpeg 5.1. Probe
    the version once and pick the spelling the binary accepts;
    unparseable versions assume modern ffmpeg.
    """
    v = _ffmpeg_version() if version is None else version
    if v and v < (5, 1):
        return ["-vsync", "vfr"]
    return ["-fps_mode", "vfr"]


def _run_ffmpeg(video: Path, vf: str, out_dir: Path) -> tuple[list[Path], list[float]]:
    """Run ffmpeg with showinfo so each extracted frame has a real timestamp."""
    try:
        proc = subprocess.run(
            ["ffmpeg", "-y", "-i", str(video), "-vf", vf + ",showinfo",
             *vfr_args(), "-q:v", "3", str(out_dir / "frame_%04d.jpg")],
            capture_output=True, text=True, timeout=1800)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"ffmpeg failed on {video.name}: {e}") from e
    files = sorted(out_dir.glob("frame_*.jpg"))
    if proc.returncode != 0 and not files:
        tail = (proc.stderr or "").strip().splitlines()[-3:]
        raise RuntimeError(
            f"ffmpeg could not extract frames from {video.name}"
            + (": " + " ".join(tail) if tail else ""))
    stamps = [float(m) for m in re.findall(r"pts_time:([0-9.]+)", proc.stderr)]
    if len(stamps) != len(files):  # showinfo parsing failed; approximate
        duration = probe_duration(video)
        stamps = [duration * i / max(len(files), 1) for i in range(len(files))]
    return files, stamps


def _single_video_stream(video: Path) -> bool:
    """True only when ffprobe sees exactly one video stream.

    The split-graph fast path addresses ``[0:v:0]`` explicitly, while
    the two-pass path lets ffmpeg pick the best video stream; with a
    cover-art or second video stream those can differ, so multi-stream
    inputs stay on the two-pass path.
    """
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v",
             "-show_entries", "stream=index", "-of", "csv=p=0", str(video)],
            capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    lines = [ln for ln in out.stdout.splitlines() if ln.strip()]
    return out.returncode == 0 and len(lines) == 1


def _extract_split(video: Path, scene_vf: str, sample_vf: str,
                   scene_dir: Path, sample_dir: Path):
    """One ffmpeg decode feeding both branches via ``split``.

    Decoding is the extraction bottleneck on long recordings and the
    two-pass path pays it twice; a single split graph measured ~2x
    faster with byte-identical frames and timestamps on the demo,
    hard and evaluation-corpus recordings. Per-branch timestamps come
    from ``metadata=print`` files (showinfo log lines from two
    branches would interleave unlabelled); the ``metadata=mode=add``
    tag is what makes print emit a record for frames that carry no
    metadata of their own. Paths inside the filter graph are relative
    (cwd = the shared parent) so no filter-arg escaping of user paths
    is needed. Returns None on any failure or count mismatch so the
    caller falls back to the two-pass path, which also produces the
    proper error for corrupt inputs.
    """
    if not _single_video_stream(video):
        return None
    parent = scene_dir.parent
    branches = []
    for vf, d, label in ((scene_vf, scene_dir, "scene"),
                         (sample_vf, sample_dir, "sample")):
        rel = d.name
        branches.append(
            f"{vf},metadata=mode=add:key=rec2sop.branch:value={label},"
            f"metadata=print:file={rel}/stamps.txt[{label}]")
    graph = f"[0:v:0]split=2[a][b];[a]{branches[0]};[b]{branches[1]}"
    try:
        proc = subprocess.run(
            ["ffmpeg", "-y", "-i", str(video.resolve()),
             "-filter_complex", graph,
             "-map", "[scene]", *vfr_args(), "-q:v", "3",
             f"{scene_dir.name}/frame_%04d.jpg",
             "-map", "[sample]", *vfr_args(), "-q:v", "3",
             f"{sample_dir.name}/frame_%04d.jpg"],
            capture_output=True, text=True, timeout=1800, cwd=parent)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    result = []
    for d in (scene_dir, sample_dir):
        files = sorted(d.glob("frame_*.jpg"))
        try:
            stamps = [float(m) for m in re.findall(
                r"pts_time:([0-9.]+)",
                (d / "stamps.txt").read_text(encoding="utf-8"))]
        except OSError:
            return None
        if not files or len(stamps) != len(files):
            return None
        result.append((files, stamps))
    return result[0], result[1]



# Cap both dimensions at 1280 without upscaling: scale=1280:-2
# blew 640px recordings up (wasted tokens, blurrier) and left
# portrait phone captures 1080x2400 (huge payload, tiny text).
SCALE_FILTER = ("scale=w='min(1280,iw)':h='min(1280,ih)'"
                ":force_original_aspect_ratio=decrease"
                ":force_divisible_by=2")


def extract_window_frames(video: Path, center_s: float, out_dir: Path,
                          window_s: float = 2.0,
                          step_s: float = 0.5) -> list[Frame]:
    """Candidate frames around ``center_s`` for evidence refinement.

    One ffmpeg call: fast-seek to ``center_s - window_s``, sample at
    ``1/step_s`` fps for ``2*window_s``. Timestamps are the nominal
    grid (start + k*step_s); fast seek lands on the first frame at
    or after the seek point, so a candidate's true time may be up
    to one source-frame later — well inside the ±2 s anchor
    tolerance this feeds. Returns [] on any failure (caller falls
    back to the sampled keyframe); never raises for a bad window.
    """
    if shutil.which("ffmpeg") is None or center_s < 0:
        return []
    start = max(0.0, center_s - window_s)
    count = int(round(2 * window_s / step_s)) + 1
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("cand_*.jpg"):
        old.unlink()
    try:
        proc = subprocess.run(
            ["ffmpeg", "-y", "-ss", f"{start:.3f}", "-i", str(video),
             "-vf", f"fps=1/{step_s:.3f},{SCALE_FILTER}",
             "-frames:v", str(count), "-q:v", "3",
             str(out_dir / "cand_%04d.jpg")],
            capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return []
    files = sorted(out_dir.glob("cand_*.jpg"))
    if proc.returncode != 0 or not files:
        return []
    # Clamp to the symmetric window: near t=0 the seek start is
    # clamped, and unfiltered candidates would drift up to
    # center+2*window_s.
    return [Frame(f, round(start + i * step_s, 2), "refined")
            for i, f in enumerate(files)
            if start + i * step_s <= center_s + window_s + 1e-6]


def _sampling_plan(duration: float, max_frames: int,
                   sample_interval: float | None) -> tuple[float, float]:
    """(sample_interval, scene_gate) capped at extraction time.

    The old interval was clamped to <=4 s, so a 1-hour recording
    sampled ~900 frames (and the 0.5 s scene gate allowed ~7200)
    onto disk before ``cap_frames`` trimmed to ``max_frames`` after
    dedup. Both branches now scale with duration: samples stay
    within ~1.5x the cap, scene selects within ~4x, however long
    the recording. Short recordings keep the tuned defaults
    (1 s sampling, 0.5 s scene gate). An explicit caller interval
    is honoured as a floor on density only up to the same cap.
    """
    cap_interval = duration / (max_frames * 1.5) if duration > 0 else 1.0
    if sample_interval is None:
        interval = max(1.0, cap_interval)
    else:
        interval = max(sample_interval, cap_interval)
    gate = max(0.5, duration / (max_frames * 4)) if duration > 0 else 0.5
    return interval, gate


# Mean luminance (0-255) below this on every kept frame = blank
# recording. 8/255 is well under any real dark-mode UI (which sits
# at 30+) while catching pure-black / failed-capture footage.
_BLACK_MEAN_MAX = 8.0


def _assert_not_blank(frames: list[Frame], video: Path) -> None:
    """Reject all-black footage before it reaches a paid model call.

    A black/static capture used to sail through extraction and burn
    a vision call to produce one meaningless step. Only fires when
    EVERY kept frame is near-black, so a recording that starts on
    a black splash screen and then shows UI is untouched.
    """
    for fr in frames:
        try:
            with Image.open(fr.path) as img:
                px = img.convert("L").resize((32, 32)).tobytes()
        except OSError:
            return  # unreadable frame: let later stages report it
        if sum(px) / len(px) > _BLACK_MEAN_MAX:
            return
    raise RuntimeError(
        f"{video.name} appears blank/black （纯黑/无画面）: every "
        "extracted frame is near-black, so there is no UI to turn "
        "into steps. Check the recording actually captured the "
        "screen, then re-record")


def extract_frames(video: Path, out_dir: Path, scene_threshold: float = 0.1,
                   min_interval: float = 0.8, max_frames: int = 24,
                   sample_interval: float | None = None) -> list[Frame]:
    """Hybrid extraction: scene changes + periodic sampling, merged & deduped.

    Scene detection alone misses real-UI transitions (sidebar/topbar stay
    constant, so the scene score stays low); periodic sampling alone can
    miss short-lived popups. The union, sequentially deduped, covers both.
    The first frame is always kept. Frames closer than ``min_interval``
    seconds to the previous kept frame are dropped (tames scrolling).
    """
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg not found in PATH; install ffmpeg first")
    if max_frames < 1:
        raise ValueError("max_frames must be at least 1")
    if not 0.0 <= scene_threshold <= 1.0:
        raise ValueError("scene_threshold must be between 0 and 1")
    if min_interval < 0:
        raise ValueError("min_interval must be >= 0")
    # Probe BEFORE touching out_dir, and extract into a staging
    # subdir: a failed run (corrupt video, ffmpeg error) into a
    # directory that already holds a good SOP must not clear its
    # frames/ (F-02). Old frames are swapped out only once the new
    # set is fully materialized.
    duration = probe_duration(video)
    sample_interval, scene_gate = _sampling_plan(
        duration, max_frames, sample_interval)
    out_dir.mkdir(parents=True, exist_ok=True)
    import tempfile
    staging = Path(tempfile.mkdtemp(prefix=".extracting-",
                                     dir=out_dir))
    try:
        return _extract_into(video, out_dir, staging, scene_threshold,
                             min_interval, max_frames, sample_interval,
                             scene_gate)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _extract_into(video: Path, out_dir: Path, staging: Path,
                  scene_threshold: float, min_interval: float,
                  max_frames: int, sample_interval: float,
                  scene_gate: float = 0.5) -> list[Frame]:
    scene_dir = staging / "_scene"
    sample_dir = staging / "_sample"
    for d in (scene_dir, sample_dir):
        d.mkdir(exist_ok=True)
    scale = SCALE_FILTER
    # Time-gate scene selects apart (0.5s on short recordings,
    # scaled up by _sampling_plan on long ones): bounds scene-frame
    # explosion on noisy/camera footage (threshold 0 would otherwise
    # emit every frame to disk and into dedup hashing) without the
    # frame duplication an fps filter would introduce.
    vf = (f"select='(eq(n,0)+gt(scene,{scene_threshold}))"
          f"*(isnan(prev_selected_t)+gte(t-prev_selected_t,"
          f"{scene_gate:.3f}))',"
          f"{scale}")
    sample_vf = f"fps=1/{sample_interval:.3f},{scale}"
    split = _extract_split(video, vf, sample_vf, scene_dir, sample_dir)
    if split is not None:
        (s_files, s_stamps), (p_files, p_stamps) = split
    else:
        # Fallback: two ffmpeg passes decode the same file
        # independently; running them concurrently roughly halves
        # extraction wall time on long recordings (each pass is
        # single-threaded-ish decode + scale). Clear any partial
        # frames the split attempt left behind first.
        for d in (scene_dir, sample_dir):
            for old in d.glob("frame_*.jpg"):
                old.unlink()
        with ThreadPoolExecutor(max_workers=2) as pool:
            scene_job = pool.submit(_run_ffmpeg, video, vf, scene_dir)
            sample_job = pool.submit(
                _run_ffmpeg, video, sample_vf, sample_dir)
            s_files, s_stamps = scene_job.result()
            p_files, p_stamps = sample_job.result()
    merged = sorted(
        [Frame(f, t, "scene") for f, t in zip(s_files, s_stamps)]
        + [Frame(f, t, "sample") for f, t in zip(p_files, p_stamps)],
        key=lambda fr: fr.timestamp)
    frames = cap_frames(enforce_min_interval(dedup(merged), min_interval),
                        max_frames)
    if not frames:
        raise RuntimeError("no frames extracted from video")
    _assert_not_blank(frames, video)
    # Materialize kept frames in staging, then swap into out_dir:
    # until this point a failure leaves the previous frames intact.
    staged: list[Path] = []
    for i, fr in enumerate(frames, 1):
        dest = staging / f"frame_{i:04d}.jpg"
        shutil.copy(fr.path, dest)
        staged.append(dest)
    for old in out_dir.glob("frame_*.jpg"):
        old.unlink()
    result: list[Frame] = []
    for dest, fr in zip(staged, frames):
        final = out_dir / dest.name
        os.replace(dest, final)
        result.append(Frame(final, fr.timestamp, fr.source))
    return result


def cap_frames(frames: list[Frame], max_frames: int) -> list[Frame]:
    """Trim to ``max_frames`` without losing detected scene changes.

    Plain even-spacing can drop the one frame where a popup/menu was
    open — exactly the frame a step needs. Scene frames (real UI
    changes) plus first/last are kept first; remaining slots are
    filled with evenly spaced sample frames. Only when scene frames
    alone exceed the cap do we thin them evenly.
    """
    if max_frames < 1:
        raise ValueError("max_frames must be at least 1")
    if len(frames) <= max_frames:
        return frames
    if max_frames == 1:
        return frames[:1]
    keep = {0, len(frames) - 1}
    keep.update(i for i, fr in enumerate(frames) if fr.source == "scene")
    if len(keep) > max_frames:
        ordered = sorted(keep)
        idx = [round(i * (len(ordered) - 1) / (max_frames - 1))
               for i in range(max_frames)]
        return [frames[ordered[i]] for i in sorted(set(idx))]
    rest = [i for i in range(len(frames)) if i not in keep]
    slots = max_frames - len(keep)
    if slots and rest:
        picks = {rest[round(i * (len(rest) - 1) / max(slots - 1, 1))]
                 for i in range(slots)} if slots > 1 else {rest[len(rest) // 2]}
        keep.update(picks)
        # rounding can collide; top up with the largest time gaps
        while len(keep) < max_frames:
            ordered = sorted(keep)
            gaps = [(frames[b].timestamp - frames[a].timestamp, a, b)
                    for a, b in zip(ordered, ordered[1:])]
            _, a, b = max(gaps)
            mid = [i for i in range(a + 1, b) if i not in keep]
            if not mid:
                break
            keep.add(mid[len(mid) // 2])
    return [frames[i] for i in sorted(keep)]


def enforce_min_interval(frames: list[Frame], min_interval: float) -> list[Frame]:
    if min_interval <= 0:
        return frames
    kept: list[Frame] = []
    for fr in frames:
        if not kept or fr.timestamp - kept[-1].timestamp >= min_interval:
            kept.append(fr)
    # always keep the final frame: it often holds the success state
    if frames and kept and kept[-1] is not frames[-1]:
        kept.append(frames[-1])
    return kept


def _tile_hashes_img(img: Image.Image, cols: int = 4,
                     rows: int = 3) -> list[int]:
    """Per-tile dHashes. A global hash barely moves when the user types
    into one small field on an otherwise static screen (the normal
    case in real recordings — simulated full-screen-change videos hid
    this). Tile hashes localise the change: typing moves one tile a
    lot while idle frames move none."""
    w, h = img.size
    return [_dhash_img(img.crop((tx * w // cols, ty * h // rows,
                                  (tx + 1) * w // cols,
                                  (ty + 1) * h // rows)), 8)
            for ty in range(rows) for tx in range(cols)]


def _tile_hashes(path: Path, cols: int = 4, rows: int = 3) -> list[int]:
    with Image.open(path) as img:
        return _tile_hashes_img(img.convert("L"), cols, rows)


def _hashes(path: Path) -> tuple[int, list[int]]:
    """Global + tile hashes from a single decode (dedup runs over
    every extracted frame; opening the JPEG twice doubled that cost)."""
    with Image.open(path) as img:
        gray = img.convert("L")
    return _dhash_img(gray, 16), _tile_hashes_img(gray)


def _dhash_img(img: Image.Image, size: int = 16) -> int:
    # tobytes(): getdata() is deprecated in Pillow 13 (removed in 14)
    # and its warning polluted stderr, breaking the --quiet contract.
    # The image is mode "L", so bytes are exactly the pixel values.
    px = img.resize((size + 1, size)).tobytes()
    bits = 0
    for row in range(size):
        for col in range(size):
            bits = (bits << 1) | (px[row * (size + 1) + col] > px[row * (size + 1) + col + 1])
    return bits


def _hashes_for(frames: list[Frame]) -> list[tuple[int, list[int]]]:
    """Hashes for every frame, in order, without changing any value.

    The scene and sample branches regularly emit byte-identical
    frames (both keep t=0; a sample tick can land on a scene change),
    so identical bytes hash once. Hashing itself (JPEG decode +
    bicubic downscale per tile) is the dedup bottleneck on long
    recordings and releases the GIL in Pillow, so unique frames hash
    in parallel; the keep/drop walk in ``dedup`` stays sequential
    and sees exactly the values a serial pass would compute. The
    filter/resize semantics are deliberately untouched: measured on
    the corpus, cheaper filters (BOX/BILINEAR/draft decode/nearest
    sampling) all blunt the small-change sensitivity the thresholds
    below were tuned against.
    """
    digests = [hashlib.sha256(fr.path.read_bytes()).digest()
               for fr in frames]
    unique: dict[bytes, Path] = {}
    for digest, fr in zip(digests, frames):
        unique.setdefault(digest, fr.path)
    paths = list(unique.values())
    workers = min(4, os.cpu_count() or 1)
    if len(paths) > 8 and workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            hashed = list(pool.map(_hashes, paths))
    else:
        hashed = [_hashes(p) for p in paths]
    by_digest = dict(zip(unique, hashed))
    return [by_digest[d] for d in digests]


def dedup(frames: list[Frame], hamming_threshold: int = 8) -> list[Frame]:
    """Sequential dedup: drop a frame only if it matches the previous kept
    one. Returning to an earlier screen is a new step, not a duplicate.

    A frame is kept when the global hash moves past
    ``hamming_threshold`` OR any single tile moves past 6 bits
    (localised change: typing, a checkbox, a small popup). Scene
    frames get a much lower bar: ffmpeg already saw a real change.
    """
    kept: list[Frame] = []
    last_hash: int | None = None
    last_tiles: list[int] | None = None
    for fr, (h, tiles) in zip(frames, _hashes_for(frames)):
        if last_hash is None:
            keep = True
        elif fr.source == "scene":
            # ffmpeg saw a change; keep unless truly identical. A
            # small popup/typing change can move the global hash by
            # <=2 while one tile moves a lot — check tiles too.
            tile_max = max(bin(a ^ b).count("1")
                           for a, b in zip(tiles, last_tiles))
            keep = bin(h ^ last_hash).count("1") > 2 or tile_max >= 6
        else:
            tile_max = max(bin(a ^ b).count("1")
                           for a, b in zip(tiles, last_tiles))
            keep = (bin(h ^ last_hash).count("1") > hamming_threshold
                    or tile_max >= 6)
        if keep:
            kept.append(fr)
            last_hash, last_tiles = h, tiles
    return kept
