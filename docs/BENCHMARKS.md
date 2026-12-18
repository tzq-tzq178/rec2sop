# Benchmarks

Local pipeline cost in **mock mode** (no vision-model call): keyframe
extraction, dedup, rendering, exports, quality scoring. A real run
adds exactly one vision-model call on top — provider-dependent,
typically seconds to tens of seconds, ~11.8k tokens for the 32s hard
example. Reproduce with `python3 tools/benchmark.py`
(`--json` for machine-readable output; median of 3 runs).

Environment: Python 3.12.3, Linux x86_64, 4 CPUs (shared VM —
treat as a floor, a normal laptop is faster),
ffmpeg 8.1.2. Measured 2026-12-18, rec2sop v0.8.0 Preview
(measured pre-release;
frame counts rose vs v0.6.1 after tile-aware dedup kept more
localised-change frames — that is the accuracy fix working).

| Benchmark | Median | Detail |
|---|---|---|
| pipeline_mock_demo | 1.05s | 18s recording → 10 frames, 10 mock steps |
| pipeline_mock_hard | 1.97s | 32s recording → 18 frames, 18 mock steps (mock = 1 step/frame) |
| export_md | 0.068s | 6 steps, 135,817 bytes zip |
| export_html | 0.063s | 6 steps, 343,401 bytes |
| export_pdf | 0.295s | 6 steps, 388,579 bytes |
| quality_100_steps | 0.0009s | structural scoring is free |

Takeaway: everything rec2sop itself does is ~1–2s for a typical
recording; wall-clock is dominated by the model call, which is why
the pipeline sends all keyframes in one request and re-encodes
frames before upload.

## Long recording, chunked vs single call (real model)

Measured 2026-12-18, qwen3-vl-plus (Bailian). Constructed video:
the six corpus clips concatenated twice (second round reversed)
and slowed 3.5× → 9.8 min, 58 gold steps with scaled anchors.
This is a boundary/dedup stress test, not a human recording —
repeated operations are exactly what chunking must neither drop
nor duplicate. Screenshot tolerance 7 s (= 2 s × slow-down).

| Run | Frames | Calls | Steps | Recall | Precision | Entity acc. | Screenshot | Tokens | Wall |
|---|---|---|---|---|---|---|---|---|---|
| `--max-frames 96 --chunk-frames 12` | 83 | 8 | 65 | 51/58 (88%) | 78.5% | 89.5% | 82% | 89,731 | 2m58s |
| default (thinned, single call) | 24 | 1 | 7 | 7/58 (12%) | 100% | 90.9%* | 43% | 22,678 | 1m04s |

*Entity accuracy on only the 7 matched steps.

Findings: without chunking a long recording collapses to a
7-step summary. Chunked misses concentrated in two adjacent
segments (settings/todo second round, 3/9) where one chunk
summarised instead of enumerating; extra steps were mostly
page-entry/navigation steps gold does not count, 5 of 14 sitting
exactly on chunk-boundary (overlap) frames despite the prompt
note — boundary navigation restatements are now filtered
deterministically (offline re-score of this run: precision
78.5% → 80.9%, recall unchanged). Cost scales with frames sent:
~1.1k tokens/frame, so `--max-frames` is the cost knob.

## Corpus re-run, result-frame prompt (real model)

Measured 2026-12-18, qwen3-vl-plus (Bailian), six scripted corpus
segments (29 gold steps) regenerated fresh with the result-frame
prompt rule + evidence rebinding: 6 calls, 44,027 tokens.
Recall 100% (token-overlap upper bound), precision 91% (was 85%),
entity accuracy 35/40 (was 34/40), screenshot match 26/29 = 90%
(raw baseline 24/29 = 83%; offline rebinding of the old output
reached 27/29 — the live meeting segment binds two steps to one
frame whose successor is past the 4 s spreading cap). The known
2号→3号会议室 misread persists and is caught as the single entity
conflict. Click markers 17/32 (batch 2 was 0/18). Detail and
per-segment table: evaluation/README.md.

## Human blind test, granularity round (real model)

Five clipped public human tutorials (not Bob's own recordings —
still 0; single annotator/auditor). Baseline: 59 generated vs 38
gold, recall 47%, precision 31%; top defect over-splitting.
After prompt rule 3d (one intent per step) + outcome-restatement
fold: 42 generated, recall 61%, precision 55%. Scripted corpus
guard: recall 100%, precision 94% → 100% (29/29 steps).
Detail: evaluation/README.md. Scripted-corpus numbers must not be
used to claim human-recording accuracy.

## Anti-fabrication round (real model)

Prompt rule 3e (no fabrication, five languages). Human blind test
at default 24 frames: recall 58%, precision 58%, screenshot
anchors 3/22 within 2 s (mean frame gap 7.5 s on 3-minute clips
bounds anchor accuracy). Auto-denser sampling (45 frames) moved
anchors to 6/22 but precision fell to 47% at +69% tokens and was
reverted. Scripted corpus: recall 26/29, precision 26/28,
entity 34/36. Detail: evaluation/README.md.

## Step-status + evidence-refinement round (real model)

Four-state step status （已验证/待确认/有冲突/无依据） shipped:
deterministic evidence binding + entity match against OCR/subtitle
text; evidence-poor steps flagged, never deleted. Real re-runs
(Bailian qwen3-vl-plus, no OCR — tesseract absent — and no embedded
subtitles in the clips): all 36 blind + 27 corpus steps landed
待确认， which is the honest default when nothing local can check
entities; the verified/conflict paths are unit-tested only so far
(real OCR run NOT RUN).

Evidence refinement (re-extract screenshot within ±2 s of the
evidence timestamp, frame after the largest visual change) was
measured offline on the previous blind outputs, same steps:
anchors 3/22 -> 2/22; fixed +1 s/+2 s and jump-direction variants
all scored <= 3/22. It therefore ships opt-in
(`--refine-evidence`), not default. Anchor error is dominated by
model binding and gold-anchor estimation, not screenshot timing.

Generation re-run this round (prompt unchanged): blind 36
generated vs 38 gold, recall 17/38 (45%), precision 17/36 (47%)
— well below the anti-fabrication round's 58%/58% with identical
prompt/settings; single-run model variance is large and these
numbers are engineering regression signals only, not accuracy
claims. Scripted corpus: recall 26/29, precision 26/27.
One narration-segment run first died on unparseable model JSON
(bare backslash escapes); the lenient parser now repairs invalid
escapes and the segment completed on re-run.
