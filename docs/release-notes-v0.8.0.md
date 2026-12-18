# rec2sop v0.8.0 Preview — release notes

First public release, as a Preview for early users. Not v1.0:
human recordings (zero so far) and non-Bailian providers are not
yet verified live (see Validation). The demo GIF/recording are
simulated.

## rec2sop v0.8.0 Preview — recording in, SOP out

**rec2sop turns a screen recording into a step-by-step SOP with
screenshots.** Record a task once; get numbered steps with matching
screenshots, timestamps and click markers as Markdown you can drop
into a wiki, Notion, or repo. Chinese by default; `--lang` also
speaks en/ja/ko/es.

![demo](../assets/demo.gif)

### Highlights

- **One command**: `rec2sop recording.mp4 -o sop.md`; a directory
  becomes a batch SOP library with an index.
- **Zero-key demo**: `rec2sop demo` runs the bundled simulated
  recording through the full pipeline with placeholder steps (the
  demo ships inside the wheel, works from any directory, no key, no
  network); `--mock` does the same for your own recording. A
  missing/corrupt demo asset errors explicitly and never falls back
  to a real provider call.
- **Local-server hardening**: every state-changing API call needs a
  custom header + loopback Origin (CSRF guard — a malicious web page
  cannot spend your model quota), creation is rate-limited,
  non-loopback binds without a token refuse to start, web temp job
  directories are deleted on exit/signals and swept after crashes,
  and error messages never echo paths/filenames. Pillow 13 is
  supported (CI runs Pillow 10.x and 13.x lines).
- **Multi-provider BYOK**: `--provider bailian|openai|anthropic|
  gemini|openrouter|ollama|custom` (Anthropic via its native
  Messages API; Ollama fully offline). Only `bailian`
  (qwen3-vl-plus) is verified live; the rest are wire-format tested
  and labelled experimental in `docs/feature-status.md`.
- **Editable web UI** (`rec2sop serve`): drag in a recording, fix
  steps, move click markers, draw redaction boxes over faces /
  account names / tokens, export Markdown zip / standalone HTML /
  PDF. Fully local; your key never reaches the browser.
- **Narration fusion**: sidecar/embedded `.srt`/`.vtt` subtitles are
  timeline-aligned into step generation (screen wins on conflict).
- **Quality self-check + eval**: every run scores itself 0–100
  (structural only, disclaimer included); `--min-quality` gates CI;
  `rec2sop eval` measures recall/precision/order against a gold SOP.
- **Hybrid keyframe extraction**: ffmpeg scene detection ∪ periodic
  sampling + tile-aware sequential dedup — built for real UI where
  the sidebar never changes but a popup lives for one second.
- **Pre-send redaction**: `--pre-redact x,y,w,h` / `--pre-redact-top`
  solid-fill fixed regions on every keyframe *before* OCR and before
  the model call (web UI has the same controls); subtitle/OCR text
  is masked by default too — API keys, tokens, emails, CN mobile/ID
  numbers become semantic placeholders (`[email]`, …) before the
  prompt is built (`--no-text-redact` opts out). Regions are
  user-specified; there is no automatic sensitive-region detection.
- **Long recordings**: `--max-frames 72 --chunk-frames 12` splits
  keyframes into overlapping chunks, one model call per chunk,
  merged into a single step list.
- **Offline re-export**: `rec2sop export sop-out --format pdf|html|zip|md`
  re-renders an existing SOP from `steps.json` + `frames/` — edit the
  wording, change template/title/language, no model call, no web UI.
- **`rec2sop doctor`**: offline first-run diagnostics (Python,
  ffmpeg/ffprobe, Pillow, provider, credentials, output dir) with a
  fix hint per warning — no network request, no key used.

### Validation (honest numbers)

- Simulated 18s demo: **6/6 steps**, typed text verbatim.
- Hard simulated 32s expense report (scrolling, dropdown, two
  similar modals, file picker, 15px small print, blur): **10/10
  steps**, amounts/dates/document number exact, precision 10/12.
- Six **scripted real-app captures** (real Tk desktop app under
  Xvfb + x11grab; form / meeting / settings / two-page leave
  wizard / inventory search-list / todo delete-dialog — not human
  recordings): **29 gold steps, recall 100%, precision 85%,
  order 100%, screenshot match 83% (24/29 within 2s of the gold
  anchor)** (qwen3-vl-plus), one wrong-object step found by
  manual audit. Cost ~6–10k tokens and ~8–16s wall per 9–22s
  recording. Details: `evaluation/README.md`.
- Not yet verified: human recordings (cursor trails, animations,
  notifications), long/multi-window flows, non-Bailian providers
  live, OCR path, click-marker accuracy on real apps.
- 251 unit tests pass (`python -W error::DeprecationWarning
  -m unittest discover -s tests`, Pillow 10.2 locally; CI also
  runs the Pillow 13 line);
  zero-config README commands (`--version`, `doctor`, `--mock`
  demo, `check`, `eval`, `export`, `serve --mock`, no-key error
  path) re-run for real on 2026-12-18, all exit as documented.
  Keyframe extraction of a 6-minute recording: 3.9s (single-decode
  split graph, down from 8.6s; kept frames byte-identical).

### Install

```bash
git clone https://github.com/tzq-tzq178/rec2sop rec2sop && cd rec2sop
pip install -e .        # Python >= 3.10 + ffmpeg in PATH
rec2sop demo -o sop-out                     # zero-key offline demo
```

### Known limitations

- Always review generated steps before publishing; the model can
  add a plausible-but-wrong step or misread a label — the editor
  exists for exactly that.
- Pre-send redaction covers only the regions you specify and the
  text shapes the regexes know; a secret visible elsewhere in a
  frame still reaches the model. For sensitive screens, combine
  `--pre-redact` with a local model (Ollama).
- PDF export renders pages as images (text not selectable) in
  exchange for zero extra dependencies and correct CJK.
- Desktop packaging and the browser extension are load-unpacked /
  build-it-yourself, not store-distributed yet.

MIT License.
