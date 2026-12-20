"""Deterministic quality self-check for generated SOP steps.

No model call: scores what can be verified locally — frame coverage,
ordering, duplicates, empty/vague text, click-marker coverage and
timestamp gaps — so users (and CI via ``--min-quality``) get a fast
signal before eyeballing every screenshot. It cannot judge whether a
step is *correct*, only whether the document looks complete and
well-formed; the report says so explicitly.

Besides the legacy total score, the report breaks issues into
error categories users actually act on — omission （漏步 proxy:
unreferenced frames / time gaps), object_action （对象/动作含糊：
vague or thin wording), unsupported （无证据：missing evidence
binding), screenshot （截图错配 proxy: out-of-order frames, bad
click markers) and sensitive （敏感漏遮：sensitive-looking text in
step title/detail, masked samples only). Categories are structural
proxies, not proof: a clean category means "nothing locally
detectable", not "verified correct" (that is what ``rec2sop eval``
entity conflicts and human review are for).
"""
from __future__ import annotations

import math
import re
from collections import Counter

# Words that usually mean the model hedged instead of naming the UI.
VAGUE = ("某个", "相关按钮", "相应", "大概", "可能需要", "some button",
         "the relevant", "as needed", "etc.", "等等")
# Detail shorter than this rarely names button + content.
MIN_DETAIL = 8
MAX_TITLE = 60
# Result-bearing actions whose detail should state the visible
# outcome (success toast / status / number / list change). Corpus
# audit: generated steps often end at "提交表单" and omit it.
RESULT_ACTIONS = ("提交", "确认", "保存", "查询", "删除", "预订",
                  "申请", "submit", "confirm", "save", "search",
                  "delete", "book")
RESULT_MARKERS = ("成功", "显示", "提示", "出现", "弹出", "完成",
                  "已保存", "已删除", "已提交", "已选中", "结果",
                  "列表中", "未显示明确结果", "success", "shown",
                  "appears", "saved", "deleted", "no clear outcome")
ACTION_WORDS = ("点击", "输入", "填写", "选择", "选中", "勾选",
                "拖动", "click", "type", "select", "check", "drag")


def _safe_frame_index(step: dict) -> int:
    raw = step.get("frame_index", 0)
    if isinstance(raw, bool):
        return 0
    try:
        return int(float(raw))
    except (TypeError, ValueError, OverflowError):
        return 0


def _norm(text: str) -> str:
    return re.sub(r"[\s，。、；：,.!?！？「」\"'“”‘’()（）]+", "",
                  str(text)).lower()


def evaluate_quality(steps: list[dict], frame_count: int | None = None,
                     frame_timestamps: list[float] | None = None,
                     transcript: list[dict] | None = None,
                     ocr_texts: list[str] | None = None,
                     sampled_frame_count: int | None = None,
                     mock: bool = False) -> dict:
    """Return {score 0-100, grade, metrics, issues[], disclaimer}.

    Issues carry severity (error/warning/info), a stable code, the
    1-based step number when step-specific, and a human message.
    """
    issues: list[dict] = []

    def add(sev, code, msg, step=None):
        issues.append({"severity": sev, "code": code,
                       "step": step, "message": msg})

    steps = [s for s in (steps or []) if isinstance(s, dict)]
    n = len(steps)
    # steps.json is user-editable / client-supplied: sanitize the
    # numeric inputs instead of crashing on "3" / True / 2.5.
    try:
        frame_count = int(frame_count) if frame_count is not None \
            and not isinstance(frame_count, bool) else None
    except (TypeError, ValueError, OverflowError):
        frame_count = None
    if frame_count is None or frame_count < 0:
        frame_count = max((_safe_frame_index(s) for s in steps),
                          default=0)
    if frame_timestamps is not None:
        try:
            frame_timestamps = [float(t) for t in frame_timestamps]
        except (TypeError, ValueError, OverflowError):
            frame_timestamps = None
    if n == 0:
        add("error", "no_steps", "no steps at all")
        return _report(0, issues, {"steps": 0, "frames": frame_count},
                       steps)

    referenced = []
    clicks = 0
    evidence_bound = 0
    empty_detail = vague = long_title = 0
    missing_result = action_no_click = 0
    for i, s in enumerate(steps, 1):
        title = str(s.get("title", "")).strip()
        detail = str(s.get("detail", "")).strip()
        fi = _safe_frame_index(s)
        referenced.append(fi)
        if not title:
            add("error", "empty_title", "step has no title", i)
        elif len(title) > MAX_TITLE:
            long_title += 1
            add("warning", "long_title",
                f"title is {len(title)} chars (>{MAX_TITLE}); "
                "probably two actions merged", i)
        if len(detail) < MIN_DETAIL:
            empty_detail += 1
            add("warning", "thin_detail",
                "detail missing or too short to name button/content", i)
        if any(v in title + detail for v in VAGUE):
            vague += 1
            add("warning", "vague_wording",
                "vague wording (某个/相关按钮/etc.) — check the screenshot", i)
        text = title + detail
        if (any(a in text for a in RESULT_ACTIONS)
                and not any(m in text for m in RESULT_MARKERS)):
            missing_result += 1
            add("warning", "missing_result",
                "submit/confirm/query/save/delete step does not "
                "state the visible outcome (success message / "
                "status / number) — check the result frame", i)
        if not (1 <= fi <= frame_count):
            add("error", "frame_out_of_range",
                f"frame_index {fi} outside 1..{frame_count}", i)
        click = s.get("click")
        if isinstance(click, dict) and all(
                isinstance(click.get(k), (int, float))
                and not isinstance(click.get(k), bool)
                and click[k] == click[k] and 0 <= click[k] <= 1
                for k in ("x", "y")):
            clicks += 1
        elif click is not None:
            add("warning", "bad_click",
                "click marker present but coordinates invalid", i)
        elif any(a in title + detail for a in ACTION_WORDS):
            action_no_click += 1
        # Evidence linkage: a step should trace to a real keyframe
        # (frame_index in range + a finite timestamp, ideally the
        # structured evidence block pipeline.attach_evidence writes).
        ev = s.get("evidence")
        ev_ts = ev.get("timestamp_s") if isinstance(ev, dict) else None
        ts = s.get("timestamp", ev_ts)
        if ts is None and frame_timestamps \
                and 1 <= fi <= len(frame_timestamps):
            ts = frame_timestamps[fi - 1]  # legacy steps.json binding

        def _finite(v):
            return isinstance(v, (int, float)) \
                and not isinstance(v, bool) \
                and math.isfinite(float(v)) and v >= 0

        # E01/E07: zero frames, inf/NaN timestamps, a fractional
        # frame_index, or disagreement among top-level / evidence /
        # frame-table timestamps are not bound. Legacy steps.json
        # (no evidence block, frame table supplies the timestamp)
        # still binds — that path is a real binding source.
        raw_fi = s.get("frame_index")
        strict_fi = (isinstance(raw_fi, int)
                     and not isinstance(raw_fi, bool)) or (
            isinstance(raw_fi, float) and math.isfinite(raw_fi)
            and raw_fi == int(raw_fi))
        ts_agree = _finite(ts) and (
            ev_ts is None or (_finite(ev_ts)
                              and abs(float(ts) - float(ev_ts)) <= 0.51))
        if ts_agree and frame_timestamps \
                and 1 <= fi <= len(frame_timestamps) \
                and isinstance(ev, dict):
            frame_ts = frame_timestamps[fi - 1]
            ts_agree = _finite(frame_ts) and abs(
                float(frame_ts) - float(ev_ts)) <= 0.51
        if (strict_fi and 1 <= fi <= frame_count and ts_agree
                and (not isinstance(ev, dict)
                     or (ev.get("frame_index") == fi
                         and _finite(ev_ts)))):
            evidence_bound += 1
        else:
            add("warning", "missing_evidence",
                "step is not bound to a keyframe timestamp "
                "(evidence linkage missing or inconsistent)", i)

    # Ordering: frame_index should be non-decreasing.
    inversions = sum(1 for a, b in zip(referenced, referenced[1:])
                     if b < a)
    if inversions:
        add("warning", "out_of_order",
            f"{inversions} step(s) go backwards in frame order")

    # Duplicates by normalized title.
    titles = Counter(_norm(s.get("title", "")) for s in steps)
    dupes = sum(c - 1 for c in titles.values() if c > 1)
    if dupes:
        add("warning", "duplicate_titles",
            f"{dupes} duplicate step title(s)")

    # Duplicates by normalized detail: identical body text under
    # distinct titles is placeholder/fabricated content (the mock
    # demo scored 95/A this way). Empty details are thin_detail's
    # job, not this check's.
    details = Counter(_norm(s.get("detail", "")) for s in steps
                      if _norm(s.get("detail", "")))
    detail_dupes = sum(c - 1 for c in details.values() if c > 1)
    if detail_dupes:
        add("warning", "duplicate_details",
            f"{detail_dupes} step(s) repeat another step's detail "
            "verbatim — placeholder or copy-paste content")

    # Frame coverage: keyframes no step points at may hide a missed
    # action — but many frames legitimately merge into one step, so
    # this is info unless coverage is very low.
    # Coverage is about sampled keyframes: after evidence
    # refinement steps point at appended re-extracted frames, so
    # map back through evidence.sampled_frame_index when present.
    cov_total = sampled_frame_count or frame_count
    covered = set()
    for s, fi in zip(steps, referenced):
        ev = s.get("evidence") if isinstance(s.get("evidence"), dict) \
            else {}
        sfi = ev.get("sampled_frame_index", fi)
        if isinstance(sfi, int) and not isinstance(sfi, bool) \
                and 1 <= sfi <= cov_total:
            covered.add(sfi)
    coverage = len(covered) / cov_total if cov_total else 0.0
    if cov_total and coverage < 0.35:
        add("warning", "low_frame_coverage",
            f"only {len(covered)}/{cov_total} keyframes referenced; "
            "actions may have been missed")
    elif cov_total and coverage < 0.6:
        add("info", "frame_coverage",
            f"{len(covered)}/{cov_total} keyframes referenced "
            "(merged scrolling/typing is normal)")

    # Last frame: the classic missed final confirm/share action.
    if cov_total and cov_total not in covered:
        add("info", "last_frame_unreferenced",
            "no step references the final frame; check for a missed "
            "confirm/share action at the end")

    # Timestamp gaps between consecutive steps.
    max_gap = 0.0
    if frame_timestamps:
        times = [frame_timestamps[fi - 1] for fi in referenced
                 if 1 <= fi <= len(frame_timestamps)]
        gaps = [b - a for a, b in zip(times, times[1:]) if b > a]
        max_gap = max(gaps, default=0.0)
        duration = frame_timestamps[-1] if frame_timestamps else 0
        if duration >= 60 and max_gap > duration * 0.4:
            add("warning", "large_time_gap",
                f"largest gap between steps is {max_gap:.0f}s of a "
                f"{duration:.0f}s recording; a chunk may be missing")

    # Sensitive-looking text left in step wording （敏感漏遮）: reuse
    # the preflight scanner; findings carry masked samples only.
    from .preflight import scan_sensitive_text
    sensitive = scan_sensitive_text(
        [f"{s.get('title', '')} {s.get('detail', '')}" for s in steps])
    for f in sensitive:
        add("warning", "sensitive_text",
            f"sensitive-looking {f['kind']} x{f['count']} in step "
            f"text (e.g. {f['sample']}) — redact before sharing")

    click_ratio = clicks / n
    if action_no_click:
        add("info", "missing_click_markers",
            f"{action_no_click} 个动作步骤没有点击标记"
            "（点击/输入/选择类步骤应带标记）")
    if click_ratio < 0.3:
        add("info", "few_click_markers",
            f"只有 {clicks}/{n} 步有点击标记"
            "（滚动/等待类步骤本来就没有）")

    # Score: start 100, deduct per issue class, capped per class so
    # one systematic flaw cannot zero an otherwise usable document.
    score = 100.0
    score -= min(30, 15 * sum(1 for i in issues
                              if i["severity"] == "error"))
    score -= min(12, 4 * empty_detail)
    score -= min(10, 5 * vague)
    score -= min(8, 4 * long_title)
    score -= min(12, 6 * dupes)
    score -= min(30, 6 * detail_dupes)
    score -= min(10, 5 * inversions)
    score -= min(10, 5 * (n - evidence_bound))
    score -= min(10, 5 * len(sensitive))
    score -= min(10, 5 * missing_result)
    if frame_count:
        score -= max(0.0, (0.6 - coverage)) * 25  # up to -15
    if click_ratio < 0.3:
        score -= 5
    score = max(0, min(100, round(score)))

    metrics = {
        "steps": n, "frames": frame_count,
        "frame_coverage": round(coverage, 3),
        "click_markers": clicks,
        "click_ratio": round(click_ratio, 3),
        "evidence_bound": evidence_bound,
        "evidence_coverage": round(evidence_bound / n, 3),
        "empty_detail": empty_detail, "vague_steps": vague,
        "duplicate_titles": dupes,
        "duplicate_details": detail_dupes,
        "out_of_order": inversions,
        "max_time_gap_s": round(max_gap, 1),
        "transcript_cues": len(transcript or []),
        "sensitive_findings": sensitive,
        "missing_result_steps": missing_result,
        "action_steps_without_click": action_no_click,
    }
    # Four-state distribution: always re-classify (Q06). A status
    # carried on the step may predate an edit to its text/evidence;
    # trusting it would keep showing verified for content that was
    # never checked. Web re-check after edits has no OCR text, so
    # verified degrades to pending there — honest, and the badge
    # says the score was recomputed.
    from .status import annotate_steps, status_distribution
    probe = [dict(s) for s in steps]
    annotate_steps(probe, frame_count=frame_count,
                   frame_timestamps=frame_timestamps,
                   ocr_texts=ocr_texts, cues=transcript)
    metrics["step_status"] = status_distribution(probe)
    # Q04: the score formula caps the missing-evidence deduction,
    # so a document with no evidence at all could still headline
    # A. Cap the grade (score unchanged): no bound step -> at
    # best D, under half bound -> at best C.
    grade_cap = None
    if evidence_bound == 0:
        grade_cap = "D"
    elif evidence_bound / n < 0.5:
        grade_cap = "C"
    metrics["evidence_grade_cap"] = grade_cap
    # Three separate dimensions (UI P0): the numeric score is a
    # *structural* check only. Content status is the machine
    # four-state distribution already carried on the steps (the
    # probe re-classification above must not overwrite it), and
    # human review is the user's own sign-off. Conflating them let
    # "95/A" read as "content verified" while every step was still
    # pending human confirmation.
    content = {"verified": 0, "pending": 0, "conflict": 0,
               "unsupported": 0}
    for s in steps:
        st = s.get("status") if isinstance(s, dict) else None
        content[st if st in content else "pending"] += 1
    human_reviewed = sum(
        1 for s in steps
        if isinstance(s, dict) and s.get("human_reviewed") is True)
    metrics["dimensions"] = {
        "structure": {"score": score, "grade": None,  # filled below
                      "label": "结构检查"},
        "content": dict(content, label="内容核对（机器四态）",
                        evidence_bound=evidence_bound, total=n),
        "human_review": {"reviewed": human_reviewed, "total": n,
                         "label": "人工审校"},
        "sensitive_findings": sensitive,
    }
    if mock:
        # Placeholder steps must not carry a quality score/grade:
        # the demo's 95/A read as content verification. Score 0
        # also makes --min-quality (>0) reject mock output.
        metrics["mock"] = True
        metrics["dimensions"]["structure"] = {
            "score": 0, "grade": "—", "label": "占位稿，不评分"}
        report = _report(0, issues, metrics, steps)
        report["grade"] = "—"
        report["mock"] = True
        report["disclaimer"] = (
            "mock 占位稿，不评分：未调用视觉模型，步骤为占位文字，"
            "不代表真实生成质量")
        return report
    report = _report(score, issues, metrics, steps,
                     grade_cap=grade_cap)
    metrics["dimensions"]["structure"]["grade"] = report["grade"]
    return report


# Issue code -> error category. Every code evaluate_quality emits
# must appear here; the category counts are what the UI shows next
# to the total score.
_CATEGORY = {
    "no_steps": "omission",
    "low_frame_coverage": "omission",
    "frame_coverage": "omission",
    "last_frame_unreferenced": "omission",
    "large_time_gap": "omission",
    "empty_title": "object_action",
    "long_title": "object_action",
    "thin_detail": "object_action",
    "vague_wording": "object_action",
    "duplicate_titles": "object_action",
    "duplicate_details": "object_action",
    "missing_evidence": "unsupported",
    "frame_out_of_range": "unsupported",
    "out_of_order": "screenshot",
    "bad_click": "screenshot",
    "few_click_markers": "screenshot",
    "missing_result": "omission",
    "missing_click_markers": "screenshot",
    "sensitive_text": "sensitive",
}
_CATEGORY_LABELS = {
    "omission": "漏步",
    "object_action": "对象/动作含糊",
    "unsupported": "无证据",
    "screenshot": "截图错配",
    "sensitive": "敏感漏遮",
}


def error_categories(issues: list[dict]) -> dict:
    """{category: {label, count, codes[]}} for all five categories."""
    out = {k: {"label": label, "count": 0, "codes": []}
           for k, label in _CATEGORY_LABELS.items()}
    for issue in issues:
        cat = _CATEGORY.get(issue.get("code"))
        if cat is None:
            continue
        out[cat]["count"] += 1
        if issue["code"] not in out[cat]["codes"]:
            out[cat]["codes"].append(issue["code"])
    return out


def _report(score: int, issues: list[dict], metrics: dict,
            steps: list[dict] | None = None,
            grade_cap: str | None = None) -> dict:
    grade = ("A" if score >= 90 else "B" if score >= 75 else
             "C" if score >= 60 else "D" if score >= 40 else "F")
    if grade_cap and "ABCDF".index(grade) < "ABCDF".index(grade_cap):
        grade = grade_cap
    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: (order[i["severity"]], i["step"] or 0))
    return {
        "score": score, "grade": grade, "metrics": metrics,
        "issues": issues,
        "step_status": metrics.get("step_status"),
        "error_categories": error_categories(issues),
        "disclaimer": "structural self-check only; it cannot verify "
                      "that steps match the recording",
    }
