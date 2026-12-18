"""Four-state step verification status (deterministic, no model call).

Every generated step carries one of four states so a reader can see
*how much* a step is backed by local evidence instead of treating
the whole draft as equally trustworthy — and evidence-poor steps
are flagged for human confirmation, never silently deleted:

- ``verified`` （已验证）: bound to a keyframe timestamp AND every
  salient entity in the step text (date / code / amount /
  number+unit / value phrase, ``evaluate.extract_entities`` slots)
  is found verbatim in the evidence text — OCR of the evidence
  frame (and its neighbours) and/or subtitle cues near the
  evidence timestamp.
- ``pending`` （待确认）: bound to a keyframe, but the entities
  could not be confirmed locally — no OCR/subtitle evidence text
  at all, some entities absent from it, or the step names no
  checkable entity. This is the default for a plain BYOK run
  without OCR: binding alone is not verification.
- ``conflict`` （有冲突）: bound, but a step entity is absent from
  the evidence text while the same slot carries a *different*
  value there (step says 3号会议室， evidence text says 2号）.
  Only hard slots (date/code/amount/number+unit) can conflict;
  free-text value phrases are too fuzzy to accuse with.
- ``unsupported`` （无依据）: not bound to a keyframe timestamp
  (frame out of range, missing/inconsistent evidence block).

Honest boundary: this is heuristic text matching against OCR /
subtitle text. ``verified`` means "the named entities appear in
the evidence text", not "the step is semantically correct";
``pending`` does not mean wrong, only unconfirmed locally. OCR
errors and narration lag (±2 s cue window) can push a correct
step to pending/conflict — which is why the state is a review
prompt, not a deletion rule.
"""
from __future__ import annotations

import math
import re

STATUSES = ("verified", "pending", "conflict", "unsupported")
STATUS_LABELS = {
    "verified": "已验证",
    "pending": "待确认",
    "conflict": "有冲突",
    "unsupported": "无依据",
}
# Slots whose values are exact enough that a different value in the
# evidence text is a genuine contradiction, not paraphrase.
_HARD_SLOTS = ("date", "code", "amount")


def _is_hard_slot(slot: str) -> bool:
    return slot in _HARD_SLOTS or slot.startswith("num:")


# Timestamps are stored rounded to 2 dp; cross-checks allow that
# rounding (plus float noise) but not a genuinely different moment.
_TS_TOLERANCE_S = 0.51


def _strict_index(value) -> int | None:
    """Positive-integer frame index, or None (bool/float/str rejected
    unless the float is exactly integral, e.g. JSON 2.0)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 1 else None
    if isinstance(value, float) and math.isfinite(value) \
            and value == int(value) and value >= 1:
        return int(value)
    return None


def _finite_ts(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    ts = float(value)
    return ts if math.isfinite(ts) and ts >= 0 else None


def _evidence_binding(step: dict, frame_count: int | None,
                      frame_timestamps: list[float] | None):
    """(bound, frame_index, timestamp_s).

    Bound requires a complete evidence block (E01/E07): missing /
    non-dict evidence, zero frames, non-finite timestamps and any
    disagreement among the three timestamps (top-level ``timestamp``,
    ``evidence.timestamp_s``, the frame table) are all unbound —
    a step the pipeline did not bind must not verify on a bare
    frame_index the model made up.
    """
    fi = _strict_index(step.get("frame_index"))
    if fi is None:
        return False, 0, None
    ev = step.get("evidence")
    if not isinstance(ev, dict):
        return False, fi, None
    if _strict_index(ev.get("frame_index")) != fi:
        return False, fi, None
    ev_ts = _finite_ts(ev.get("timestamp_s"))
    if ev_ts is None:
        return False, fi, None
    if frame_count is not None and not (1 <= fi <= frame_count):
        return False, fi, None
    top_ts = step.get("timestamp")
    if top_ts is not None:
        top_ts = _finite_ts(top_ts)
        if top_ts is None or abs(top_ts - ev_ts) > _TS_TOLERANCE_S:
            return False, fi, None
    if frame_timestamps is not None:
        if not (1 <= fi <= len(frame_timestamps)):
            return False, fi, None
        frame_ts = _finite_ts(frame_timestamps[fi - 1])
        if frame_ts is None \
                or abs(frame_ts - ev_ts) > _TS_TOLERANCE_S:
            return False, fi, None
    return True, fi, ev_ts


def _evidence_text(fi: int, ts: float | None,
                   ocr_texts: list[str] | None,
                   cues: list[dict] | None) -> str:
    """OCR of evidence frame ±1 plus subtitle cues within ±2 s."""
    parts: list[str] = []
    if ocr_texts:
        for idx in (fi - 2, fi - 1, fi):  # 0-based: prev, self, next
            if 0 <= idx < len(ocr_texts) and ocr_texts[idx]:
                parts.append(str(ocr_texts[idx]))
    if cues and ts is not None:
        for cue in cues:
            if not isinstance(cue, dict):
                continue
            try:
                start, end = float(cue.get("start", 0)), \
                    float(cue.get("end", 0))
            except (TypeError, ValueError):
                continue
            if end >= ts - 2 and start <= ts + 2 and cue.get("text"):
                parts.append(str(cue["text"]))
    return "\n".join(parts)


def classify_step(step: dict, frame_count: int | None = None,
                  frame_timestamps: list[float] | None = None,
                  ocr_texts: list[str] | None = None,
                  cues: list[dict] | None = None) -> dict:
    """Return {"status": ..., "reasons": [...]} for one step."""
    from .evaluate import extract_entities, _entity_found
    bound, fi, ts = _evidence_binding(step, frame_count,
                                      frame_timestamps)
    if not bound:
        return {"status": "unsupported",
                "reasons": ["not bound to a keyframe timestamp"]}
    text = f"{step.get('title', '')} {step.get('detail', '')}"
    entities = extract_entities(text)
    flat = [(slot, v) for slot, values in sorted(entities.items())
            for v in sorted(values)]
    if not flat:
        return {"status": "pending",
                "reasons": ["bound to keyframe; no checkable entity "
                            "named, so nothing to verify locally"]}
    # OCR texts are indexed by sampled keyframe; after evidence
    # refinement frame_index points at the re-extracted frame, so
    # look OCR up by the sampled index the evidence block keeps.
    ev = step.get("evidence") if isinstance(step.get("evidence"), dict) \
        else {}
    ocr_fi = _strict_index(ev.get("sampled_frame_index", fi)) or fi
    if ocr_texts and not (1 <= ocr_fi <= len(ocr_texts)):
        ocr_fi = fi
    evidence_text = _evidence_text(ocr_fi, ts, ocr_texts, cues)
    # E04: the evidence frame's own OCR, kept separate. A hard-slot
    # value the current frame explicitly contradicts cannot be
    # rescued by a neighbour frame / subtitle hit — the screenshot
    # the reader sees is the current frame.
    current_text = ""
    if ocr_texts and 1 <= ocr_fi <= len(ocr_texts):
        current_text = str(ocr_texts[ocr_fi - 1] or "")
    if not evidence_text.strip():
        return {"status": "pending",
                "reasons": ["bound to keyframe; no OCR/subtitle "
                            "evidence text to check entities "
                            "against (enable --ocr or subtitles)"]}
    ev_entities = extract_entities(evidence_text)
    current_entities = extract_entities(current_text) \
        if current_text.strip() else {}
    missing, conflicts = [], []
    for slot, value in flat:
        if _is_hard_slot(slot) and current_entities:
            here = current_entities.get(slot, set())
            if here and value not in here and not _entity_found(
                    slot, value, current_text, current_entities):
                conflicts.append(
                    f"{slot}: step says {value}, evidence frame "
                    f"says {'/'.join(sorted(here))}")
                continue
        if _entity_found(slot, value, evidence_text, ev_entities):
            continue
        missing.append(f"{slot}={value}")
        if _is_hard_slot(slot):
            others = sorted(ev_entities.get(slot, set()) - {value})
            if others:
                conflicts.append(
                    f"{slot}: step says {value}, evidence text "
                    f"says {'/'.join(others)}")
    if conflicts:
        return {"status": "conflict", "reasons": conflicts}
    if missing:
        return {"status": "pending",
                "reasons": ["entities not found in evidence text: "
                            + ", ".join(missing)]}
    return {"status": "verified",
            "reasons": [f"{len(flat)} entit"
                        f"{'y' if len(flat) == 1 else 'ies'} found "
                        "in OCR/subtitle evidence text"]}


def annotate_steps(steps: list[dict], frame_count: int | None = None,
                   frame_timestamps: list[float] | None = None,
                   ocr_texts: list[str] | None = None,
                   cues: list[dict] | None = None) -> list[dict]:
    """Write status/status_reasons onto each step in place."""
    for step in steps:
        if not isinstance(step, dict):
            continue
        result = classify_step(step, frame_count, frame_timestamps,
                               ocr_texts, cues)
        step["status"] = result["status"]
        step["status_reasons"] = result["reasons"]
    return steps


def status_distribution(steps: list[dict]) -> dict:
    """{status: {label, count}} for all four states, always present."""
    out = {s: {"label": STATUS_LABELS[s], "count": 0} for s in STATUSES}
    for step in steps or []:
        if isinstance(step, dict) and step.get("status") in out:
            out[step["status"]]["count"] += 1
    return out


def status_marker(step: dict) -> str:
    """Export annotation for non-verified steps ('' when verified).

    Pending/conflict/unsupported steps stay in the document — the
    marker tells the reader to confirm them against the recording
    instead of the tool silently dropping or blessing them.
    """
    status = step.get("status") if isinstance(step, dict) else None
    if status == "pending":
        return "⚠️ 待确认"
    if status == "conflict":
        return "⚠️ 有冲突"
    if status == "unsupported":
        return "⚠️ 无依据"
    return ""
