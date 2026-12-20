# rec2sop

**Turn an operation screen recording into an executable Chinese SOP — not a video summary.**

One nail, done well: *one recording of you doing a task → a numbered,
screenshot-backed step document (Markdown/HTML) a colleague can follow
without watching the video.* Built for admin-console configuration,
software operation, and troubleshooting flows. The AI drafts the steps;
you fix them in the editor in the local web editor — every step stays
traceable to its keyframe and timestamp.

Record yourself doing a task once. rec2sop extracts keyframes, asks a vision
model to reconstruct the operation flow, and writes a Markdown SOP (numbered
steps + matching screenshots + timestamps) you can drop into a wiki, Notion,
or repo. Chinese SOP by default; `--lang` also speaks en/ja/ko/es. Then fix it up in
a local web UI — edit steps, adjust click markers, redact sensitive areas,
export Markdown / HTML / PDF — before you share it. Screenshots carry a
numbered ring marker showing exactly where to click.

[中文 README](README.md) · [Feature status](docs/feature-status.md)

![rec2sop demo: recording on the left, SOP being built on the right](assets/demo.gif)

**Real example (not simulated):** a CC0 tutorial recording (uploading an image to Wikimedia Commons, 119s) turned into a 14-step Chinese SOP by qwen3-vl-plus in ~35s, raw output unedited — [examples/real-wikimedia-upload/](examples/real-wikimedia-upload/)

![Real generated SOP step with click marker](examples/real-wikimedia-upload/screenshots/step-06.jpg)

![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-%3E%3D3.10-blue.svg)

**v0.8.1 Preview (seed)** — early-user release, not 1.0. Honest
scope: the zero-key demo and export chain work today (verified on
Windows + Linux); real-model generation is experimental and step
quality is not yet at "trust it blindly" level — in our human
blind test each recording needed roughly 5-6 edits. The demo GIF
and bundled demo recording are simulated. Seed feedback template:
`docs/seed-feedback.md`.

## Scope (frozen for the first release)

Core path only: CLI one command + local web drag-drop/edit + export
Markdown/HTML/PDF + click markers + redaction + BYOK vision model.
Plugins, standalone API service, desktop shell, browser extension,
batch pipelines and extra languages exist but are **experimental /
roadmap**, not the headline — see `docs/feature-status.md`.
Not for: lectures/talks, meeting summaries, or fully automatic
"perfect SOP" promises (vision models err; that is why editing is
first-class).

## Why

Writing a tutorial by hand means: do the task, screenshot every step, crop,
number, describe, repeat when the UI changes. A recording already contains
all of that. rec2sop turns the recording you would have sent a colleague
("just watch this video") into the document they actually wanted — searchable,
skimmable, and editable when the process changes.

## Quick start

Requires Python ≥ 3.10 and `ffmpeg` in PATH. Not on PyPI yet — install from
source:

```bash
git clone https://github.com/tzq-tzq178/rec2sop rec2sop && cd rec2sop
pip install -e .
```

### Try it in 10 seconds (no API key)

```bash
rec2sop demo -o sop-out
# -> sop-out/sop.md + screenshots/  (bundled simulated recording,
#    placeholder steps, full pipeline, zero key, no network)
# From a source checkout, equivalently:
rec2sop examples/demo.mp4 -o sop.md --mock
```

First run not working? `rec2sop doctor` checks Python, ffmpeg/ffprobe,
Pillow, provider config (env-var names and endpoint host only — never
key values) and output writability, fully offline with a fix per item;
a missing API key is a warning, not a failure, since `--mock` needs none.

### Real run (bring your own key)

Any OpenAI-compatible vision endpoint works:

```bash
export REC2SOP_API_KEY=sk-...
export REC2SOP_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
export REC2SOP_MODEL=qwen3-vl-plus     # any vision model
rec2sop recording.mp4 -o sop.md
```

Or pick a preset with `--provider` (endpoint + default model +
provider key env var wired for you; an explicit provider beats
`REC2SOP_*` env vars, so exporting the Bailian trio first and then
adding `--provider ollama` still keeps frames local):

```bash
rec2sop recording.mp4 -o sop.md --provider anthropic   # ANTHROPIC_API_KEY
rec2sop recording.mp4 -o sop.md --provider ollama      # offline, no key
```

| `--provider` | Endpoint | Default model | Key env | Status |
|---|---|---|---|
| `bailian` (default) | DashScope compatible-mode | `qwen3-vl-plus` | `DASHSCOPE_API_KEY` | **verified** |
| `openai` | api.openai.com | `gpt-4o` | `OPENAI_API_KEY` | experimental |
| `anthropic` | api.anthropic.com (native Messages API) | `claude-sonnet-4-5` | `ANTHROPIC_API_KEY` | experimental |
| `gemini` | Google AI OpenAI-compatible | `gemini-2.5-flash` | `GEMINI_API_KEY` | experimental |
| `openrouter` | openrouter.ai | `openai/gpt-4o-mini` | `OPENROUTER_API_KEY` | experimental |
| `ollama` | localhost:11434 | `qwen2.5-vl` | — (offline) | experimental |
| `custom` | your `REC2SOP_BASE_URL` | your `REC2SOP_MODEL` | `REC2SOP_API_KEY` | any OpenAI-compatible endpoint |

Only `bailian` is verified end-to-end so far; other presets are
wire-format tested (see `docs/feature-status.md` and the per-capability
`docs/provider-capabilities.md` — one interface, unequal capability).
With a local Ollama model the whole thing runs offline.

No static key (corporate SSO, signed requests, a credential broker)?
Point `REC2SOP_AUTH_HOOK=module:function` at your own local callable:
it receives the outgoing request and may inject credentials (and
optionally return its own response reader). It is your code, loaded
only when the env var is set.

Measured cost (qwen3-vl-plus, 2026-12-18, scripted real-app corpus,
one model call per recording; ¥ depends on your provider pricing):

| Recording | Keyframes | Tokens | Wall time |
|---|---|---|---|
| 9s settings flow | 6 | ~6.1k | ~9s |
| 14s meeting booking | 6 | ~6.2k | ~12s |
| 15s expense form | 8 | ~7.9k | ~10s |
| 22s leave wizard | 10 | ~10.0k | ~16s |
| 32s hard simulated | 12 | ~11.8k | — |

## Web UI (drag, edit, annotate, redact, export)

```bash
rec2sop serve            # http://127.0.0.1:8765
rec2sop serve --mock     # zero-key demo mode
```

Drag a recording into the browser (upload progress shown), then fix the
generated steps before sharing: edit titles/details, reorder, delete,
duplicate, add steps, swap the screenshot per step, click a screenshot
in annotate mode to move that step's click marker, and draw redaction
boxes over faces / account names / tokens (pixelated on export,
originals untouched). Before uploading you can also set pre-send
redaction regions (top bar / custom `x,y,w,h`) that are solid-filled
on every keyframe before OCR and the model call. By default the web
UI then shows a **pre-send preview**: the exact keyframes and the
masked subtitle/OCR text that would be sent, with redaction boxes as
overlays — drag to add a box, click to delete, edit the masked text,
then confirm (the first model call) or cancel (temp files deleted,
zero model calls). Edits auto-save in the browser, so a page reload
restores your last SOP while the server is still running. Export as
Markdown (zip with screenshots), standalone HTML, or PDF. Runs fully
locally; your API key stays in server-side env vars, never in the
browser. No key? The UI defaults to mock mode.

![Generated SOP preview](assets/sop-preview.png)

## Options

```
rec2sop <video> [-o sop.md | out-dir] [--mock] [--lang zh|en|ja|ko|es]
                [--provider NAME] [--model ID] [--base-url URL]
                [--template sop|tutorial|checklist|minimal|file]
                [--title TITLE] [--subtitles file.srt] [--no-subtitles]
                [--scene-threshold 0.1] [--max-frames 24]
                [--chunk-frames 0]
                [--min-interval 0.8] [--ocr] [--no-annotate]
                [--pre-redact X,Y,W,H] [--pre-redact-top 0.08]
                [--no-text-redact]
                [--plugin-dir DIR] [--min-quality 70] [--quiet]
rec2sop demo [-o sop-out] [--lang zh] [--quiet]  # bundled offline demo
rec2sop <dir-or-videos...> -o library/ [--jobs 2] [--recursive]  # batch
rec2sop serve [--host 127.0.0.1] [--port 8765] [--mock]
              [--api-token T] [--cors-origin O]
rec2sop desktop [--port 8765] [--mock] [--no-browser]  # serve + open browser
rec2sop doctor [--provider NAME] [-o out-dir] [--json]  # offline setup check
rec2sop check <sop-dir|steps.json> [--min-quality 70]
rec2sop eval <gold.json> <steps.json|sop-dir> [--markdown]
               [--threshold 0.35] [--min-recall 0.9] [--screenshot-tolerance 2.0]
               # recall/precision/order/evidence/screenshot-match vs gold
rec2sop export <sop-dir|steps.json|sop.md> [--format md|zip|html|pdf]
               [-o out] [--template T] [--title T] [--lang L]
               # re-export an existing SOP offline, no model call
```

- **Re-export without re-generating**: `rec2sop export sop-out`
  renders HTML (default), PDF, zip or Markdown from the existing
  `steps.json` + `frames/` — no model call, no web UI. Edit
  `steps.json` wording first and the export honors it (edits to the
  rendered `.md` are not read back); `--template`/`--title`/`--lang`
  override the stored values. Deleted `frames/` = clean exit 2.
  PDF export is page-as-image (rendered pages, text not selectable)
  so CJK layout stays correct with zero extra dependencies.

- `-o sop.md` writes that file plus `sop_screenshots/` beside it;
  `-o out-dir` writes `out-dir/sop.md` + `out-dir/screenshots/`.
- `--mock` runs the whole pipeline with placeholder steps, zero key.
- Progress (`extracting keyframes` → `calling vision model` →
  `rendering SOP`) goes to stderr, so stdout stays machine-readable
  JSON; `--quiet` silences stderr entirely (warnings, `model_calls`
  and `pre_redaction` are in the stdout JSON). Invalid option values (frame caps,
  thresholds, ports, missing subtitle/plugin paths) fail fast with
  exit 2 before any extraction or model call.
- **Long recordings**: raise `--max-frames` and set `--chunk-frames`
  (e.g. `--max-frames 72 --chunk-frames 12`) to split keyframes into
  overlapping segments, one model call each, instead of thinning a
  long flow into 24 frames. Steps are remapped to global frame
  indices, boundary duplicates merged, token usage summed;
  `steps.json` records `model_calls`. Default is a single call.
- **Sensitive regions**: `--pre-redact x,y,w,h` (repeatable,
  normalized) or `--pre-redact-top 0.08` solid-fills fixed regions
  (browser chrome, account corner) on every keyframe *before* OCR
  and the model call; exports inherit the masking. The web UI has
  the same pre-send controls before upload (top-bar shortcut +
  custom regions). Manual regions only — no auto-detection. Boxes
  drawn on screenshots after generation remain export-time and do
  not hide frames from the model.
- **Sensitive text**: subtitle/OCR text is masked *before* the
  model call by default — keys, bearer/JWT tokens, password/token
  assignments, email, CN mobile/ID, URL credentials and private
  IPs become placeholders (`[email]`, `[mobile]`, …) that keep the
  step meaning; counts land in warnings, stdout JSON and
  `steps.json` (`text_redaction`), values are never echoed.
  `--no-text-redact` opts out. Regex shapes only: a secret visible
  in the frames themselves, or shaped differently, still goes.
- `--ocr` adds local tesseract OCR text to the prompt when tesseract is
  installed (optional fallback for small print; skipped otherwise).
  Language packs are probed and fall back gracefully; repeated UI text
  is de-duplicated across frames.
- `--no-annotate` disables the numbered click-point markers drawn on
  screenshots (on by default when the model locates a click target).
- **Narration fusion**: a sidecar `recording.srt`/`.vtt` (or
  `recording.zh.srt`), an embedded subtitle stream (mkv/mp4), or
  `--subtitles file.srt` is aligned to the keyframe timeline and given
  to the model — narration carries intent the pixels don't. The screen
  wins on conflict. `--no-subtitles` disables auto-detection. Audio
  without subtitles? Run any Whisper tool first, pass its `.srt`.
- **Templates**: `--template tutorial|checklist|minimal` or your own
  file with `$title $source $steps $checklist $transcript $date`
  placeholders; `--title` sets the document title.
- **Batch**: pass a directory or several videos; each gets its own
  subdirectory plus `index.md` and `batch-summary.json`. One broken
  recording never sinks the rest. `--jobs` caps parallelism.
- **Quality self-check**: every run scores the result 0–100 (frame
  coverage, duplicates, ordering, thin/vague text, click markers,
  evidence linkage, time gaps) in `steps.json`, the CLI output and
  the web UI. Each step carries an `evidence` block (keyframe
  index/id, timestamp, scene-vs-sample source) binding it to the
  exact frame it came from.
  `--min-quality 70` makes generation exit 3 below the bar (output
  still written) — handy in CI. `rec2sop check` re-scores an existing
  SOP offline. Structural check only; it cannot verify steps match
  the recording.
- **Step verification status**: each step is labelled 已验证 /
  待确认 / 有冲突 / 无依据 (verified / pending / conflict /
  unsupported) by deterministic local checks — evidence binding
  plus entity matching against OCR/subtitle text near the
  evidence timestamp. Evidence-poor steps are flagged for human
  confirmation in the web UI (badge + filter) and exports, never
  silently deleted. Without OCR/subtitles most steps stay
  待确认： binding alone is not verification.
- **Evidence refinement** (opt-in `--refine-evidence`): each
  step's screenshot is re-extracted from the original video
  within ±2 s of its evidence timestamp (frame after the largest
  visual change in the window). No model call. Off by default:
  on the human blind test anchors did not improve (3/22 -> 2/22),
  so sampled keyframes remain the default evidence.
### Experimental (implemented, not yet real-verified)

- **Plugins**: `--plugin-dir ./my-plugins` loads your own local `.py`
  hooks (`transform_steps`, `on_quality`). Opt-in only, never
  downloaded; a crashing plugin is a warning, not a failed run.
- **API service mode**: `serve` doubles as a local API
  (`/api/health`, `/api/openapi.json`, upload/export/quality) with
  optional bearer-token auth and CORS — see [docs/API.md](docs/API.md).
  A browser extension (`extension/`, load unpacked) and PyInstaller
  desktop packaging (`packaging/`, `rec2sop desktop`) ride on it.
- Extra providers and ja/ko/es output: see `docs/feature-status.md`.

## How it works

1. **Hybrid keyframe extraction** — ffmpeg scene-change detection *plus*
   periodic sampling (run concurrently), merged. Scene detection alone
   misses real-UI transitions (sidebar/topbar stay constant, scene
   score stays low); sampling alone can miss short-lived popups. The
   union covers both, and when frames must be capped for long
   recordings, detected scene changes are kept first so the popup
   frame is never the one dropped.
2. **Sequential dedup** — perceptual hash (dHash); a frame is dropped only
   if it matches the previous kept frame, so returning to an earlier
   screen still counts as a new step. A minimum interval tames scrolling.
3. **Step reconstruction** — all keyframes (with real timestamps) go to a
   vision model in one call; the prompt handles scrolling, popups,
   dropdowns, toasts, incremental typing and window switches, and asks
   for each step's click position. Transient endpoint failures
   (429/5xx) retry with backoff.
4. **Merge + render** — duplicate steps are merged, steps sorted
   chronologically, Markdown written with one screenshot per step,
   click markers drawn on the screenshots.

## Validation

- `examples/demo.mp4` — simulated 18s recording (create a meeting note,
  share it): **6/6 steps** recovered, typed text verbatim.
- `examples/hard.mp4` — hard simulated 32s recording (expense report:
  scrolling, dropdown, two similar modals, file-picker window, 15px
  small print, crf-34 compression + blur): **10/10 steps** recovered,
  amounts/dates/document number exact; 2 extra "confirm" steps
  (precision 10/12). Output: `examples/hard-out/sop.md`.

Local pipeline cost is ~1–2s per recording in mock mode
(`docs/BENCHMARKS.md`); keyframe extraction of a 6-minute recording
takes 3.9s (single-decode split graph, down from 8.6s); the model
call dominates. More recipes (narration, templates, batch,
plugins): `examples/README.md`.

- `evaluation/corpus/` — six **scripted real-app captures** (a real
  Tk desktop app driven under Xvfb, recorded with x11grab; not human
  recordings; form, wizard, search-list and delete-dialog flows):
  29 gold steps, recall 100%, precision 85%, order 100%, and
  screenshot match 93% (27/29 matched steps bound to a keyframe within
  2s of the gold anchor; meeting 80%, leave 86%, the rest 100% —
  after evidence-frame rebinding, which spreads steps that shared one
  early frame onto later result frames; the same model output scored
  83% / 24/29 before rebinding, misses showing the action still in
  progress under correct step text)
  via `rec2sop eval`, with one wrong-object step found by manual audit
  that token matching cannot see. Details and failure modes found:
  `evaluation/README.md`.

## Verified scope / known limitations

Verified: short focused recordings (9–32s, one task) of form-style
desktop/web UIs, Chinese SOP output, qwen3-vl-plus. The 100% recall
above is a token-overlap ceiling on six scripted captures — not a
real-user accuracy claim — with one disclosed wrong-object step and
screenshot match at 93% after evidence rebinding (83% before;
remaining misses are still early-biased). Not yet
verified: our own human recordings with cursor trails/animations/
notifications (public-tutorial blind test below is the closest proxy),
long (>3min) or multi-window flows, non-bailian providers live, OCR
path. (Demo/export chain verified on Windows + Linux; real-model
generation on Windows human recordings is not yet verified.)
Human blind test (5 public tutorial clips, 38 gold steps): latest
rerun recall 45% (17/38), precision 47% (17/36), roughly 5-6 edits
per recording — this is the real-world number; scripted-corpus
figures above are a ceiling, and the scripted guard has since
measured 26/29 recall. See `docs/BENCHMARKS.md`.
Always review generated steps in the web UI before publishing — the
model can add a plausible-but-wrong step or misread a label, which is
exactly why editing is built in.

## Privacy

- Keyframes are sent only to the endpoint **you** configure
  (`REC2SOP_BASE_URL`); use Ollama for a fully local run. The CLI
  prints a pre-send notice (frame count, provider/model/host)
  before the model call, and the web UI states it before upload.
- The web UI binds `127.0.0.1` by default and never exposes your key
  to the browser. State-changing API calls require a custom header
  plus a loopback Origin (CSRF guard), so a malicious web page cannot
  spend your model quota through your local server. Binding beyond
  localhost without `--api-token` is refused.
- Web job temp directories (they hold your uploaded recording) are
  deleted on exit, Ctrl+C and SIGTERM; after a crash/SIGKILL/power
  loss the next start deletes leftovers whose owner heartbeat is
  older than 2 hours with the owner process gone; a running
  instance keeps its jobs' heartbeats fresh, so its active jobs
  are never swept (live-pid grace is bounded at 24 hours). Owner markers are written atomically; a corrupt or missing
  marker is not treated as expired -- the directory is kept
  for 24 h from first discovery (recorded reliably, never
  reset by restarts) and only then reclaimed. Retention uses
  wall-clock time: a forward clock jump can end it early and
  a backward jump can extend it -- an accepted residual risk.
- Redact before sharing: draw boxes over faces, account names and
  tokens; those boxes are applied on export, originals stay
  untouched, and they do **not** hide content from the vision model
  (generation happens before editing). To hide fixed regions from
  the model itself, set pre-send redaction before generation (CLI
  `--pre-redact` / web pre-send controls); subtitle/OCR text is
  pre-masked by default (`--no-text-redact` opts out). Use a local model for
  recordings whose frames cannot leave the machine at all.
- Full data flow: `docs/data-flow-and-privacy.md`. Threat model and
  audit log: `SECURITY.md`.

## FAQ

**Does it need an API key?** For real step reconstruction, yes — any
OpenAI-compatible vision model (BYOK). `--mock` runs the full pipeline
with placeholder steps so you can evaluate the flow first.

**What video formats?** Anything ffmpeg reads (mp4/mov/webm/mkv…).
Short, focused recordings (30s–3min, one task) work best.
Portrait phone recordings are scaled to fit 1280px on both axes.

**Which output languages?** Chinese by default; `--lang` supports
zh/en/ja/ko/es (prompt, headings, mock steps and exports localized).
The UI language of the recording doesn't have to match the SOP language.

**Why not just send the video?** Videos aren't searchable, can't be
skimmed, and go stale silently. An SOP can be diffed, edited and
re-exported when the process changes.

## Roadmap

- [x] Core CLI: hybrid extraction, step merge, mock mode, zh/en/ja/ko/es
- [x] Multi-provider BYOK (Bailian/OpenAI/Anthropic/Gemini/OpenRouter/Ollama)
- [x] Narration subtitle fusion (sidecar / embedded / explicit .srt/.vtt)
- [x] Batch mode (directory -> SOP library + index), document templates
- [x] Editable web UI to fix steps before export (Markdown/HTML/PDF)
- [x] Redaction (draw boxes over faces / account areas) before sharing
- [ ] Real-recording hardening (cursor trails, animations, notifications)
- [x] Click-point annotation on screenshots (model-located,
  editable in the web UI)
- [x] Quality self-check + `--min-quality` CI gate, plugin hooks
- [x] `doctor` offline diagnostics, offline `export` re-export,
  pre-send region/text redaction, `--chunk-frames` long recordings
- [x] API service mode (token auth/CORS/OpenAPI), browser extension,
  desktop packaging, security audit pass (`SECURITY.md`)
- [ ] PyPI release

## Contributing

Issues and PRs welcome — see `CONTRIBUTING.md`. Design decisions are
logged in `DECISIONS.md`; please read it before proposing pipeline
changes.

MIT License. See `CHANGELOG.md` for release history.
