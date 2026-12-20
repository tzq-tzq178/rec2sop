# Changelog

All notable changes to rec2sop. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/).

## [0.8.2] - 2026-12-21

信任轮 + 中文优先 README + 新人上手三处修复 + prompt 步选择。没有新功能，只做「让第一次用的人信得过、看得懂」。

### 信任轮
- 真实示例上首页：CC0 教学录屏（上传图片到 Wikimedia Commons，119 秒）经 qwen3-vl-plus 约 35 秒生成 14 步中文 SOP，原始输出未润色，`examples/real-wikimedia-upload/`；盲测真实口径召回 45%/精确 47%/每段改 5-6 处，脚本语料 100% 只是上限。
- 显式 `--provider` 不被其他 provider 环境变量顶掉；`--provider custom` 缺 base URL 直接报错，不再静默回退百炼。
- Mock 占位稿不评分（score 0、无等级）；重复步骤说明扣分。
- Web 预览失败隔离：瞬态读视频失败自动重试，失败只影响本次预览。
- CLI 诊断人话化：未知子命令列可用命令；纯音频/全黑/只读目录/重复视频/覆盖已有 SOP/export 漏扩展名均有中文说明和下一步。
- 网络与服务：连接重置重试、120 秒超时、跨主机重定向剥凭据头、非本机监听强制长 token、GET 认证失败限流。

### 中文优先 README
- `README.md` 改中文默认，英文移到 `README.en.md`，旧 `README.zh-CN.md` 保留跳转页。

### 新人上手三处修复
- Web 坏文件报错去掉 `<path>` 泄漏，中文原因+下一步；格式列表统一。
- 步骤状态与质量自检文案全部中文化。
- README 增加 Windows PATH 提示（`python -m rec2sop`）。

### Prompt 步选择
- 生成 prompt 五语新增 3f 时间轴覆盖自检、3g 瞬态弹窗豁免合并、3h 步数预算。盲测复跑未涨出噪声，不宣称质量提升。

## [Unreleased]

### Added
- Web UI P0 (UI/UX audit): quality shown as three separate
  dimensions -- structure score, machine content status, human
  review -- so a high structure score no longer reads as content
  verified; export pre-check lists pending/conflict/unsupported/
  unreviewed/sensitive/invalid-structure risks and exports as a
  `sop-draft.*` only after explicit confirmation. Snapshot undo/
  redo (buttons + Ctrl+Z) covers delete/merge/split/clear
  redaction/apply-all/sort/text/marks and overwriting the current
  task (unexported edits prompt first). Redact/annotate modes are
  mutually exclusive radios. Machine four-state and
  `human_reviewed` are stored and shown separately (edit clears
  both; quality self-check never overwrites either). Toolbar
  checkbox CSS and mobile overflow fixed.

### Fixed
- Batch same-name recordings (guard probe): `a/demo.mp4` +
  `b/demo.mp4` produced two identical `demo.mp4` lines in
  index.md and identical warning prefixes, so neither SOP nor
  warning could be told apart. Batch labels (index, progress,
  warnings, failure line) now add just enough parent directories
  to disambiguate (`a/demo.mp4` vs `b/demo.mp4`, walking up when
  parents also collide) and never show the full path.
- Doubao b8fa4b5 rerun trio: `_record_first_seen` readers retry
  briefly on a freshly modified empty/partial sidecar instead of
  falling back to its mtime (N-01 concurrent flaky); first-step
  up / last-step down buttons render disabled (R-05); clearing
  redactions announces the undo path (R-04 tail).
- Config whitespace (guard probe): a whitespace-only `--model` /
  `REC2SOP_MODEL` and a base URL with a space in the host used to
  pass the pre-extraction probe and fail only at the paid model
  call; both are now rejected up front (URL never echoed), doctor
  flags the same two cases, and copy-paste padding around provider
  / model / base URL / API key values is stripped instead of
  erroring or 401ing.
- Web export (B-01, Windows acceptance): the Markdown zip's
  source-video line was always empty -- the export handler never
  passed `source=` and jobs did not retain the upload name. The
  bare filename now travels upload/preview -> confirm -> job ->
  exporter (directory parts stripped).
- Test harness Windows compatibility (14 reds in the Windows
  acceptance run, all harness POSIX assumptions): CLI diagnostic
  helpers inherit the ambient environment (system PATH carries
  ffmpeg) with UTF-8 pinned on both sides instead of a stripped
  POSIX env that produced cp936/UTF-8 decode mismatches; the
  atomic-marker concurrency test retries the transient Windows
  `os.replace` PermissionError window; the SIGTERM shutdown test
  is POSIX-only (Windows graceful exit is console CTRL_C).
  Not yet re-verified on a real Windows machine.
- Security audit R1 follow-up 4: a huge-int timestamp in a
  sidecar or owner marker (float conversion OverflowError) is
  judged invalid like other corrupt timestamps instead of
  crashing the sweep.
- Security audit R1 follow-up 3: sidecar `first_seen` and
  marker `heartbeat` timestamps are validated -- NaN/Infinity,
  negative, non-number and far-future values are treated as
  corrupt records (kept on sidecar-mtime evidence), never as
  expired, so a poisoned age comparison cannot reclaim a job.
- Security audit R1 follow-up 2: corrupt and missing owner
  markers now share one recovery rule -- retention runs 24 h
  from first discovery (O_EXCL sidecar record, never reset by
  restarts or concurrent instances), never from directory age;
  a corrupt discovery record is not rewritten and a failed
  record keeps the directory. Wall-clock jumps remain an
  accepted residual risk (forward jump ends retention early,
  backward jump extends it).
- Security audit R1 follow-up (F-01/F-02): owner markers are
  written atomically (temp file + os.replace) so a concurrent
  sweep never reads a half-written marker; a corrupt or missing
  marker no longer counts as expired -- the directory is kept,
  first discovery recorded, and reclaimed only after a bounded
  24 h recovery window with no recent marker write.
- Security audit R1: a second instance's startup sweep no longer
  deletes a running instance's active job after long browser-only
  editing. The owner refreshes job heartbeats every minute;
  stale-heartbeat dirs with a live owner pid get a bounded 24 h
  grace (never permanent, so PID reuse cannot retain a directory
  forever), dead-owner leftovers still sweep after 2 h.
- Seed audit fixes: evidence binding requires complete evidence
  (missing/zero-frame/inf timestamps unsupported, three-timestamp
  cross-check), raw_frame_index kept when model frame index is
  corrected, current-frame hard-slot conflict wins over neighbour
  hits, quality grade capped by evidence coverage, editing a step
  invalidates its verified status and quality score, export holds
  an in-use lease against eviction, deletion reports truthfully.
- Preflight recording warnings (no audio track, low resolution,
  short/long recording, low frame rate, portrait) now follow the
  SOP language: Chinese by default instead of always English.
- `--ocr` help no longer claims tesseract-only; it names the
  RapidOCR pip backend too. `rec2sop demo` now accepts `--ocr`
  (still zero-key/offline) instead of rejecting it.
- Output-path errors are caught before extraction and any model
  call, naming the blocking path in the SOP language: `-o` pointing
  at (or under) an existing file, a `screenshots`/`frames` file
  blocking the output directory, or `sop.md` being a directory used
  to fail only at write time with a raw errno (after a paid model
  call in a real run); `export -o` under a file raised a traceback.
- Input-path errors now name the offending path and follow the SOP
  language: a typo'd path next to valid recordings warns instead of
  being silently dropped, an empty directory says so (with a
  `--recursive` hint when recordings sit in subdirectories), and a
  plainly non-video file (`.txt`, `.png`, ...) is rejected up front
  instead of failing inside ffmpeg with its raw English message.

## [0.8.1] - 2026-12-18

Seed Preview: four-state step status, RapidOCR optional OCR
backend (`pip install rapidocr-onnxruntime`, no system tesseract
needed), ffmpeg 9.1 compatibility, mock accounting fixes.

### Added
- RapidOCR backend for `--ocr` when tesseract is absent.
- Four-state step verification status （已验证/待确认/有冲突/
  无依据）: deterministic evidence binding + entity matching
  against OCR/subtitle text near the evidence timestamp.
  Evidence-poor steps are flagged for human confirmation (web UI
  badge + status filter, ⚠️ markers in Markdown/HTML/PDF exports,
  `status`/`status_reasons` in steps.json, distribution in the
  quality report), never silently deleted. Without OCR/subtitles
  most steps honestly stay 待确认.
- Evidence refinement, opt-in `--refine-evidence`: re-extract
  each step's screenshot within ±2 s of its evidence timestamp.
  Measured on the human blind test it did not improve anchors
  (3/22 -> 2/22), so sampled keyframes remain the default.

### Fixed
- Mock runs no longer count as model calls (`model_calls: 0`,
  new `mock_calls`) and log "generating mock steps" instead of
  "calling vision model" (Doubao Windows re-verification).
- Lenient JSON repair now also fixes invalid backslash escapes
  in model output (a narration-segment run died on this).
- test_v076 symlink cases skip when the OS forbids symlinks
  (Windows without Developer Mode); web test modules clean up
  their %TEMP% job dirs in tearDownModule.

### Fixed
- ffmpeg 9.1 compatibility (Windows acceptance 2026-12-18, Bob's
  machine, Doubao-run): `-vsync vfr` was removed upstream and broke
  the zero-key demo (exit 1; 43 of 48 red tests). Frame extraction
  now probes `ffmpeg -version` once and uses `-fps_mode vfr` on
  ffmpeg >= 5.1, falling back to `-vsync vfr` only on older
  binaries. CI gains a windows-latest + ffmpeg job (NOT RUN until
  first push). `doctor` warns when optional tesseract is missing.
  Test global-state leaks in test_v060/test_v061 fixed (web token /
  CORS / bind host now reset in tearDown).

### Changed
- Anti-fabrication prompt rule 3e (all five languages): only
  actions/objects/values visible in frames or subtitles; never
  move a later action into an earlier step; entities (cell
  addresses, ids, amounts) copied exactly or omitted, never
  guessed; a recording that ends mid-task must say so instead of
  inventing completion. Blind re-run at the default 24 frames:
  38 generated (gold 38), recall 58%, precision 58% (was 61%/55%
  in the granularity round; per-segment variance is large).
  Denser auto-sampling (~1 frame/4 s, 45 frames on 3 min) was
  tried and reverted: screenshot anchors 3/22 -> 6/22 but
  precision 58% -> 47% at +69% tokens — generation density trades
  precision for anchors; the anchor fix belongs in evidence
  re-extraction, not in frames sent to the model. Scripted corpus
  guard this round: recall 26/29, precision 26/28, entity 34/36
  (leave/meeting segment flips; see evaluation/README.md).

### Changed
- Step-granularity hardening from the human blind test (5 clipped
  public tutorials, 38 gold steps; baseline 59 generated, recall
  47%, precision 31%): prompt rule 3d in all five languages (one
  user intent per step, merge same-goal micro-actions,
  navigation/waiting/view-result not steps unless a key decision
  dialog; distinct fields / Next / final submit stay separate) and
  a deterministic fold of adjacent outcome restatements
  （查看X结果/确认X完成/等待X完成， decision dialogs excluded).
  Blind re-run: 42 generated, recall 61%, precision 55%.
  Scripted corpus guard: recall 100%, precision 94% -> 100%
  (29/29), entity 38/40. See evaluation/README.md.

### Changed
- Result-axis prompt hardening (all five languages): step detail must
  state the visible outcome (success message verbatim / status /
  reference number / list change), submit/confirm/query/save/delete
  steps may not end at "提交表单", and no visible outcome must be
  stated explicitly instead of inventing success. Click points are
  now mandatory for action steps (position at action time, even if
  the element vanished from the result frame) and the click field
  may not be omitted. Quality self-check flags `missing_result`
  (omission category, score-capped) and counts action steps without
  click markers. Live corpus re-run (6 calls, 45,221 tokens):
  result axis 8/11 -> 10/11, entity 35/40 -> 37/40, precision
  91% -> 94%, screenshot match unchanged 26/29, recall 100%; click
  markers regressed 17/32 -> 9/31 (leave flipped 8/9 -> 0/9 and
  stayed 0 with the click wording reverted, so segment-level
  omission is model instability, now surfaced by the quality
  check). See evaluation/README.md.

### Measured
- Fresh corpus re-run with the result-frame prompt + evidence
  rebinding (qwen3-vl-plus, 6 calls, 44,027 tokens): precision
  85% → 91%, entity accuracy 34/40 → 35/40, screenshot match
  24/29 → 26/29 live (offline rebinding of old output was 27/29;
  meeting's shared frame successor exceeds the 4 s cap). The
  2号→3号会议室 misread persists and is caught as the single
  entity conflict; click markers 17/32. See evaluation/README.md.

### Fixed
- Chunked long-recording runs no longer keep navigation
  restatements of the overlap frame ("进入X页面" / "切换至X页面"
  bound to local frame 1 of chunks after the first). Found by the
  first real chunked validation: a constructed 9.8 min / 58-step
  video (corpus clips ×2 rounds, slowed 3.5×) scored recall
  51/58 (88%) chunked vs 7/58 (12%) single-call thinned to
  24 frames; 5 of 14 extra steps sat on chunk-boundary frames.
  The filter lifts that run's precision 78.5% → 80.9% offline.
  See docs/BENCHMARKS.md.

### Added
- Web pre-send preview: upload/demo first extracts keyframes and
  masks subtitle/OCR text without calling the model, then shows
  exactly what would be sent — frames with redaction boxes as
  overlays (drag to add, click to delete), masked cue/OCR text
  editable in place, sensitive-hit chips (`已脱敏 kind ×n`, residual
  shapes with masked samples). Confirm applies the edited
  boxes/text and makes the first model call; cancel deletes the
  temp dir with `model_calls: 0`. New endpoints
  `POST /api/preview`, `POST /api/demo/preview`,
  `GET/DELETE /api/previews/{id}`,
  `POST /api/previews/{id}/confirm`, all behind the existing CSRF
  guard; bad confirm payloads are 400 before any model call and
  keep the preview alive. Pipeline split into `prepare_send` /
  `generate_from_prepared` (originals unmasked until confirm, so
  removing a box really un-masks). Preview is on by default in the
  UI, one checkbox to skip.
- Text redaction now also masks narration shapes
  `密码是 X` / `password is X` (previously only `密码=X`).
- Entity-level eval metrics (`rec2sop eval`): matched pairs now
  check salient entities by slot (dates, codes, amounts,
  number+unit, CJK value phrases) — `entity_accuracy`,
  `entity_conflicts` (gold slot value replaced by a different
  generated value = wrong object), plus per-axis
  action/object/result accuracy and `evidence_unsupported_rate`.
  On the committed corpus: entity accuracy 34/40 (85%), exactly
  one conflict — the known 选择2号→3号会议室 misread that
  token-overlap recall (100%, similarity 0.96) cannot see.
  Heuristic text matching, not semantic judgement.
- Quality self-check error categories: issues are grouped into
  漏步 / 对象/动作含糊 / 无证据 / 截图错配 / 敏感漏遮 next to the
  legacy total score (Web badge + JSON `error_categories`);
  sensitive-looking text in step wording is now scanned (masked
  samples only) and deducted.
- Edit-preservation regression test: generate -> edit
  title/detail/screenshot/redaction/click -> save -> reopen ->
  export md/html/pdf, asserting user edits survive every hop.

### Changed
- Evidence-frame rebinding: the model binds steps to the frame
  where the action starts, so consecutive steps shared one early
  frame and screenshots showed half-typed fields (corpus
  screenshot_match 83%, 24/29, misses biased early).
  `attach_evidence` now spreads shared-frame steps monotonically
  onto later result keyframes, capped at 4 s (one maximum sampling
  period) from the model's chosen frame, keeping the original as
  `evidence.model_frame_index`; the generation prompt (all five
  languages) now asks for the result frame. Applied to the
  committed corpus results — same model output, no re-run —
  screenshot_match moves 24/29 -> 27/29 (93%): meeting 40% -> 80%,
  leave 71% -> 86%, no segment regresses. Scripted corpus only;
  human recordings still zero, and a fresh model run with the new
  prompt is not yet measured.

## [0.8.0] - 2026-12-18

Preview release (not 1.0): external-audit hardening round plus the
previously unreleased work below. Human-recorded validation is
still pending; see README "Verified scope".

### Added
- Bundled offline demo: the simulated demo recording ships inside
  the wheel (`rec2sop/assets/demo.mp4` via `importlib.resources`),
  `rec2sop demo` runs it through the mock pipeline with zero key
  and no network, and the Web Demo works from a clean install in
  any directory. A missing/corrupt demo asset errors explicitly —
  it never falls back to a real provider call.
- CSRF guard on every state-changing `/api/*` call: custom header
  `X-Rec2SOP-Request: 1` + URL/IP-parsed loopback Origin for the
  exact server port (`localhost`/`127.0.0.1`/`[::1]` equivalent)
  or the one exact configured `--cors-origin`, plus fetch-metadata
  checks; cross-site forms and no-cors fetches get 403 before any
  job/model call. Rate limits (creation 30/min, other mutations
  240/min), max 2 concurrent creations, and non-loopback binds
  without `--api-token` now refuse to start (fail-closed).
- Web temp-job lifecycle: directories carry an owner marker
  (pid + heartbeat) and are deleted on exit/Ctrl+C/SIGTERM,
  delete/eviction and task failure; SIGKILL/crash/power-loss
  leftovers are swept at next startup after the 2 h retention,
  never deleting another running instance's active job.
- Faster keyframe extraction (performance round, output unchanged):
  scene + sample branches now share one ffmpeg decode via a `split`
  filter graph (per-branch `metadata=print` timestamp files) instead
  of decoding the recording twice in parallel passes; any failure,
  timestamp-count mismatch, or multi-video-stream input falls back
  to the previous two-pass path. Dedup hashing runs in parallel over
  unique frames (byte-identical scene/sample frames hash once) with
  the sequential keep/drop walk and hash semantics untouched —
  cheaper hash filters (BOX/BILINEAR/draft decode/nearest sampling)
  were measured and rejected: they blunt the small-change
  sensitivity the dedup thresholds were tuned against. Verified
  byte-identical kept frames vs the old path on demo/hard/all six
  corpus recordings; extraction of a 6-minute recording dropped
  8.6 s → 3.9 s (demo 18 s: 1.0 s → 0.6 s) on the dev sandbox.
- Gold evidence anchors for all six evaluation segments (frame audit
  of the recordings, ±1 s, `anchor_source` recorded per gold file):
  `screenshot_match` is now measured on the committed corpus —
  83% (24/29 matched pairs within the 2 s tolerance; meeting 40%,
  leave 71%, the rest 100%). Misses bind steps to keyframes where
  the action is still in progress, so screenshots can show
  half-typed fields under correct step text. `tools/record_corpus.py`
  stamps exact `timestamp_s` at action completion for future
  segments (pre-captured stamps for dialog/wizard steps).
- `rec2sop export <sop-dir|steps.json|sop.md>`: offline re-export of
  an existing SOP as Markdown/zip/standalone HTML/PDF from
  `steps.json` + `frames/`. CLI generation writes Markdown only and
  the other formats used to require the web UI plus a fresh (paid,
  nondeterministic) model run; now wanting a PDF, a different
  template/title, or honoring hand edits to `steps.json` costs no
  model call. Stored `lang`/`title`/`source` are recorded in
  `steps.json` from now on and used as export defaults (older files
  fall back to zh); transcript appendix included in HTML/PDF and via
  `$transcript` in md/zip templates. Missing frames / malformed
  steps exit 2 with a re-run hint.
- Pre-send text redaction: subtitle/OCR text no longer reaches the
  model verbatim. Sensitive-looking values (API keys, bearer/JWT
  tokens, password/token assignments, email, CN mobile/ID, URL
  credentials, private IPs) are replaced with semantic placeholders
  (`[email]`, `[mobile]`, …) before the prompt is built — on by
  default in CLI, batch and web; `--no-text-redact` opts out.
  Counts (never values) in warnings, the pre-send notice, stdout
  JSON, `steps.json` and the web job payload (`text_redaction`);
  the exported transcript inherits the masking and no longer
  re-triggers the post-generation scan. Deterministic regexes
  only: differently-shaped secrets and frame-visible text still go.
- User-simulation sweep (every feature exercised as a first-time
  user: doctor, mock in 5 languages, all templates, chunking,
  pre-redaction, subtitles, OCR-absent, batch, check/eval, plugin,
  web upload/edit/export md/html/pdf, api-token auth, invalid-input
  battery): 54/54 + web flow pass. Fixes from the sweep: CLI stdout
  JSON now carries `warnings`, `model_calls` and `pre_redaction`
  (batch JSON carries prefixed warnings), and `--quiet` truly
  silences stderr (warnings remain available in the JSON).
- Pre-send redaction (CLI): `--pre-redact x,y,w,h` (repeatable,
  normalized coordinates) and `--pre-redact-top FRAC` solid-fill
  fixed regions on every keyframe before OCR and before the model
  call — export-time web-UI redaction cannot un-send a frame.
  Exports inherit the masking; the pre-send notice discloses the
  region count; boxes + frames masked are recorded in
  `steps.json`. Regions are user-specified (no automatic
  sensitive-region detection); bad specs exit 2 before extraction;
  batch mode passes through.
- Pre-send redaction (web UI parity): upload-page controls (top-bar
  shortcut + custom normalized `x,y,w,h` regions, remembered in the
  browser) and API params `pre_redact` (repeatable/`;`-separated) +
  `pre_redact_top` reuse the CLI pipeline — frames are solid-filled
  before OCR/model, steps/exports inherit, job payload records
  `pre_redaction`. Bad regions are 400 before the upload body is
  read and never reach the model. Boxes drawn after generation are
  now labelled export-time redaction everywhere (UI, privacy notice,
  docs) to keep the two kinds distinct.
- Chunked model calls for long recordings: `--chunk-frames N`
  splits keyframes into 1-frame-overlap segments (one call each,
  segment note in all five prompt languages, transcript/OCR sliced
  per segment), remaps steps to global frame indices with
  in-chunk clamping, merges boundary duplicates, sums token usage
  across calls, and records `model_calls` in `steps.json`. Pair
  with a raised `--max-frames` (e.g. 72/12); default unchanged
  (single call). Not yet corpus-validated on a real long recording.
- `rec2sop doctor` first-run diagnostics (fully offline, no network
  request, no key used): Python version, ffmpeg/ffprobe on PATH +
  versions, Pillow import/version, provider configuration (env-var
  names and endpoint scheme/host only — key values, URL credentials
  and auth-hook specs are never echoed), output-directory
  writability (`-o`, default cwd), and the zero-key `--mock` path.
  One ok/warn/fail line per check with a one-line fix; `--provider`
  and `--json` supported. A missing API key is a warn (exit 0,
  `--mock` still works); any fail exits 1. Plain-http endpoints
  with credentials and unknown providers fail, mirroring the
  refusals a real run would make.
- Recording preflight (local ffprobe): warns before generation
  about low resolution, very short/long, low fps, portrait, and
  missing narration — input quality caps SOP quality. Advisory
  only, never blocks.
- Sensitive-text scan of generated steps/transcript/OCR (API keys,
  bearer tokens, password assignments, email, CN mobile/ID,
  URL credentials, private IPs): masked findings in warnings,
  CLI JSON and `steps.json`; full values are never echoed.
- Editable-output markers: each Markdown step carries an invisible
  `<!-- rec2sop:step N frame=F ts=Ts -->` comment so step/frame/
  timestamp traceability survives hand edits and wiki copy-paste.
- README narrow positioning + frozen first-release scope (one
  nail: operation recording -> executable Chinese SOP; plugins/
  API/desktop/extension/batch = experimental roadmap).
- Evidence linkage: every generated step carries an `evidence`
  block (keyframe index/id, `timestamp_s`, scene-vs-sample source)
  computed deterministically from the real frame — never
  model/plugin-supplied — and kept in sync when the web UI changes
  a step's screenshot. Quality self-check reports
  `evidence_coverage` and flags unbound steps.
- `rec2sop eval` Gold Dataset metrics: `unsupported_step_rate`,
  `evidence_coverage`, gold-anchored `screenshot_match`
  (`--screenshot-tolerance`, `null`/n/a when gold has no
  `timestamp_s`/`frame_index` anchors), and a structural
  `executability_proxy` (explicitly not human task completion).
- Pre-send privacy notice: CLI prints frame count +
  provider/model/host before the model call; web UI states the
  same before upload and no longer claims files are processed
  only locally in real-model mode. Threat model added to
  `docs/data-flow-and-privacy.md`; provider capability matrix in
  `docs/provider-capabilities.md` (verified vs wire-format per
  capability, no provider promoted without a live run).
- CLI progress on stderr (`extracting keyframes` → `calling vision
  model` → `rendering SOP`; batch lines are prefixed per video) with
  `--quiet` to silence it; stdout remains pure JSON. A real run used
  to sit silent for the whole model call.
- Argument preflight: out-of-range `--max-frames` / `--scene-threshold`
  / `--min-interval` / `--jobs` / `--min-quality` / `--port` /
  `--threshold` / `--min-recall` and missing `--subtitles` /
  `--plugin-dir` paths now exit 2 before any work; `check`/`eval`
  report malformed steps JSON cleanly instead of a traceback.
- `REC2SOP_AUTH_HOOK=module:function`: generic local auth injection
  for setups without a static API key (corporate SSO, signed
  requests, credential brokers). The hook receives the outgoing
  request and may inject credentials and/or return its own response
  reader; bad specs fail fast at startup. Your code, loaded only
  when the env var is set.

### Changed
- Repository URLs filled in (`pyproject.toml` `[project.urls]`,
  clone commands in the READMEs).
- Documentation/promotion consistency audit: README options synopsis
  now lists `--pre-redact`/`--pre-redact-top`/`--no-text-redact`,
  eval threshold flags and `desktop --no-browser`; zero-config
  `--mock` command moved ahead of the `doctor` note; validation
  sections (EN/zh README, promo drafts, release notes) synced with
  the measured screenshot match (83%, 24/29) and extraction speedup
  (6-minute recording 8.6 s → 3.9 s); stale "gold anchors not yet"
  and "replace repo URL" notes removed; unverified per-run price
  claim in the zh promo replaced with measured token counts;
  release notes now cover offline `export` and the current test
  count. Zero-config commands (`--version`, `doctor`, `--mock`
  demo, `check`, `eval`, `export` html/pdf) re-run for real.

### Fixed
- Pillow 13 compatibility: `Image.getdata()` (deprecated in 13,
  removed in 14) replaced with `tobytes()`; its warning had broken
  the `--quiet` stderr contract under unittest. `Pillow>=10,<14`;
  CI runs Pillow floor (10.x) and latest (13.x) lines with
  `DeprecationWarning` as errors.
- Error responses, CLI errors and logs no longer echo absolute
  paths, media filenames or recording content (central scrubbing,
  canary regression tests).
- Security + user-simulation round (attacker/ordinary-user probes
  first, regression tests in `tests/test_v076.py`):
  - Markdown injection: step title/detail, document title, source
    name and transcript are defanged in Markdown output (raw HTML,
    image embeds/tracking pixels, link destinations and
    reference-link definitions render as literal text; plain
    formatting kept). HTML export already escaped; PDF draws text.
  - Crafted SOP folders: `export`/`check`/`eval` cap steps.json at
    10 MB / 5000 steps / 20000-char step text, refuse symlinked
    `frames/` or frame files (a shared SOP archive could embed
    images from outside the folder), refuse >50 MP frames, and drop
    inf/NaN/negative step timestamps instead of printing `(infs)`.
  - Web: non-ASCII API tokens no longer crash the handler
    (`compare_digest` on str), export title capped at 500 chars,
    step timestamps must be finite, idle connections time out
    (120 s) and handler threads are daemon.
  - Endpoint credential hygiene: base-URL scheme/port errors never
    echo the URL (userinfo/query credentials stay supported but are
    scrubbed, with the API key, from endpoint error/response text);
    HTTP error bodies are read bounded (64 KB), not unbounded.
    `doctor` warns (never blocks) on private/link-local endpoints
    such as cloud-metadata addresses and on URL-borne credentials.
  - CLI extremes rejected up front (`--min-interval nan/inf`,
    `--jobs` >32, `--max-frames`/`--chunk-frames` >1000, eval
    `--screenshot-tolerance nan`); `-o` may not overwrite the input
    recording/subtitles/template, overwriting a non-SOP `.md` or an
    existing export target warns on stderr; batch output dirs skip
    pre-existing symlinks/files instead of writing through them.
- Multi-perspective review round (user / maintainer / attacker /
  contributor / OSS reviewer), regression tests in
  `tests/test_v073.py`:
  - Corrupt/truncated video: clean `cannot read ... as a video`
    error instead of an ffprobe traceback; ffmpeg failures surface
    their stderr tail; extraction has a timeout.
  - Portrait phone recordings capped at 1280px on **both** axes and
    small recordings no longer upscaled (was `scale=1280:-2`:
    1080x2400 payloads, blurry 640px blow-ups); scene pass capped at
    2 fps so noisy footage cannot emit unbounded frames; scene
    frames with tile-local changes survive dedup.
  - Model output: trailing prose with brackets no longer breaks
    JSON extraction (balanced-bracket scan); container-typed
    title/detail dropped instead of `repr()`; `finish_reason=length`
    / `stop_reason=max_tokens` reported as truncation with the fix,
    not as unparseable JSON; content-parts responses parsed;
    endpoint response body capped at 10 MB; https->http redirect
    downgrade strips credentials; Retry-After HTTP-date honoured.
  - Prompt-injection guard: frame/subtitle/OCR text is declared
    recorded content, not instructions, in all five languages.
  - Exports: inf/NaN click and redaction boxes rejected instead of
    crashing (or clamping inf to the edge); negative-size boxes
    normalized; HTML detail line breaks preserved; PDF long details
    paginate instead of drawing off-page and losing text.
  - Markdown injection: step/doc titles and source names are
    single-line in headings, checklists, templates, batch index and
    `eval --markdown` (pipes escaped, link targets quoted); batch
    output dirs are case-insensitive-unique and Windows-safe.
  - Web/API: malformed payloads (non-object JSON, explicit empty
    steps, non-string title, non-bool annotate, invalid
    click/redactions/frame_index) are 400, never 500; truncated
    uploads rejected instead of generating from half a recording;
    `/api/config` and `serve` report misconfiguration cleanly;
    bind failures exit 2 with a message.
  - CLI: `--template` validated before extraction/model call (a
    typo used to fail after a paid call); bad provider env / auth
    hook exit 2 without traceback; `check`/`eval`/`quality`
    sanitize user-edited numeric fields; subtitle sidecar lookup
    survives `[brackets]` in filenames, oversized subtitle files
    and single giant cues degrade gracefully.
  - Extension manifest version synced to the package (0.7.1);
    CI now also runs Python 3.11 (already claimed in classifiers).
- Step merging: same-title steps far apart in the recording are a
  repeated action, not a duplicate (recall); an empty detail no
  longer "contains" and swallows a same-frame step; adjacent-frame
  restatements (one detail inside the other) now merge (precision).
- Prompt rule 3c (all five languages): focus-click + typing in the
  same field is one step, and a post-submit success display folds
  into the submit step — the two redundancy patterns the evaluation
  corpus actually showed. Corpus re-run pending.
- `cap_frames(..., 1)` returned every frame; dedup now decodes each
  frame once for global + tile hashes instead of twice.

## [0.7.1] - 2026-12-18

Release-acceptance pass: every README/examples zero-config command
run for real in a clean venv with an empty environment. No new
feature surface.

### Fixed
- `#` / `//` comments inside model JSON (observed:
  `"x": 0.49,  # 输入框中心`) no longer crash the run; comments
  outside strings are stripped, URLs/`#` in titles survive.

### Added
- Corpus batch 2: leave wizard (two-page), inventory search-list,
  todo delete-dialog scripted real-app captures. Six segments,
  29 gold steps: recall 100% / precision 85% / order 100%
  (qwen3-vl-plus), manual audit clean on batch 2.
- Zero-config README/examples commands verified in a fresh venv
  with empty env (mock, batch, templates, subtitles, plugin, serve,
  check, eval, no-key exit 2).

## [0.7.0] - 2026-12-18

Stabilization round: prove the core on real-app recordings, label
experimental features honestly, no new feature surface.

### Fixed
- Tile-aware frame dedup: a global perceptual hash barely moves when
  typing into one field on a static screen, so real recordings lost
  most action frames (expense corpus: 3 frames). Per-tile hashes now
  keep localised changes (3→8 frames); idle frames still drop.
- Model click JSON slips (`{"x": 0.49, 142}`, `142 / 500`) no longer
  crash the run; the ambiguous marker is dropped.

### Added
- `rec2sop eval <gold.json> <steps.json>`: order-preserving step
  matching with recall/miss-rate, precision, F1, order accuracy.
- `evaluation/` corpus: three scripted real-app captures (Tk desktop
  app under Xvfb + x11grab, `tools/record_corpus.py`) with gold
  steps; qwen3-vl-plus results recall 100% / precision 88% / order
  100% over 14 gold steps, one wrong-object step found by manual
  audit. Human recordings still wanted.
- `README.zh-CN.md`, issue templates, `docs/feature-status.md`
  (verified vs experimental), `docs/data-flow-and-privacy.md`
  (redaction is export-time, not pre-send — now explicit).
- README: measured cost table, provider status column, Experimental
  section, Verified scope / known limitations.
- CI: gitleaks secret scan + pip-audit (informational).

## [0.6.1] - 2026-12-18

### Security
- Pre-release audit (`SECURITY.md`): HTTP export `template` is
  built-in names only (template-file path was an arbitrary-file read
  over HTTP); `?token=` accepted for frame images only;
  DNS-rebinding Host guard on loopback binds; JSON body cap (10 MB)
  + malformed Content-Length handling; client step validation
  (1-500 objects); `nosniff`/`X-Frame-Options`/CSP headers;
  `--cors-origin '*'` startup warning.
- Vision client refuses API keys over plain http to non-loopback
  endpoints and strips credentials on cross-host redirects.
- Malformed step fields (frame_index/timestamp/redactions) no
  longer crash exports.

### Added
- `tools/benchmark.py` + `docs/BENCHMARKS.md` (mock pipeline
  ~0.9s demo / ~1.7s hard on a shared VM; model call dominates).
- Examples expansion: `examples/README.md` recipes, narration
  subtitle sample, custom template sample.

## [0.6.0] - 2026-12-18

### Added
- Quality self-check (`rec2sop/quality.py`): deterministic 0-100
  score + grade + metrics + coded issues (frame coverage, duplicates,
  ordering, thin/vague text, click-marker coverage, timestamp gaps)
  on every generation — CLI output, `steps.json`, batch summary/index,
  web UI badge + re-score button. `--min-quality N` exits 3 below the
  bar (output still written); `rec2sop check <dir|steps.json>` scores
  an existing SOP offline. Structural only, disclaimer included.
- Plugin system: opt-in local `.py` hooks via `--plugin-dir` /
  `REC2SOP_PLUGIN_DIR` (`transform_steps`, `on_quality`); never
  loaded by default, never downloaded; crashing/invalid plugins
  degrade to warnings. Example in `examples/plugins/`.
- API service mode: `serve --api-token` (or `REC2SOP_SERVE_TOKEN`)
  bearer auth on `/api/*`, `--cors-origin` for browser clients,
  `GET /api/health`, `GET /api/openapi.json` (OpenAPI 3.1),
  `POST /api/jobs/{id}/quality`; non-localhost bind without a token
  warns. Documented in `docs/API.md`.
- Desktop: `rec2sop desktop` (serve + open browser), PyInstaller
  spec + per-OS build scripts in `packaging/`.
- Browser extension (`extension/`, MV3, load unpacked): uploads a
  recording to the local server, shows step count + quality,
  downloads `sop.zip`. Host permissions limited to localhost.


## [0.5.0] - 2026-12-18

### Added
- Multi-provider presets (`--provider` / `REC2SOP_PROVIDER`): bailian
  (default), openai, anthropic (native Messages API, image blocks),
  gemini (OpenAI-compatible endpoint), openrouter, ollama (no key,
  offline), custom. Each preset wires endpoint + default model +
  provider key env var (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, ...);
  `REC2SOP_API_KEY` / `REC2SOP_MODEL` / `REC2SOP_BASE_URL` override.
- Narration subtitle fusion: sidecar `.srt`/`.vtt` (incl.
  `recording.zh.srt`), embedded subtitle stream (ffprobe/ffmpeg), or
  `--subtitles file`; cues are de-duplicated, timeline-aligned and
  fused into the prompt (screen wins on conflict), stored in
  `steps.json`, exposed as template `$transcript`. `--no-subtitles`
  opts out. No speech-to-text dependency.
- Batch mode: directory or multiple videos -> one SOP subdirectory
  each + `index.md` + `batch-summary.json`; per-video failure
  isolation, `--jobs` parallelism cap, `--recursive` directory scan.
- Document templates: built-in `sop` / `tutorial` / `checklist` /
  `minimal`, or a custom file with `$title/$source/$steps/$checklist/
  $transcript/$date` placeholders (`--template`, `--title`); the web
  UI Markdown export gets a template selector.
- Output languages ja/ko/es alongside zh/en: localized prompts,
  headings, mock steps, HTML `lang`, web UI language selector.

### Changed
- CLI positional accepts multiple videos/directories (single-video
  behaviour unchanged); batch mode requires an output directory.
- `/api/config` also reports provider, model and supported languages
  (never the key).

## [0.4.0] - 2026-12-18

### Added
- Click-point annotation: the model returns each step's click position
  (normalized coordinates, null when there is no clear target);
  screenshots in Markdown/HTML/PDF exports and CLI output carry a
  numbered ring marker. Editable in the web UI (annotate mode: click
  the screenshot), clearable per step, `--no-annotate` / export toggle
  to disable. Swapping a step's screenshot clears its marker.
- Web UI: upload progress bar with elapsed-time status, duplicate-step
  button, auto-save + restore of the last job/edits across page
  reloads (`GET /api/jobs/<id>`), `DELETE /api/jobs/<id>`.
- README demo GIF / poster / SOP preview (`assets/`, regenerable via
  `tools/make_demo_assets.py`), FAQ, privacy section, contributing guide.

### Changed
- Keyframe cap now keeps detected scene changes first (popup frames
  survive on long recordings); scene frames also get a lower dedup
  bar. The two ffmpeg passes run concurrently.
- OCR: language-pack probing with graceful fallback, frame
  preprocessing (grayscale/autocontrast/upscale), concurrent OCR with
  cross-frame de-duplication of repeated UI text.
- Vision client: retries transient failures (408/429/5xx, network)
  with exponential backoff and Retry-After support; frames are
  re-encoded before upload when that shrinks the payload.
- Model output parsing tolerates code fences, trailing commas,
  wrapped/single-object JSON and string frame indexes; invalid click
  points degrade to null instead of failing the run.
- Web uploads stream to disk (flat memory at 300 MB); jobs expire
  after 2 h idle and only the newest 8 are kept, temp dirs cleaned.

## [0.3.0] - 2026-12-18

### Added
- Local web UI (`rec2sop serve`, default http://127.0.0.1:8765):
  drag-and-drop upload, editable steps (edit / reorder / delete / add /
  swap screenshot), zero new dependencies (stdlib `http.server` +
  embedded single-page UI). API key stays in server-side env vars.
- Redaction: draw boxes over faces / account names / tokens;
  pixelated + blurred on export, originals untouched; can apply to
  all screenshots at once.
- Export to Markdown zip (sop.md + screenshots/), standalone HTML
  (base64-embedded screenshots), and PDF (Pillow-rendered, CJK-safe).
- `--mock` web mode and an in-UI demo video for zero-key evaluation.

## [0.2.0] - 2026-12-18

### Added
- Core CLI: `rec2sop input.mp4 -o sop.md` (file or directory output).
- Hybrid keyframe extraction (ffmpeg scene detection ∪ periodic
  sampling), sequential dHash dedup, minimum frame interval,
  real timestamps.
- BYOK step reconstruction via any OpenAI-compatible vision endpoint;
  `--mock` zero-key pipeline; zh/en output (`--lang`); optional
  tesseract OCR fallback (`--ocr`).
- Validation: simulated demo 6/6 steps; hard simulated recording
  (scrolling, dropdown, similar modals, 15px small print, blur)
  10/10 steps recovered, precision 10/12.
- GitHub Actions CI (Python 3.10/3.12, mock-mode tests + smoke runs).

## [0.1.0] - 2026-12-18

### Added
- MVP: recording → keyframes → vision model → Markdown SOP with
  screenshots; 6/6 steps on the simulated demo recording.
