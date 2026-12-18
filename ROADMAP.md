# ROADMAP

Where rec2sop is and where it is going. Feature-by-feature verified
vs experimental status lives in `docs/feature-status.md`; release
history in `CHANGELOG.md`.

## Done

- **Core CLI** (v0.1–v0.2): hybrid keyframe extraction (ffmpeg scene
  detection ∪ periodic sampling), sequential tile-aware dedup, real
  timestamps, step merge/sort, BYOK OpenAI-compatible vision endpoint,
  `--mock` zero-key pipeline, zh/en output, optional OCR fallback.
  Simulated validation: 6/6 steps on the demo recording, 10/10 on a
  hard simulated recording (scrolling, dropdown, similar modals,
  15px small print, blur).
- **Web UI** (v0.3): local drag-and-drop upload, editable steps,
  redaction boxes, Markdown zip / standalone HTML / PDF export,
  zero new dependencies.
- **Click markers + robustness** (v0.4): normalized click coordinates
  drawn as numbered rings, editable in the web UI; vision retries
  with backoff, image re-encoding, OCR hardening.
- **Providers, subtitles, batch, templates, i18n** (v0.5):
  bailian/openai/anthropic/gemini/openrouter/ollama/custom presets;
  narration subtitle fusion (.srt/.vtt, sidecar or embedded); batch
  mode with index + summary; document templates; ja/ko/es output.
- **Quality, plugins, API, packaging** (v0.6): deterministic 0–100
  quality self-check with `--min-quality` CI gate and `rec2sop
  check`; opt-in local plugins; token-authenticated API service mode
  with OpenAPI; PyInstaller desktop packaging; MV3 browser
  extension. Pre-release security audit (`SECURITY.md`).
- **Real-app evaluation corpus** (v0.7): six scripted real-app
  captures with gold steps and `rec2sop eval` — 29 gold steps,
  recall 100% / precision 85% / order 100% (qwen3-vl-plus), one
  wrong-object step found by manual audit. See `evaluation/README.md`.
- **Release acceptance** (v0.7.1): every zero-config README/examples
  command verified in a clean venv with an empty environment;
  model-JSON comment repair.
- **Generic auth hook** (v0.8.0 Preview): `REC2SOP_AUTH_HOOK=module:function`
  for setups without a static API key (SSO, signed requests).
- **Multi-perspective hardening** (v0.8.0 Preview): corrupt-input and
  portrait-video handling, model-truncation reporting, malformed
  API payloads -> 400, markdown/PDF export robustness, prompt-
  injection guard. See CHANGELOG [0.8.0].
- **CLI UX + merge precision** (v0.8.0 Preview): stderr progress with
  `--quiet`, argument preflight (exit 2 before work), step-merge
  recall/precision fixes, prompt rule 3c against focus-then-type and
  success-display redundancy (corpus re-run pending).
- **Evidence / eval / privacy round** (v0.8.0 Preview, external-review
  driven): every step bound to its keyframe (`evidence` block:
  frame index/id, timestamp, scene-vs-sample source; recomputed
  after plugins and web frame changes, never model-supplied);
  `eval` extended with unsupported-step rate, evidence coverage,
  gold-anchored screenshot match (n/a without anchors) and a
  structural executability proxy (explicitly not human task
  completion); pre-send privacy notice in CLI + web UI, threat
  model in `docs/data-flow-and-privacy.md`; provider capability
  matrix in `docs/provider-capabilities.md`.

- **Offline re-export** (v0.8.0 Preview): `rec2sop export` renders
  md/zip/HTML/PDF from an existing SOP's `steps.json` + `frames/`
  (stored lang/title/source as defaults, hand edits honored) —
  no model call or web UI needed for a PDF or a new template.
- **First-run diagnostics** (v0.8.0 Preview): `rec2sop doctor` —
  offline ok/warn/fail checks for Python, ffmpeg/ffprobe, Pillow,
  provider config (env names + endpoint host only, never key
  values), output writability, zero-key mock path; missing key =
  warn (exit 0), any fail = exit 1.

## Next

- [ ] Output-overwrite policy: today `-o` refuses to overwrite
      inputs and warns when replacing a non-SOP `.md` / existing
      export target, but still overwrites (rerun workflow). Decide
      whether a `--force` gate is worth the friction before v1.0.
- [ ] Web service mode hardening beyond local use: per-IP rate
      limiting / concurrent-upload cap (today: token auth, body
      caps, idle timeout, job eviction). Only if serve-beyond-
      localhost becomes a promoted use.

- [ ] Human-recorded evaluation segments (≥2; cursor trails,
      animations, notification noise) — the main gap between the
      scripted corpus and real-world claims.
- [ ] Corpus → 20 segments (more apps, longer flows) before v1.0.
- [ ] Verify each non-Bailian provider with a real key, then promote
      from experimental (`docs/feature-status.md`).
- [ ] Click-marker accuracy measured on real recordings.
- [ ] Live OCR path verification (tesseract present).
- [ ] PyPI release; documentation site.
- [x] Long recordings: chunked model calls (`--chunk-frames`,
      1-frame overlap, global remap, usage summed) instead of one
      call per recording. Corpus validation on a real >3 min
      recording still pending; multi-window remains open.
- [x] Gold evidence anchors (`timestamp_s`) for the existing corpus
      segments (frame audit, ±1 s): screenshot match measured at
      83% (24/29, 2 s tolerance), misses systematically early
      evidence frames. Recorder now stamps exact anchors.
- [ ] Human executability study: a reader who never saw the video
      follows the SOP; record task completion + human edit time.
      (The `executability_proxy` metric is structural only.)
- [ ] Event-driven frame selection (click/window-change events +
      time-window fill) — only if it beats the current hybrid
      scene+sample extraction on the gold corpus; complexity must
      earn its keep.
- [ ] Operation state-chain step model (pre-state → action →
      post-state) as an internal representation, evaluated against
      the current flat step list before any prompt/schema change.
- [x] Pre-send text redaction: subtitle/OCR sensitive-looking
      values masked with placeholders before the prompt is built
      (default on, `--no-text-redact` opts out, counts recorded;
      regex shapes only, frame-visible secrets still go).
- [x] Pre-send redaction, manual regions (`--pre-redact x,y,w,h`,
      `--pre-redact-top`; web UI pre-send controls / API
      `pre_redact` + `pre_redact_top`): solid-filled on keyframes
      before OCR / model call, recorded in `steps.json` / job
      payload. Automatic local detection remains open.
