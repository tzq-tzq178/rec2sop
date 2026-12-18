# rec2sop API service mode

`rec2sop serve` is both the web UI and a small local API. Run it as a
service for scripts, the browser extension, or other tools:

```bash
# local only (default bind, no auth)
rec2sop serve

# token auth + CORS for the browser extension (exact origin)
rec2sop serve --api-token "$MY_TOKEN" \
  --cors-origin 'chrome-extension://<extension-id>'
# or: REC2SOP_SERVE_TOKEN=... REC2SOP_CORS_ORIGIN=... rec2sop serve
```

Binding beyond localhost (`--host 0.0.0.0`) without `--api-token`
is refused at startup (fail-closed): it would expose your BYOK
vision budget to the network.

## CSRF guard (all state-changing calls)

Every `POST`/`DELETE` under `/api/*` (`/api/jobs`, `/api/demo`,
`/api/preview`, `/api/demo/preview`,
`/api/previews/{id}/confirm`, `DELETE /api/previews/{id}`,
`/api/jobs/{id}/quality`, `/api/jobs/{id}/export`,
`DELETE /api/jobs/{id}`) requires both:

- header `X-Rec2SOP-Request: 1`, and
- an `Origin` that parses to loopback (`localhost`, `127.0.0.1`,
  `[::1]` are equivalent) with scheme `http` and this server's exact
  port — or exactly the one `--cors-origin` you configured (the
  browser extension). `--cors-origin '*'` never authorizes a
  state-changing call by itself.

Missing/malformed/cross-site Origin, another local port, userinfo
tricks and `Sec-Fetch-Site: cross-site` are rejected with 403 before
any job is created or model called; rejections are logged server-side
(endpoint + reason only). A cross-site form or `fetch(..., {mode:
'no-cors'})` cannot set the custom header, so it cannot spend your
quota. Scripts must send both headers:

```bash
curl -H "X-Rec2SOP-Request: 1" -H "Origin: http://127.0.0.1:8765" \
  -H "Authorization: Bearer $MY_TOKEN" \
  --data-binary @recording.mp4 \
  "http://127.0.0.1:8765/api/jobs?filename=recording.mp4&lang=zh"
```

## Limits (defaults)

| Limit | Default | Over-limit |
|---|---|---|
| Creation rate (`/api/jobs`, `/api/demo`, `/api/preview`, `/api/demo/preview`, preview confirm) | 30/min per client | 429 |
| Other state-changing rate | 240/min per client | 429 |
| Concurrent creations | 2 | 429 |
| Upload size | 300 MB (streamed) | 413 |
| JSON body | 10 MB | 413 |
| Steps per payload | 500 | 400 |
| Idle connection timeout | 120 s | connection closed |
| Jobs kept | newest 8, 2 h TTL | oldest evicted + temp dir deleted |

## Auth

When a token is set, every `/api/*` route except `/api/health`
requires it, as `Authorization: Bearer <token>` or `X-API-Key:
<token>`. Frame images also accept `?token=` (browser `<img>` tags
cannot set headers; URLs leak into history/logs, so the query form
unlocks nothing else). The web UI stores the token in localStorage.

Hardening: loopback binds reject non-loopback `Host` headers
(DNS-rebinding guard, parsed loopback + exact port); CSRF guard as
above; JSON bodies cap at 10 MB, uploads at 300 MB; export
`template` accepts built-in names only over HTTP (the CLI's
template-file path would be an arbitrary-file read here);
client-supplied steps are validated (1-500 objects); error responses
never echo absolute paths, media filenames or recording content.

## Endpoints

Machine-readable spec: `GET /api/openapi.json` (OpenAPI 3.1).

| Method | Path | What |
|---|---|---|
| GET | `/api/health` | liveness, version, `auth_required` (no auth) |
| GET | `/api/config` | provider/model/langs/`has_key` (never the key) |
| POST | `/api/jobs?filename=x.mp4&mock=0&lang=zh[&pre_redact=x,y,w,h&pre_redact_top=0.08]` | upload recording as raw body → job with steps/frames/quality/`pre_redaction`; pre-send regions (repeatable, normalized) are masked before OCR/model, bad values are 400 before the body is read |
| POST | `/api/demo?lang=zh` | zero-key demo job |
| POST | `/api/preview?filename=x.mp4&mock=0&lang=zh[&pre_redact=...]` | upload → pre-send preview `{preview_id, frames, boxes, cues, ocr_texts, text_redaction, sensitive_findings, model_calls:0}`; extraction + text masking only, **no model call** |
| POST | `/api/demo/preview?lang=zh` | zero-key demo pre-send preview |
| GET | `/api/previews/{id}` | fetch pre-send preview |
| GET | `/api/previews/{id}/frames/{n}.jpg` | preview keyframe (original; boxes are client overlays until confirm) |
| POST | `/api/previews/{id}/confirm` | `{"boxes":[{x,y,w,h}], "cue_texts":[...], "ocr_texts":[...]}` → job; first model call, edited boxes masked onto send copies; bad payload is 400 with zero model calls and the preview kept |
| DELETE | `/api/previews/{id}` | cancel preview → `{cancelled, model_calls:0}`, temp dir deleted |
| GET | `/api/jobs/{id}` | fetch job |
| DELETE | `/api/jobs/{id}` | delete job + temp files |
| POST | `/api/jobs/{id}/quality` | re-score edited steps `{"steps":[...]}` |
| POST | `/api/jobs/{id}/export` | `{"format":"md|html|pdf","steps":[...],"title","lang","template","annotate"}` → file download |
| GET | `/api/jobs/{id}/frames/{n}.jpg` | keyframe image |

Jobs live in memory + temp dirs, expire after 2 h idle, newest 8
kept. Temp dirs are deleted on server exit/Ctrl+C/SIGTERM and on
job delete/eviction/failure. SIGKILL/crash/power-loss leftovers are
swept at next startup once their owner heartbeat is older than the
2 h retention with the owner process gone; a live instance
refreshes heartbeats every minute and its active jobs are never
swept (live-pid grace bounded at 24 h). Owner markers are written atomically; a corrupt or missing
  marker is not treated as expired -- the directory is kept
  for 24 h from first discovery (recorded reliably, never
  reset by restarts) and only then reclaimed. Retention uses
  wall-clock time: a forward clock jump can end it early and
  a backward jump can extend it -- an accepted residual risk.

## Quality self-check

Every generation includes a deterministic `quality` report (score
0–100, grade, metrics, issues): frame coverage, duplicates, ordering,
thin/vague text, click-marker coverage, timestamp gaps. It is a
structural check only — it cannot verify steps match the recording.
Steps also carry a four-state verification `status`
(verified/pending/conflict/unsupported) with `status_reasons`,
from evidence binding + entity matching against OCR/subtitle text;
the report's `step_status` field is the distribution. With `--refine-evidence`
(CLI, opt-in) evidence screenshots are re-extracted within ±2 s of
the evidence timestamp (`evidence.frame_source: "refined"`, sampled
binding kept as `sampled_frame_index`/`sampled_timestamp_s`).
Offline: `rec2sop check <sop-dir|steps.json> [--min-quality 70]`
(exit 3 below the bar; generation accepts `--min-quality` too).

## Plugins

Opt-in local `.py` files, never downloaded, never loaded by default:

```bash
rec2sop rec.mp4 --plugin-dir ./my-plugins   # or REC2SOP_PLUGIN_DIR
```

Hooks: `transform_steps(steps, context) -> list|None` and
`on_quality(report, context)`. A crashing plugin becomes a warning,
not a failed run. See `examples/plugins/prefix_titles.py`.

## Desktop build & browser extension

- `rec2sop desktop` — local server + opens the UI in your browser.
- `packaging/` — PyInstaller spec + build scripts (run per-OS;
  ffmpeg stays a runtime dependency on PATH).
- `extension/` — MV3 popup that uploads to your local server and
  downloads `sop.zip`; load unpacked, start the server with
  `--cors-origin chrome-extension://<extension-id>` (plus
  `--api-token` if you set one).
