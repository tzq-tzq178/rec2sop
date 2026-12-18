# Security

rec2sop is a local tool: recordings and keyframes stay on your
machine except for the one vision-model call to the endpoint **you**
configure (BYOK), or nowhere at all with `--mock` / local Ollama.

## Reporting

Please report vulnerabilities privately to the maintainer (GitHub
security advisories once the repo is public) rather than in a public
issue. Include a reproduction if you can.

## Threat model & hardening

- **API key** lives only in server-side env vars; `/api/config`
  reports `has_key` (boolean), never the key. Keys are refused over
  plain `http://` to non-loopback endpoints, and credentials are
  stripped on cross-host redirects from the vision endpoint.
- **Web/API server** binds `127.0.0.1` by default. Loopback binds
  reject non-loopback `Host` headers (DNS-rebinding guard; Host and
  Origin are URL/IP-parsed, so `localhost` / `127.0.0.1` / `[::1]`
  behave identically and lookalikes fail). Every state-changing
  `/api/*` call requires the `X-Rec2SOP-Request: 1` header plus a
  loopback Origin for the exact server port (or the one exact
  `--cors-origin` configured) and same-origin fetch metadata — a
  cross-site form or no-cors fetch gets 403 before any model call,
  so a malicious page cannot steal the owner's quota. Binding
  beyond localhost without `--api-token` is refused (fail-closed);
  token comparison is constant-time; the query-token form is
  accepted for frame images only. Uploads cap at 300 MB (streamed
  to disk), JSON bodies at 10 MB, steps at 500; creation is
  rate-limited (30/min, max 2 concurrent) and other mutations at
  240/min. Export templates over HTTP are built-in names only (no
  template-file path = no arbitrary-file read). Responses carry
  `nosniff` / `X-Frame-Options: DENY` / CSP. Error responses, CLI
  errors and logs never echo absolute paths, media filenames or
  recording content.
- **Temp job directories** hold the uploaded recording; they are
  deleted on exit/Ctrl+C/SIGTERM, job delete/eviction and task
  failure. SIGKILL/crash/power loss cannot run cleanup, so the next
  start sweeps leftovers whose owner heartbeat is older than 2 h;
  a running instance refreshes its jobs' heartbeats every
  minute, so another instance's active job is never swept; a
  live-but-silent owner pid retains a directory only for a
  bounded 24 h grace past the last heartbeat, never forever. Owner markers are written atomically; a corrupt or missing
  marker is not treated as expired -- the directory is kept
  for 24 h from first discovery (recorded reliably, never
  reset by restarts) and only then reclaimed. Retention uses
  wall-clock time: a forward clock jump can end it early and
  a backward jump can extend it -- an accepted residual risk.
- **Offline demo** (`rec2sop demo`, Web Demo) uses a bundled
  simulated recording and the mock client only; a missing/corrupt
  demo asset errors explicitly and never falls back to a real
  provider call.
- **Auth hook** (`REC2SOP_AUTH_HOOK=module:function`) executes local
  Python by design, only when you set it: it can inject credentials
  into the vision request, so point it only at code you trust. Hook
  credentials get the same plain-http refusal as API keys.
- **Plugins** (`--plugin-dir`) execute local Python by design:
  opt-in only, never downloaded, never loaded by default. Only point
  it at code you trust — same rule as running any script.
- **Subprocesses** (ffmpeg/ffprobe/tesseract) run with argument
  lists, never `shell=True`. No `eval`/`exec`/`pickle` on input.
- **Exports** HTML-escape step text, and Markdown output defangs
  raw HTML / image embeds / link destinations / reference-link
  definitions in step text, titles, source names and transcripts
  (a prompt-injected recording must not plant a tracking pixel or
  script in the rendered SOP). Zip entries use fixed names.
  Re-exporting a shared SOP folder treats it as untrusted:
  steps.json capped (10 MB / 5000 steps), symlinked frames refused,
  >50 MP frames refused. CLI `-o` refuses to overwrite its inputs.
  export-time redaction pixelates + blurs before export, originals
  untouched. Pre-send redaction (CLI `--pre-redact`, web upload
  controls / `pre_redact` params) solid-fills manual regions on
  keyframes before OCR/model; bad regions are rejected (CLI exit 2
  / web 400) before any model call.
- **Browser extension** host permissions are localhost-only.

## Audit log

- 2026-12-18 (v0.8.0 Preview): external audit round. Pillow 13
  `getdata` deprecation broke the `--quiet` stderr contract (CI now
  runs Pillow floor + latest lines with DeprecationWarnings as
  errors); Web exit left sensitive recordings in temp dirs (signal/
  atexit cleanup + startup TTL sweep with active-owner protection);
  local API had no CSRF defence (custom header + parsed loopback
  Origin + fetch metadata on every mutation, rate/concurrency
  limits, non-loopback bind fail-closed); wheel shipped without the
  demo video (bundled package asset + `rec2sop demo`, no real-API
  fallback); error paths scrubbed of paths/filenames. Regression
  tests in `tests/test_v080.py`.

- 2026-12-18 (v0.8.0 Preview, security + user-simulation round):
  probes reproduced markdown injection via step/title/source/
  transcript, symlinked-frame embedding from a crafted SOP folder,
  unbounded steps.json, non-ASCII token handler crash, endpoint
  error bodies echoing the API key (unbounded read), base-URL
  errors echoing URL credentials, CLI numeric extremes
  (`--min-interval nan`, `--jobs 100000`), `-o` overwriting the
  input recording, and batch writing through a symlinked output
  dir. All fixed; private/link-local BYOK endpoints warn in
  `doctor` rather than block (LAN/self-hosted models are a
  supported use). Regression tests in `tests/test_v076.py`.

- 2026-12-18 (v0.8.0 Preview, multi-perspective review): malformed
  web/API payloads now 400 instead of 500 (non-object JSON, invalid
  click/redaction/frame fields, explicit empty steps); truncated
  uploads rejected; vision endpoint response capped at 10 MB,
  https->http redirect downgrade strips credentials, Retry-After
  HTTP-date honoured; prompt-injection guard declares frame/
  subtitle/OCR text as data, not instructions; markdown titles/
  source names single-line (heading injection), batch index links
  quoted; inf/NaN export coordinates rejected. Regression tests in
  `tests/test_v073.py`.

- 2026-12-18 (v0.6.1, pre-release): full read-through of
  `rec2sop/*.py`, extension and packaging. Fixed: template-file
  arbitrary read via HTTP export, query-token scope, DNS-rebinding
  Host guard, JSON body cap + malformed Content-Length, step
  validation, security headers/CSP, plaintext-http key refusal,
  cross-host redirect credential stripping, malformed-step export
  crashes. No hardcoded secrets found.
  Regression tests in `tests/test_v061.py`.
