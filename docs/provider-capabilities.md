# Provider capability matrix

One interface does not mean equal capability. This matrix records,
per provider preset, what rec2sop actually relies on and how each
cell was verified. **Verified** = exercised end-to-end with a real
key/model. **Wire-format** = request/response shaping unit-tested
against recorded shapes, no live run yet. **Untested** = preset
exists, nothing proven. Do not read "preset exists" as "works".

| Capability | bailian (default) | openai | anthropic | gemini | openrouter | ollama | custom |
|---|---|---|---|---|---|---|---|
| Protocol | OpenAI-compatible | OpenAI-compatible | native Messages API | OpenAI-compatible endpoint | OpenAI-compatible | OpenAI-compatible (local) | OpenAI-compatible (your URL) |
| Default model | `qwen3-vl-plus` | `gpt-4o` | `claude-sonnet-4-5` | `gemini-2.5-flash` | `openai/gpt-4o-mini` | `qwen2.5-vl` | your `REC2SOP_MODEL` |
| Multi-image input (all keyframes, one call) | **verified** (corpus) | wire-format | wire-format (image blocks) | wire-format | wire-format | untested | depends on endpoint |
| Structured step JSON | **verified** (prompt + lenient repair) | wire-format | wire-format | wire-format | wire-format | untested | depends on model |
| Click coordinates in JSON | emitted sometimes; corpus batch 2: 0/18 steps, accuracy unvalidated | untested | untested | untested | untested | untested | depends on model |
| Truncation signal | **verified** handling (`finish_reason=length`) | same code path | `stop_reason=max_tokens` handled, wire-format | same code path | same code path | untested | depends on endpoint |
| Retry/backoff (408/429/5xx, Retry-After) | shared transport, unit-tested | shared | shared | shared | shared | shared | shared |
| Request timeout | 300 s fixed, shared transport | shared | shared | shared | shared | shared (local models may need the full budget) | shared |
| Key source | `DASHSCOPE_API_KEY` | `OPENAI_API_KEY` | `ANTHROPIC_API_KEY` | `GEMINI_API_KEY` / `GOOGLE_API_KEY` | `OPENROUTER_API_KEY` | none (offline) | `REC2SOP_API_KEY` |
| Frames leave the machine? | yes, to DashScope | yes | yes | yes | yes (plus the routed upstream) | **no** (loopback) | wherever your URL points |
| Overall status | **verified** on simulated + scripted real-app corpus | experimental | experimental | experimental | experimental | experimental | experimental |

Notes:

- Structured output is prompt-based JSON for every provider today;
  rec2sop does not use provider-native JSON-schema modes, because
  the lenient repair layer (fences, trailing commas, comments,
  bare-pixel click) proved necessary on the verified provider and
  a schema mode would need per-provider verification.
- Large recordings are bounded before any provider sees them:
  `--max-frames` (default 24) keyframes, each capped at 1280px and
  re-encoded q85 when that shrinks it. Provider context limits are
  therefore rarely the binding constraint; model quality on small
  print is.
- Promoting a provider from experimental requires a real-key run
  over the evaluation corpus (`evaluation/README.md`) with recall /
  precision / order reported per segment — see ROADMAP.
- Privacy: see `docs/data-flow-and-privacy.md`. The CLI prints a
  pre-send notice naming provider/model/host before every model
  call; the web UI shows the same before upload.
