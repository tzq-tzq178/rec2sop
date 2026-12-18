# Data flow & privacy

Recordings often contain account names, internal systems and tokens.
Here is exactly where data goes.

## What leaves your machine
- **Keyframes only, to the endpoint you configure.** A run extracts
  keyframes locally (ffmpeg), then sends those frames (JPEG, base64)
  plus a text prompt — and subtitle/OCR text if enabled — in one
  request to your BYOK vision endpoint. The video itself is never
  uploaded. With `--mock` or a local Ollama endpoint, nothing
  leaves the machine.
- **Two kinds of redaction.** Boxes you draw on screenshots after
  generation are export-time: applied when exporting
  Markdown/HTML/PDF, they do **not** hide content from the vision
  model. For fixed sensitive regions (browser chrome, account-name
  corner), both entry points offer pre-send masking: CLI
  `--pre-redact x,y,w,h` (repeatable, normalized) /
  `--pre-redact-top 0.08`, or the web UI's pre-send controls before
  upload (top-bar shortcut + custom `x,y,w,h` regions; API:
  `?pre_redact=...&pre_redact_top=...`). Either way the regions are
  solid-filled on every keyframe **before** OCR and the model call,
  and steps/exports inherit the masking. Regions are manual —
  there is no automatic
  sensitive-region detection, so anything outside your boxes is
  still sent.
- **Subtitle/OCR text is pre-masked by default.** The same
  sensitive shapes the post-generation scan looks for (keys,
  bearer/JWT tokens, password/token assignments, email, CN
  mobile/ID, URL credentials, private IPs) are replaced with
  placeholders (`[email]`, `[mobile]`, …) in subtitle cues and OCR
  text *before* the prompt is built, so a narrated password does
  not reach the model or the exported transcript. Counts (never
  values) are recorded as `text_redaction` in warnings, stdout
  JSON, `steps.json` and the web job payload; the pre-send notice
  discloses the count. `--no-text-redact` (CLI) opts out.
  Deterministic regexes only: differently-shaped secrets, and
  anything readable in the frames themselves, still go. If a recording contains secrets you cannot send at
  all, use a local model (Ollama) or do not process it.
- No telemetry, no analytics, no update checks.
- **Pre-send notice.** Before every model call the CLI prints (on
  stderr, unless `--quiet`) exactly what is about to leave: frame
  count, subtitle/OCR inclusion, provider/model/host. The web UI
  states the same before upload. If that line names a remote host
  and the recording is sensitive, stop there — that is the last
  point where stopping helps.

## Threat model

Assets in a recording: account names, emails, customer data,
internal URLs/hostnames, API keys or tokens on screen, chat and
notification content, internal documents. Assume any keyframe may
contain one of these; scene/sample extraction does not know what
is sensitive, and a secret visible for one second can land in a
selected keyframe.

| Stage | What happens | Risk | Mitigation in rec2sop | Residual risk (yours) |
|---|---|---|---|---|
| Extraction | ffmpeg locally; keyframes written to work dir | frames persist on disk | output dir is yours; web jobs expire (2 h / latest 8) | CLI `frames/` stays until you delete it |
| Pre-send | frames + prompt (+ subtitles/OCR) assembled | believing redaction already applied | pre-send notice; manual-region masking before OCR/model (CLI `--pre-redact`, web pre-send controls); subtitle/OCR text pre-masked by default; post-generation boxes labelled export-time | regions outside your boxes and differently-shaped text secrets are still sent; mock/local for secrets |
| Model call | one HTTPS request to your BYOK endpoint | provider retention/logging; wrong endpoint | keys env-only, plain-http refusal, redirect credential stripping, host named in notice | provider's data policy is between you and them |
| Editing | steps/screenshots in browser (local server) | LAN exposure if bound beyond localhost | loopback default, `--api-token`, CSP, upload caps | token strength / network you bind to |
| Export | MD/HTML/PDF with redaction boxes applied | unredacted areas, metadata, step text quoting secrets | pixelate+blur boxes, click marker drawn after redaction | check every screenshot and detail line before sharing |
| Logs/steps.json | quality, usage, evidence timestamps | quoting sensitive step text | keys never logged; no frame bytes in logs | steps.json contains generated text — treat as sensitive |

Checklist before processing a sensitive recording:

1. Can these frames go to the configured provider? Mask fixed
   sensitive regions first (`--pre-redact-top` / `--pre-redact`, or
   the web UI pre-send controls before upload);
   if the rest still cannot go: `--mock` (pipeline demo only) or a
   local model (`--provider ollama`).
2. Read the pre-send notice host/model before the call starts.
3. After generation, review every screenshot *and* step detail
   (the model may transcribe a token into text even where you
   later redact the image).
4. Delete CLI work dirs (`frames/`, `.sop.rec2sop/`) when done;
   exports inherit whatever the recording showed.

## Keys
- API keys come from environment variables only, live server-side,
  and are never sent to the browser (`/api/config` reports a boolean),
  never written to exports, steps.json, or logs. Keys are refused
  over plain http to non-loopback endpoints; credentials are stripped
  on cross-host redirects. See `SECURITY.md`.

## Local files
- CLI runs write `sop.md`, `screenshots/`, `steps.json` (and extracted
  `frames/`) to the output directory you choose. Screenshots are
  frames from your recording — treat exports as containing whatever
  the recording showed, minus your redaction boxes.
- The web UI binds `127.0.0.1` by default, stores uploads/jobs in a
  temp directory, expires jobs after 2 hours (keeps the latest 8),
  and caps uploads at 300 MB. Temp job directories are deleted on
  exit/Ctrl+C/SIGTERM, job delete/eviction and task failure;
  crash/SIGKILL/power-loss leftovers are swept at next startup once
  their owner heartbeat is older than 2 hours and the owner
  process is gone; a running instance refreshes its jobs'
  heartbeats every minute, so its active jobs are never swept,
  and even a live-but-silent owner pid only retains a directory
  for a bounded 24 h grace past the last heartbeat). Owner markers are written atomically; a corrupt or missing
  marker is not treated as expired -- the directory is kept
  for 24 h from first discovery (recorded reliably, never
  reset by restarts) and only then reclaimed. Retention uses
  wall-clock time: a forward clock jump can end it early and
  a backward jump can extend it -- an accepted residual risk. Binding beyond localhost
  without `--api-token` is refused. State-changing API calls require
  a custom header plus a loopback Origin (CSRF guard), so other web
  pages cannot trigger uploads/model calls through your server.
- Plugins (`--plugin-dir`) execute your own local Python by design;
  nothing is downloaded or loaded by default.
