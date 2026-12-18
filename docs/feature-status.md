# Feature status

Honest maturity labels. "Verified" = exercised end-to-end with a real
model / real recording. "Experimental" = implemented and unit-tested
(wire format / mock), not yet proven against the real thing.

## Stable (verified)
- CLI pipeline: hybrid keyframe extraction (scene + sampling,
  tile-aware dedup), step reconstruction, merge, Markdown output
- Mock zero-key mode; batch mode; document templates
- `rec2sop export`: offline re-export of an existing SOP
  (md/zip/HTML/PDF from steps.json + frames/, no model call)
- `rec2sop doctor` offline setup diagnostics (Python/ffmpeg/Pillow/
  provider config/output writability; never echoes key values)
- Web UI: upload, pre-send redaction (top-bar + custom regions,
  masked before OCR/model), step editing, click-marker editing,
  export-time redaction boxes,
  Markdown/HTML/PDF export (PDF via Pillow — the only dependency)
- Narration subtitle fusion (sidecar/embedded .srt/.vtt)
- Quality self-check (structural only; cannot verify steps match
  the recording) + `rec2sop check`; `rec2sop eval` gold scoring
  (recall/precision/order, unsupported-step rate, evidence
  coverage, gold-anchored screenshot match — measured 83%, 24/29
  on the committed corpus, executability proxy)
- Pre-send region redaction (CLI `--pre-redact`/`--pre-redact-top`
  and web parity): fixed regions solid-filled before OCR/model,
  exports inherit the masking
- Pre-send text redaction: subtitle/OCR sensitive-looking values
  masked with placeholders before the model call (default on,
  `--no-text-redact` opts out; counts in `text_redaction`)
- Step evidence linkage: every step bound to its keyframe
  (index/id/timestamp/source), recomputed after plugins and web
  frame changes; pre-send privacy notice in CLI + web UI
  (`docs/data-flow-and-privacy.md`, `docs/provider-capabilities.md`)
- Provider: **bailian** (qwen3-vl-plus) — verified on simulated and
  scripted real-app recordings (see `evaluation/README.md`)
- Output languages zh/en — verified; ja/ko/es prompts localized,
  output quality not separately evaluated

## Experimental (unit-tested, not real-verified)
- Long-recording chunking (`--chunk-frames`): implemented and
  unit-tested, not yet corpus-validated on a real long recording
- Providers: openai, anthropic (native Messages API), gemini,
  openrouter — wire-format tests only, no live key run yet.
  ollama — offline preset, not run against a local model yet.
  Any OpenAI-compatible endpoint can be used via `custom`.
- Plugin hooks (`--plugin-dir`, opt-in local Python)
- API service mode (`serve --api-token`, OpenAPI) + browser
  extension (load-unpacked, not in any store)
- Desktop packaging (PyInstaller spec/scripts; `rec2sop desktop`
  verified, packaged binaries not built per-OS yet)
- OCR assist (tesseract optional; not present in the dev environment,
  so the live OCR path is unverified)

## Not yet
- Human-recorded evaluation corpus (scripted real-app corpus exists,
  with gold evidence anchors); human executability
  / task-completion study (only a structural proxy exists)
- Automatic sensitive-region detection (pre-send redaction is
  manual fixed regions: CLI `--pre-redact` / web pre-send controls;
  boxes drawn after generation remain export-time — use mock/local
  model for secrets outside your regions)
- PyPI release; docs site
