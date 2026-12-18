"""Step-level evaluation against a gold SOP (``rec2sop eval``).

Gold format (JSON): ``{"steps": [{"title": "...", "detail": "..."}, ...]}``
or a bare list of such objects / plain strings. Generated input is a
``steps.json`` written by a normal run (or the same gold shape).

Matching: a generated step matches a gold step when their token overlap
(CJK bigrams + latin words, over title+detail) clears a threshold.
Assignment is order-preserving one-to-one (LCS-style DP maximising the
number of matches, tie-broken by total similarity), so a step that
appears but out of order counts against order accuracy instead of
silently matching wherever it landed.

Metrics: recall (= 1 - miss rate), precision, F1, order accuracy
(fraction of matched pairs whose relative order agrees with gold;
1.0 when fewer than 2 matches), plus per-step match detail. This
measures step coverage, not screenshot alignment or wording quality.

Gold Dataset extensions (GPT review round): when gold steps carry an
evidence anchor (``timestamp_s``/``timestamp`` and/or ``frame_index``),
``screenshot_match`` scores matched pairs whose generated evidence
lands within ``screenshot_tolerance_s`` (or on the same frame);
it is ``None`` — not 100% — when no matched pair is anchored.
``unsupported_step_rate`` is the share of generated steps with no
gold support (1 - precision, named for what it means).
``evidence_coverage`` is the share of generated steps bound to a
keyframe timestamp. ``executability_proxy`` is the share of gold
steps matched by a generated step that names a concrete detail and
carries evidence — a structural proxy only; real executability
needs a human who never saw the video to follow the SOP.

Entity layer (quality-credibility round): token overlap cannot see
that 选择3号会议室 contradicts gold 选择2号会议室 — similarity is
0.96. So matched pairs also get a deterministic entity check.
Salient entities are extracted from gold text by slot — dates,
alphanumeric codes (BX-2026-0417, M220), amounts, number+unit
(2号/8人/42件), and CJK value phrases after 填写/输入/选择/选中/为/
勾选 — and each must appear in the generated text
(``entity_accuracy``). When a gold slot value is absent but the
generated step carries a *different* value in the same slot, that
is an ``entity_conflict``: the step names the wrong object, which
is worse than omitting it. Action (verb synonym group), object
(noun before 输入框/按钮/下拉菜单/…) and result (页面显示/弹出/
消失/成功… marker family) are scored separately per matched pair
so a step can pass coverage yet fail on exactly one axis. All of
this is heuristic text matching, not semantic judgement: it
catches wrong numbers/codes/values, not subtle paraphrase errors.
``evidence_unsupported_rate`` counts generated steps that are
unmatched or carry no evidence binding.
"""
from __future__ import annotations
import json
import re
from pathlib import Path

_CJK = re.compile(r"[一-鿿぀-ヿ가-힯]")
_WORD = re.compile(r"[a-z0-9][a-z0-9._-]*")
_STOP = {"的", "了", "在", "和", "与", "到", "将", "把", "为", "是",
         "the", "a", "an", "to", "of", "in", "on", "and", "then"}


def tokens(text: str) -> set[str]:
    text = (text or "").lower()
    out = {w for w in _WORD.findall(text) if w not in _STOP}
    cjk = "".join(_CJK.findall(text))
    out |= {cjk[i:i + 2] for i in range(len(cjk) - 1)}
    out |= {c for c in cjk if c not in _STOP}
    return out


def _step_text(step) -> str:
    if isinstance(step, str):
        return step
    if not isinstance(step, dict):
        return ""
    title = step.get("title", "")
    detail = step.get("detail", "")
    return (f"{title if isinstance(title, str) else ''} "
            f"{detail if isinstance(detail, str) else ''}").strip()


def similarity(a, b) -> float:
    ta, tb = tokens(_step_text(a)), tokens(_step_text(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def load_steps(path: Path) -> list:
    # Matching is O(gold x generated): cap crafted inputs like the
    # export loader does (10 MB / 5000 steps).
    if Path(path).stat().st_size > 10 * 1024 * 1024:
        raise ValueError(f"{path} is over 10 MB; refusing to load it")
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    steps = data.get("steps", []) if isinstance(data, dict) else data
    if not isinstance(steps, list) or len(steps) > 5000 or not all(
            isinstance(s, (dict, str)) for s in steps):
        raise ValueError(
            f"{path} is not a steps JSON (expected a list of steps)")
    return steps


def _anchor(step) -> tuple[float | None, int | None]:
    """(timestamp_s, frame_index) evidence anchor, either may be None.

    Reads the structured ``evidence`` block first, then legacy
    top-level ``timestamp``/``timestamp_s``/``frame_index``. Malformed
    values are ignored, never trusted.
    """
    if not isinstance(step, dict):
        return None, None
    ev = step.get("evidence") if isinstance(step.get("evidence"), dict) \
        else {}

    def _num(*vals):
        for v in vals:
            if isinstance(v, (int, float)) and not isinstance(v, bool) \
                    and v == v and abs(v) != float("inf"):
                return float(v)
        return None

    ts = _num(ev.get("timestamp_s"), step.get("timestamp_s"),
              step.get("timestamp"))
    fi = _num(ev.get("frame_index"), step.get("frame_index"))
    return ts, (int(fi) if fi is not None and fi >= 1 else None)


def _evidence_bound(step) -> bool:
    ts, fi = _anchor(step)
    return ts is not None and ts >= 0 and fi is not None


# ---------------------------------------------------------- entity layer

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_CODE = re.compile(r"\b[A-Za-z]{1,4}-\d{2,}(?:-\d+)*\b|\b[A-Za-z]\d{2,}\b")
_AMOUNT = re.compile(r"(?<!\d)\d+\.\d+(?!\d)")
_NUM_UNIT = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*(号|人|件|步|元|个|次|页)")
_VALUE = re.compile(
    r"(?:填写|输入(?!框)|选择|选中|勾选|为)([一-鿿]{2,10})")
_VALUE_SUFFIX = ("输入框", "下拉菜单", "下拉框", "单选按钮", "复选框",
                 "按钮", "滑杆", "滑块", "列表", "对话框", "任务")
# A value phrase ends where the next verb/control/result word starts
# (输入新任务提交… -> 新任务; but 填写提交季度预算 keeps 提交…).
_VALUE_CUT = ("填写", "输入", "选择", "点击", "打开", "提交", "查看",
              "确认", "成功", "页面", "系统", "为", "按钮", "输入框",
              "下拉", "复选", "单选", "滑杆", "滑块", "列表", "对话框")
_VALUE_STOP = {"成功", "确认", "下一步", "当前", "文字", "内容"}


def _clean_value(raw: str) -> str:
    v = raw.lstrip("中为到的")
    for cut in _VALUE_CUT:
        at = v.find(cut, 2)
        if at > 0:
            v = v[:at]
    v = v[:6]
    for suf in _VALUE_SUFFIX:
        if v.endswith(suf) and len(v) > len(suf):
            v = v[:-len(suf)]
            break
    return v

_ACTION_GROUPS = [
    ("输入", ("填写", "输入")),
    ("选择", ("选择", "选中", "勾选")),
    ("点击", ("点击", "勾选", "选中")),
    ("打开", ("打开", "展开", "点击")),
    ("拖动", ("拖动", "调整", "调到")),
    ("设置", ("设置", "调整", "改为", "调到")),
    ("切换", ("切换", "选择", "点击")),
    ("开启", ("开启", "勾选", "点击")),
    ("删除", ("删除",)),
    ("确认", ("确认", "点击")),
    ("提交", ("提交", "点击")),
    ("查看", ("查看", "显示", "点击")),
]
_OBJECT = re.compile(
    r"([一-鿿A-Za-z0-9]{2,12}?)(?:输入框|下拉菜单|下拉框|单选按钮|"
    r"复选框|按钮|滑杆|滑块)")
_RESULT_FAMILIES = [
    ("显示", ("显示", "提示")),
    ("成功", ("成功",)),
    ("弹出", ("弹出", "弹窗", "对话框")),
    ("消失", ("消失", "删除")),
    ("出现", ("出现", "加入", "列表中")),
    ("进入", ("进入",)),
    ("保存", ("保存",)),
    ("选中", ("选中", "高亮")),
]


def _norm_text(text: str) -> str:
    return re.sub(r"[\s‘’“”'\"「」]+", "", text or "")


def extract_entities(text: str) -> dict[str, set[str]]:
    """Salient entities by slot; see module docstring for the rules."""
    text = text or ""
    out: dict[str, set[str]] = {}
    for v in _DATE.findall(text):
        out.setdefault("date", set()).add(v)
    for v in _CODE.findall(text):
        if not _DATE.fullmatch(v):
            out.setdefault("code", set()).add(v.upper())
    for v in _AMOUNT.findall(text):
        out.setdefault("amount", set()).add(v)
    for num, unit in _NUM_UNIT.findall(text):
        out.setdefault(f"num:{unit}", set()).add(num)
    # Overlapping scan: 选择费用类别为餐饮 must yield both 费用类别
    # and 餐饮, so advance past the verb only, not the whole match.
    pos = 0
    while True:
        m = _VALUE.search(text, pos)
        if not m:
            break
        v = _clean_value(m.group(1))
        if len(v) >= 2 and v not in _VALUE_STOP:
            out.setdefault("value", set()).add(v)
        pos = m.start() + 1
    return out


def _entity_found(slot: str, value: str, gen_text: str,
                  gen_entities: dict[str, set[str]]) -> bool:
    if value in gen_entities.get(slot, set()):
        return True
    if slot.startswith("num:"):
        # 改为8 satisfies gold 8人: bare number present, unit dropped.
        return re.search(rf"(?<!\d){re.escape(value)}(?!\d)",
                         gen_text) is not None
    return _norm_text(value) in _norm_text(gen_text)


def _pair_entities(gold_step, gen_step) -> dict:
    gold_text, gen_text = _step_text(gold_step), _step_text(gen_step)
    gold_ent = extract_entities(gold_text)
    gen_ent = extract_entities(gen_text)
    total = found = 0
    missing: list[str] = []
    conflicts: list[dict] = []
    for slot, values in sorted(gold_ent.items()):
        for v in sorted(values):
            total += 1
            if _entity_found(slot, v, gen_text, gen_ent):
                found += 1
            else:
                missing.append(f"{slot}={v}")
                others = sorted(gen_ent.get(slot, set()) - values)
                if slot != "value" and others:
                    conflicts.append({"slot": slot, "gold_value": v,
                                      "generated_values": others})
    # Action: first gold verb (title first) with a synonym in gen.
    action_ok = None
    for verb, synonyms in _ACTION_GROUPS:
        if verb in gold_text:
            action_ok = any(s in gen_text for s in synonyms)
            break
    # Object: noun before a control suffix in gold.
    object_ok = None
    objs = []
    for raw in _OBJECT.findall(gold_text):
        obj = re.sub(r"^(在|点击|打开|将|把|选择|选中|勾选|拖动)+", "",
                     raw)[-8:]
        if len(obj) >= 2:
            objs.append(obj)
    if objs:
        object_ok = any(_norm_text(o) in _norm_text(gen_text)
                        for o in objs)
    # Result: gold result-marker family present in gen.
    result_ok = None
    for marker, family in _RESULT_FAMILIES:
        if marker in gold_text:
            result_ok = any(f in gen_text for f in family)
            break
    return {"entity_total": total, "entity_found": found,
            "missing_entities": missing, "conflicts": conflicts,
            "action_ok": action_ok, "object_ok": object_ok,
            "result_ok": result_ok}


def evaluate(gold: list, generated: list,
             threshold: float = 0.35,
             screenshot_tolerance_s: float = 2.0) -> dict:
    """Order-preserving one-to-one matching; returns metrics + detail."""
    n, m = len(gold), len(generated)
    sim = [[similarity(gold[i], generated[j]) for j in range(m)]
           for i in range(n)]
    # DP over (gold i, generated j): best (matches, total_sim, pairs).
    # Order-preserving by construction.
    dp: list[list[tuple[int, float, list]]] = [
        [(0, 0.0, [])] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best = max(dp[i + 1][j], dp[i][j + 1],
                       key=lambda t: (t[0], t[1]))
            if sim[i][j] >= threshold:
                c, s, pairs = dp[i + 1][j + 1]
                cand = (c + 1, s + sim[i][j], [(i, j)] + pairs)
                if (cand[0], cand[1]) > (best[0], best[1]):
                    best = cand
            dp[i][j] = best
    pairs = dp[0][0][2]
    matched_gold = {i for i, _ in pairs}
    matched_gen = {j for _, j in pairs}
    # Order accuracy: among all matched pairs, fraction whose gold
    # order agrees with generated order. The DP already enforces
    # order, so also check the best unconstrained match per gold step
    # to surface genuinely out-of-order generation.
    unconstrained = []
    for i in range(n):
        if m and max(sim[i]) >= threshold:
            unconstrained.append((i, max(range(m), key=lambda j: sim[i][j])))
    agree = total = 0
    for a in range(len(unconstrained)):
        for b in range(a + 1, len(unconstrained)):
            total += 1
            if (unconstrained[a][1] - unconstrained[b][1]) * \
                    (unconstrained[a][0] - unconstrained[b][0]) > 0:
                agree += 1
    recall = len(pairs) / n if n else 0.0
    precision = len(pairs) / m if m else 0.0
    f1 = (2 * precision * recall / (precision + recall)
          if precision + recall else 0.0)
    # Screenshot/evidence match: only scored where gold is anchored.
    anchored = shot_ok = 0
    executable = 0
    for i, j in pairs:
        g_ts, g_fi = _anchor(gold[i])
        j_ts, j_fi = _anchor(generated[j])
        if g_ts is not None or g_fi is not None:
            anchored += 1
            if (g_ts is not None and j_ts is not None
                    and abs(g_ts - j_ts) <= screenshot_tolerance_s) or \
                    (g_ts is None and g_fi is not None
                     and g_fi == j_fi):
                shot_ok += 1
        detail = generated[j].get("detail", "") \
            if isinstance(generated[j], dict) else ""
        if isinstance(detail, str) and len(detail.strip()) >= 8 \
                and _evidence_bound(generated[j]):
            executable += 1
    evidence_coverage = (sum(1 for s in generated
                             if _evidence_bound(s)) / m) if m else 0.0
    # Entity layer over matched pairs.
    pair_detail = {}
    ent_total = ent_found = conflict_pairs = 0
    axis = {"action": [0, 0], "object": [0, 0], "result": [0, 0]}
    entity_conflicts = []
    for i, j in pairs:
        d = _pair_entities(gold[i], generated[j])
        pair_detail[(i, j)] = d
        ent_total += d["entity_total"]
        ent_found += d["entity_found"]
        if d["conflicts"]:
            conflict_pairs += 1
            for c in d["conflicts"]:
                entity_conflicts.append({"gold": i, "generated": j,
                                         **c})
        for name in axis:
            ok = d[f"{name}_ok"]
            if ok is not None:
                axis[name][1] += 1
                axis[name][0] += bool(ok)
    unsupported_evidence = sum(
        1 for j, s in enumerate(generated)
        if j not in matched_gen or not _evidence_bound(s))
    return {
        "gold_steps": n, "generated_steps": m, "matched": len(pairs),
        "recall": round(recall, 4), "miss_rate": round(1 - recall, 4),
        "precision": round(precision, 4), "f1": round(f1, 4),
        "unsupported_step_rate": round(1 - precision, 4) if m else 0.0,
        "evidence_unsupported_rate": (
            round(unsupported_evidence / m, 4) if m else 0.0),
        "entity_accuracy": (round(ent_found / ent_total, 4)
                            if ent_total else None),
        "entity_total": ent_total, "entity_found": ent_found,
        "entity_conflicts": entity_conflicts,
        "entity_conflict_rate": (round(conflict_pairs / len(pairs), 4)
                                 if pairs else 0.0),
        "action_accuracy": (round(axis["action"][0] / axis["action"][1], 4)
                            if axis["action"][1] else None),
        "object_accuracy": (round(axis["object"][0] / axis["object"][1], 4)
                            if axis["object"][1] else None),
        "result_accuracy": (round(axis["result"][0] / axis["result"][1], 4)
                            if axis["result"][1] else None),
        "evidence_coverage": round(evidence_coverage, 4),
        "screenshot_match": (round(shot_ok / anchored, 4)
                             if anchored else None),
        "screenshot_anchored_pairs": anchored,
        "screenshot_tolerance_s": screenshot_tolerance_s,
        "executability_proxy": round(executable / n, 4) if n else 0.0,
        "order_accuracy": round(agree / total, 4) if total else 1.0,
        "threshold": threshold,
        "pairs": [{"gold": i, "generated": j,
                   "similarity": round(sim[i][j], 3),
                   "gold_timestamp_s": _anchor(gold[i])[0],
                   "generated_timestamp_s": _anchor(generated[j])[0],
                   "generated_frame_index": _anchor(generated[j])[1],
                   "gold_title": _step_text(gold[i])[:80],
                   "generated_title": _step_text(generated[j])[:80],
                   "missing_entities":
                       pair_detail[(i, j)]["missing_entities"],
                   "entity_conflicts": pair_detail[(i, j)]["conflicts"],
                   "action_ok": pair_detail[(i, j)]["action_ok"],
                   "object_ok": pair_detail[(i, j)]["object_ok"],
                   "result_ok": pair_detail[(i, j)]["result_ok"]}
                  for i, j in pairs],
        "missed_gold": [i for i in range(n) if i not in matched_gold],
        "extra_generated": [j for j in range(m) if j not in matched_gen],
    }


def _md_cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def render_markdown(name: str, result: dict) -> str:
    shot = result.get("screenshot_match")
    shot_text = (f"{shot:.0%}（{result.get('screenshot_anchored_pairs', 0)}"
                 f" 对有锚点）" if shot is not None
                 else "n/a（gold 未标时间戳/帧锚点）")
    lines = [
        f"## {_md_cell(name)}", "",
        f"- gold {result['gold_steps']} 步 / 生成 {result['generated_steps']} 步"
        f" / 匹配 {result['matched']} 步",
        f"- 召回率 {result['recall']:.0%}（漏步率 {result['miss_rate']:.0%}）"
        f" · 精确率 {result['precision']:.0%} · F1 {result['f1']:.2f}"
        f" · 顺序正确率 {result['order_accuracy']:.0%}",
        f"- 无证据步骤率 {result.get('unsupported_step_rate', 0):.0%}"
        f" · 证据覆盖率 {result.get('evidence_coverage', 0):.0%}"
        f" · 截图匹配 {shot_text}"
        f" · 可执行性代理 {result.get('executability_proxy', 0):.0%}"
        f"（结构代理，非人工实测）",
        f"- 实体准确率 "
        + (f"{result['entity_accuracy']:.0%}"
           f"（{result.get('entity_found', 0)}/"
           f"{result.get('entity_total', 0)} 个日期/编号/数值/值短语）"
           if result.get("entity_accuracy") is not None
           else "n/a（gold 无可抽取实体）")
        + f" · 实体冲突率 {result.get('entity_conflict_rate', 0):.0%}"
        + "".join(
            f" · {label} "
            + (f"{result[key]:.0%}" if result.get(key) is not None
               else "n/a")
            for label, key in (("动作", "action_accuracy"),
                               ("对象", "object_accuracy"),
                               ("结果", "result_accuracy"))),
        "", "| gold | 生成 | 相似度 | gold 步骤 | 生成步骤 |",
        "|---|---|---|---|---|",
    ]
    for p in result["pairs"]:
        lines.append(
            f"| {p['gold'] + 1} | {p['generated'] + 1} | "
            f"{p['similarity']:.2f} | {_md_cell(p['gold_title'])} | "
            f"{_md_cell(p['generated_title'])} |")
    for c in result.get("entity_conflicts", []):
        lines.append(
            f"\n⚠️ 实体冲突：gold 步骤 {c['gold'] + 1} 的 "
            f"{c['slot']}={c['gold_value']}，生成步骤 {c['generated'] + 1} "
            f"写成了 {'/'.join(c['generated_values'])}（对象误读）")
    if result["missed_gold"]:
        lines.append(f"\n漏掉的 gold 步骤序号: "
                     f"{[i + 1 for i in result['missed_gold']]}")
    if result["extra_generated"]:
        lines.append(f"多出的生成步骤序号: "
                     f"{[j + 1 for j in result['extra_generated']]}")
    return "\n".join(lines) + "\n"
