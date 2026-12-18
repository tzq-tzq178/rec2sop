# Evaluation corpus

Step-level evaluation against gold SOPs, via `rec2sop eval`:

```bash
rec2sop eval evaluation/corpus/expense.gold.json evaluation/results/expense --markdown
```

## Corpus (batches 1–2, 2026-12-18)

Six **scripted real-app captures**: a real Tk desktop application
(real widgets, real rendering, visible cursor, typed input) driven
programmatically under Xvfb and recorded with ffmpeg x11grab
(`tools/record_corpus.py`). This is not a human recording and not a
simulated slideshow; the scripted action log is the gold SOP.
Human-recorded segments are still wanted — see ROADMAP.

| Segment | Workflow | Duration | Gold steps |
|---|---|---|---|
| expense | 费用报销申请 (form + dropdown + submit) | 15.1s | 5 |
| meeting | 会议室预订 (form + radio + spinbox + book) | 13.6s | 5 |
| settings | 通知与显示设置 (checkbox + radio + slider + save) | 9.1s | 4 |
| leave | 请假申请 (two-page wizard: dropdown + dates + next page + submit) | 22.1s | 7 |
| inventory | 库存查询 (search + filtered list + select detail) | 9.6s | 3 |
| todo | 任务管理 (add + select + delete confirmation dialog) | 14.6s | 5 |

## Results (qwen3-vl-plus via Bailian, 2026-12-18)

| Segment | Frames | Generated | Recall | Precision | Order | Screenshot | Tokens | Wall |
|---|---|---|---|---|---|---|---|---|
| expense | 8 | 5 | 100% | 100% | 100% | 100% (5/5) | 7,887 | 9.7s |
| meeting | 6 | 7 | 100%* | 71% | 100% | 40% (2/5) | 6,248 | 11.8s |
| settings | 6 | 4 | 100% | 100% | 100% | 100% (4/4) | 6,094 | 8.6s |
| leave | 10 | 9 | 100% | 78% | 100% | 71% (5/7) | 10,015 | ~16s |
| inventory | 6 | 4 | 100% | 75% | 100% | 100% (3/3) | 6,045 | ~8s |
| todo | 7 | 5 | 100% | 100% | 100% | 100% (5/5) | 7,010 | ~9s |
| **Total** | | 34 vs 29 gold | **100%** | **85%** | **100%** | **83% (24/29)** | | |

\* Manual audit caveat: token-overlap matching credited meeting step 3,
but the model wrote 选择3号会议室 where the recording clicked 2号会议室 —
one wrong-object step the metric cannot see. Extra generated steps were
"open page / click field" splits. Treat the headline recall as an
upper bound; sample size is 29 gold steps, far from statistical proof. Manual
audit of batch 2 found no wrong-object steps (leave dates/单号,
inventory 仓位, todo deleted item all correct); its extra steps
were dropdown-open and confirm splits. Click markers were absent
(0/18 generated steps in batch 2) — the model omitted them, so
marker accuracy remains unvalidated on this corpus.

Entity layer (added after the audit round): `rec2sop eval` also
extracts salient entities from gold text by slot — dates, codes
(BX-2026-0417, M220), amounts, number+unit (2号/8人/42件), CJK
value phrases after 填写/输入/选择/选中/为/勾选 — and checks each
against the matched generated step. On this corpus: entity
accuracy **34/40 (85%)**, action 29/29 (100%), object 24/26 (92%), result 7/11 (64%)
(generated steps often omit the success/confirmation outcome),
and exactly **one entity conflict** — meeting gold `num:号=2`
generated as `3`, i.e. the wrong-object misread above is now
caught mechanically (similarity 0.96, recall still 100%). The
other entity misses are omitted 单号/仓位/件数 in matched steps
plus one heuristic false miss （搜索关键词无）. Heuristic text
matching only: it catches wrong numbers/codes/values, not subtle
paraphrase errors, and the corpus is still scripted with zero
human recordings.

## Failure modes found by this corpus (fixed in v0.7.0 / v0.7.1)

1. **Small local changes were deduped away.** Global dHash barely moves
   when typing into one field on a static screen: expense extracted
   only 3 frames (meeting/settings 4). Simulated full-screen-change
   videos hid this. Fixed with per-tile hashes in `frames.dedup`
   (expense 3→8 frames).
2. **Malformed click JSON crashed the run.** The model emitted
   `"click": {"x": 0.49, 142}` and `"x": 0.49, 142 / 500` (bare pixel
   y, no key). `_loads_lenient` now drops the ambiguous marker
   instead of failing the whole SOP.

3. **Comments inside model JSON crashed the run (v0.7.1).** The first
   inventory run emitted `"x": 0.49,  # 输入框中心` — a Python-style
   comment inside the JSON. `_strip_json_comments` now removes `#`/`//`
   comments outside strings (URLs and `#` in titles survive);
   regression tests in `tests/test_v071.py`. The rerun scored
   recall 100% / precision 75%.

## Adding segments

Record with `tools/record_corpus.py`, or drop in a human recording +
hand-written `<name>.gold.json` (`{"steps": [{"title", "detail"}]}`).
Keep gold steps at "one clear action" granularity. Report per-segment
numbers, never only an average; label simulated/scripted/human source.

Optional gold evidence anchors unlock screenshot matching: add
`"timestamp_s": <seconds>` (preferred) and/or `"frame_index": <n>`
to a gold step, and `rec2sop eval` reports `screenshot_match` for
anchored matched pairs (generated evidence within
`--screenshot-tolerance`, default 2 s). Without anchors the metric
is `null` / n/a — never silently 100%. All six current segments are
anchored (frame audit of the recordings, ±1 s; see each gold file's
`anchor_source`), so screenshot match is measured above: 24/29
matched pairs land within the 2 s tolerance. The misses are
systematically *early* evidence frames — the model binds a step to a
keyframe where typing/clicking is still in progress (meeting 2/5:
generated timestamps 2/4/4/6/11 s vs gold 4/6.5/7.5/9.5/10.5 s), so
the screenshot can show a half-finished field even when the step
text is right. `tools/record_corpus.py` now stamps exact
`timestamp_s` anchors at action completion for future segments.

Evidence rebinding (post-0.8.0): `attach_evidence` spreads steps
that share one early frame monotonically onto later keyframes
(capped at 4 s from the model's chosen frame, original kept as
`evidence.model_frame_index`), and the prompt now asks for the
result frame. Applied to the committed results above — same model
output, no re-run — screenshot match moves 24/29 (83%) -> 27/29
(93%): meeting 40% -> 80%, leave 71% -> 86%, no segment regresses
(`tests/test_evidence_rebind.py`). The table above stays as the
raw model-output record.

## Re-run with result-frame prompt (qwen3-vl-plus, 2026-12-18)

Fresh generation of all six segments with the current prompt
(rule 5: bind the action-completed result frame) plus evidence
rebinding, 6 model calls, 44,027 tokens total. Generated
`steps.json`/`sop.md` under `evaluation/results-2026-12-18-rerun/`
(frames/screenshots not committed). Same eval definitions as above.

| Segment | Generated | Recall | Precision | Order | Screenshot | Entity | Click | Tokens |
|---|---|---|---|---|---|---|---|---|
| expense | 5 | 100% | 100% | 100% | 100% (5/5) | 7/9 | 0/5 | 8,059 |
| meeting | 5 | 100%* | 100% | 100% | 60% (3/5) | 5/6 | 5/5 | 6,227 |
| settings | 4 | 100% | 100% | 100% | 100% (4/4) | 3/3 | 4/4 | 6,213 |
| leave | 9 | 100% | 78% | 100% | 86% (6/7) | 12/12 | 8/9 | 10,150 |
| inventory | 4 | 100% | 75% | 100% | 100% (3/3) | 5/7 | 0/4 | 6,211 |
| todo | 5 | 100% | 100% | 80% | 100% (5/5) | 3/3 | 0/5 | 7,167 |
| **Total** | **32 vs 29 gold** | **100%** | **91%** | | **90% (26/29)** | **35/40 (88%)** | **17/32** | **44,027** |

Vs the raw baseline above: precision 85% → 91% (34 → 32 generated
steps, fewer page-entry splits), entity accuracy 34/40 → 35/40,
screenshot match 24/29 (83%) → 26/29 (90%) live — slightly below
the 27/29 offline rebinding of the old output, because meeting
now binds two steps to the same 6 s frame and the next keyframe
(11 s) is beyond the 4 s spreading cap, so one miss remains
(meeting 3/5 vs raw 2/5). The cap is a principle bound (max
sampling interval), not tuned to this corpus, so it stays.
\* The 2号→3号会议室 wrong-object misread **persists** in the fresh
run and is again caught as the corpus's single entity conflict.
Click markers improved from 0/18 (batch 2) to 17/32 overall, but
expense/inventory/todo still emit none — marker coverage is
segment-dependent, not solved. Single run, scripted corpus,
recall is still a token-overlap upper bound; human recordings
remain zero.

`eval` also reports `unsupported_step_rate` (generated steps with
no gold support), `evidence_coverage` (generated steps bound to a
keyframe timestamp), and `executability_proxy` (gold steps matched
by a concrete, evidence-bound generated step). The proxy is
structural only: real executability / task completion needs a
human who never saw the video to follow the SOP, and human edit
time needs timed human correction — neither is claimed here.

## Result-axis re-run (qwen3-vl-plus, 2026-12-18)

Classification of the previous run's result-axis misses (8/11):
all 3 misses (expense submit, inventory query, meeting confirm)
were model omissions — the generated detail ended at "提交表单 /
触发搜索" while the success/result was visible in the result
frame. None were metric blind spots (the 显示/成功 families would
have caught the wording) and none were invisible gold results.

Prompt change (all five languages): detail must state the visible
outcome verbatim; no visible outcome must be stated explicitly
instead of inventing success; click points mandatory for action
steps. Fresh generation, 6 calls, 45,221 tokens, results under
`evaluation/results-2026-12-18-result-axis/`.

| Metric | Previous re-run | Result-axis re-run |
|---|---|---|
| Recall | 100% (29/29) | 100% (29/29) |
| Precision | 91% (29/32) | 94% (29/31) |
| Entity | 35/40 (88%) | 37/40 (93%) |
| Result axis | 8/11 (73%) | 10/11 (91%) |
| Screenshot | 26/29 (90%) | 26/29 (90%) |
| Click markers | 17/32 | 9/31 |
| Entity conflicts | 1 (2号→3号） | 1 (2号→3号） |

The one remaining result miss is leave's 下一步 step, whose detail
describes the page-2 form but not in a result-marker family the
metric recognises. Click markers regressed because leave flipped
8/9 -> 0/9; two extra leave runs and one run with the click
wording reverted all stayed 0, so this is segment-level model
instability, not the wording. The quality self-check now flags
`missing_result` and counts action steps without click markers so
both gaps surface to the user instead of staying silent.

## Human blind test + granularity round (2026-12-18)

Five human tutorial recordings (public tutorials, clipped to
2–3 min each; **not** Bob's own recordings, which are still 0;
gold annotation and manual audit by the same person, no independent
scorer). Material stays outside this repo; only metrics are recorded
here. Baseline (frozen 99af898): 59 generated vs 38 gold steps,
recall 47% (18/38), precision 31%. Excess-step classification:
same-goal micro-splits ~11 (formula entry split into
header/formula/range/condition/view-result), navigation restatements
~5, waiting/confirm-completion repeats ~5.

Fix: prompt rule 3d in all five languages (one user intent per step;
merge same-goal micro-actions; navigation/waiting/view-result not
steps unless a key decision dialog; distinct fields, Next/page
transitions and final submit stay separate — added after leave
over-merged to 71% recall) plus a deterministic fold of adjacent
outcome restatements （查看X结果/确认X完成/等待X完成； decision
dialogs like 确认删除/格式化 never folded).

Blind re-run (5 calls): generated 59 → 42 steps (gold 38),
recall 47% → 61% (23/38), precision 31% → 55% (23/42).
Per segment recall/precision: WordPress 43/38 → 43/38 (8 steps,
unchanged — detail fabrication, not granularity), Excel 80/33 →
80/67 (12 → 6 steps), Windows 33/30 → 67/86 (10 → 7),
narration 56/45 → 67/75 (11 → 8), silent 38/17 → 50/31
(18 → 13, still the worst splitter). Screenshot match remains
weak (0–33% per segment, gold anchors hand-estimated).

Scripted corpus guard re-run (6 calls, results under
`evaluation/results-2026-12-18-granularity/`): generated 31 → 29
steps (= gold 29), recall 100%, precision 94% → 100%,
entity 38/40, screenshot 26/29, the 2号→3号 conflict still the
only one. No regression; granularity helped both corpora.

## Anti-fabrication round + anchor density experiment (2026-12-18)

Fabrication classification on the granularity-round blind output
(42 generated vs 38 gold, manual audit): unsupported steps ~4
(viewing/status steps, paste claims without evidence), timing
misplacement ~3 (plugin search claimed ~70 s before its visible
frame; copy-URL merged across two moments), entity misplacement
~5 (spreadsheet cell addresses off by a row/column, wrong menu
entry), invented completion/duration ~2 (final-step completion,
"15-20 minutes" wait). Screenshot anchors: 4/23 within 2 s,
11 early, 8 late — at 24 frames over ~180 s the mean frame gap is
7.5 s, so most anchors cannot land within tolerance regardless of
binding quality; gold anchors are also hand-estimated.

Fix shipped: prompt rule 3e (no fabrication) in all five
languages + result-frame wording (first frame where the result is
fully visible). Blind re-run at default 24 frames (5 calls,
100,529 tokens): 38 generated, recall 22/38 = 58%, precision
22/38 = 58%, screenshot 3/22. Per segment recall/precision:
WordPress 14/17 (segment flip, was 43/38), Excel 80/80,
Windows 78/78, narration 67/75, silent 50/40.

Density experiment (same prompt, auto ~1 frame/4 s, 29-47 frames,
5 calls, 169,619 tokens): recall 22/38 = 58%, precision
22/47 = 47%, screenshot 6/22 = 27%. Anchors improved, precision
and cost regressed, so auto-density was reverted before commit;
`--max-frames` remains the explicit knob. Anchor quality is
bounded by sampling density, but buying density at generation
time costs precision — evidence re-extraction around the bound
timestamp is the principled next step, not yet implemented.

Scripted corpus guard (6 calls, results under
`evaluation/results-2026-12-18-antifab/`): recall 26/29 = 90%,
precision 26/28 = 93%, entity 34/36, screenshot 25/26. Leave
(5/7) and meeting (4/5) flipped below the granularity round's
100% — same segment-level instability seen with click markers;
no prompt wording was reverted on this evidence alone.
