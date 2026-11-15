"""Turn a :class:`~panel.industry_research.sources.Gathered` snapshot into report content.

Same chain as the due-diligence generator (Q163): one model call per part (only points that
have sources are sent), the anti-hallucination cleaning chain on every model text, program
status corrections (no valid citation / fetch error -> "资料不足"), one consistency review,
one summary over verified conclusions only, and a materials checklist whose fixed texts come
only from the framework (appendix A).  Model failures never raise; :class:`WorkspaceChanged`
does.
"""

import re
from dataclasses import fields

from panel.ai import consistency, guard
from panel.ai.guard import Source
from panel.briefing import clean
from panel.briefing.ai_parts import _fit
from panel.briefing.generate import (
    FATAL_KINDS,
    UNPARSEABLE,
    WorkspaceChanged,
    _OutputError,
    _Usage,
    _ensure_workspace,
    _json_call,
    _messages,
)
from panel.industry_research import framework
from panel.llm.client import LlmError

__all__ = ["run", "WorkspaceChanged"]

PART_BUDGET = 14000
PART_MAX_TOKENS = 2500
SUMMARY_BUDGET = 8000
SUMMARY_MAX_TOKENS = 800
ESTIMATE = {"industry": 91800, "stock": 91800, "fund": 75300}  # Q167
NO_GROUNDED_SUMMARY = "资料库中该行业的资料不足，本报告主要列出建议去找的资料。"
LIBRARY_DOWN_SUMMARY = "资料库检索暂时不可用，本报告未能使用资料库资料。"
PART_FAILED ="本部分生成失败，可重新生成"
NO_RESULT = "模型未给出有效结论"
NO_CITATION = "没有可核对的出处"
FETCH_ERROR = "数据暂时取不到："
OVER_BUDGET = "资料超出场景预算，已跳过大模型调用"
SUMMARY_CHARS = 200
SUMMARY_TITLES = {"industry": "摘要", "stock": "对这家公司意味着什么", "fund": "这只基金的行业押注"}
_POINT_ID = re.compile(r"(?<![\d-])\d-\d(?![\d-])")

_STATUS = {
    "有依据": "grounded",
    "资料不足": "missing",
    "待补充": "missing",
    "grounded": "grounded",
    "missing": "missing",
}
_TRAILING = "。.！!，,；;、 \t\r\n"
_CHECK_FIELDS = {f.name for f in fields(guard.NumberCheck)}
_SUMMARY_FOCUS = {
    "industry": "简洁概括产业链、供需、竞争格局、景气度四部分已核实的结论",
    "stock": "写这些行业因素对这家公司可能意味着什么（只用已核实结论，不给买卖建议）",
    "fund": "写这只基金押注了哪些行业、各占多少权重，以及各行业已核实的要点",
}


def _status(value) -> str | None:
    if not isinstance(value, str):
        return None
    key = value.strip().rstrip(_TRAILING).strip()
    return _STATUS.get(key) or _STATUS.get(key.lower())


def _str(value) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


# ------------------------------------------------------------------ part prompt


def _part_messages(params: dict, title: str, points: list, by_point: dict, batch: list[Source]) -> list[dict]:
    present = {source.id for source in batch}
    writing = params.get("writing") or ""
    tone = params.get("tone") or ""
    max_chars = params.get("max_chars") or 150
    lines = [f"请对以下行业研究要点（{title}）逐条判断。"]
    for p in points:
        ids = [i for i in by_point.get(p.id) or [] if i in present]
        lines.append(
            f"- 要点 {p.id} {p.title}：可用资料编号 "
            + ("、".join(str(i) for i in ids) if ids else "无")
            + f"；要回答的问题（只作判断依据，不要在结论里复述）：{p.question}"
        )
    if writing:
        lines.append(f"写作要求：{writing}")
    if tone:
        lines.append(f"口吻：{tone}。")
    lines += [
        "只用【资料】回答；不给买卖建议、不做盈利预测；重点看边际变化（在变好还是变差）。",
        f"每个要点的结论不超过 {max_chars} 字。",
        "状态只能是“有依据”“资料不足”之一：资料足以回答时写“有依据”，"
        "结论必须引用该要点自己的资料编号 [n]；资料不足时写“资料不足”，并在 missing 里写缺什么。",
        "资料里带〔F编号〕的数字，引用时只写〔F编号〕，不要自己改写数字。",
        "只输出 JSON 数组，不要输出其他文字，格式："
        '[{"id": "1-1", "status": "有依据" 或 "资料不足", '
        '"text": "结论……[n]", "missing": "缺什么"}]。id 只写编号（如 1-1），每个要点一条。'
        '引用资料只写 [n]，不要在正文里写“资料3”这样的文字。',
    ]
    return _messages("【资料】\n" + guard.format_sources(batch) + "\n\n" + "\n".join(lines))


def _part_parser(wanted: set[str]):
    def parse(data) -> dict[str, dict]:
        if not isinstance(data, list):
            raise ValueError("结果不是数组")
        out: dict[str, dict] = {}
        for item in data:
            if not isinstance(item, dict):
                continue
            pid = item.get("id")
            if isinstance(pid, str):
                m = _POINT_ID.search(pid)  # the model may echo "要点 1-1"
                pid = m.group(0) if m else pid.strip()
            if pid in wanted and pid not in out:
                out[pid] = item
        if not out:
            raise ValueError("没有可用的要点结果")
        return out

    return parse


def _part_sources(sent: list, gathered) -> list[Source]:
    by_id = {source.id: source for source in gathered.sources}
    ordered: list[int] = []
    for p in sent:
        for sid in gathered.by_point.get(p.id) or []:
            if sid in by_id and sid not in ordered:
                ordered.append(sid)
    return [by_id[sid] for sid in ordered]


def _call_part(ctx, params, title, sent, gathered, *, model, usage, expected_ws):
    sources = _part_sources(sent, gathered)

    def build(batch):
        return _part_messages(params, title, sent, gathered.by_point, batch)

    selected = _fit(sources, build, PART_BUDGET)
    if not selected:
        raise _OutputError(OVER_BUDGET)
    _ensure_workspace(ctx, expected_ws)
    answers = _json_call(
        ctx, "industry_part", build(selected), model=model, max_tokens=PART_MAX_TOKENS,
        budget=PART_BUDGET, validate=_part_parser({p.id for p in sent}), usage=usage,
    )
    return answers, {source.id: source for source in selected}


# ----------------------------------------------------------------------- points


_PROSE_REF = re.compile(r"资料\s*(\d{1,3}(?:\s*[、,，和与及]\s*\d{1,3})*)")
_CR = re.compile(r"CR\s*(\d{1,2})")
_CN = "零一二三四五六七八九十"
_SPACED_CITE = re.compile(r"(〔F\d+-\d+〕)\s+(\[\d+\])")


def normalize_refs(text: str) -> str:
    """模型在正文里写"资料3""CR4"：前者改成出处 [3]，后者改成中文，免得被当成未核实数字删掉
    （真实试用 2026-11-15）。"""
    text = _SPACED_CITE.sub(r"\1\2", text)  # "〔F〕 [n]" → "〔F〕[n]"，填数时不再重复出处
    text = _PROSE_REF.sub(lambda m: "".join(f"[{n}]" for n in re.findall(r"\d+", m.group(1))), text)
    return _CR.sub(lambda m: f"前{_CN[int(m.group(1))] if int(m.group(1)) <= 10 else m.group(1)}家集中度", text)


class _Tally:
    def __init__(self):
        self.checks: list[dict] = []
        self.removed = 0

    def clean(self, text: str | None, by_id: dict) -> tuple[str | None, list[dict]]:
        if not text:
            return None, []
        cleaned, checks, removed = clean.clean_text(normalize_refs(text), by_id)
        self.removed += removed
        cleaned = cleaned.strip()
        if not cleaned:
            return None, []
        return cleaned, checks

    def keep(self, checks: list[dict]) -> None:
        self.checks.extend(checks)

    def summary(self) -> dict:
        objs = [
            guard.NumberCheck(**{k: v for k, v in check.items() if k in _CHECK_FIELDS})
            for check in self.checks
        ]
        return {**guard.summary(objs), "removed": self.removed}


def _point(p, gathered, *, sent: bool, failure: str | None, answer: dict | None,
           by_id: dict, tally: _Tally) -> dict:
    own = list(gathered.by_point.get(p.id) or [])
    text, checks, missing, missing_checks = None, [], None, []
    program = None
    if failure is not None:
        status, program = "missing", failure
    elif not sent:
        status = "missing"
    else:
        status = _status((answer or {}).get("status"))
        if answer is not None:
            text, checks = tally.clean(_str(answer.get("text")), by_id)
            missing, missing_checks = tally.clean(_str(answer.get("missing")), by_id)
        if status is None:
            status, program = "missing", NO_RESULT
        elif status == "grounded":
            cited = set(consistency.cited_ids(text or ""))
            if not cited & set(own):
                status, program = "missing", NO_CITATION  # unsourced "有依据" is not shown
                text, checks = None, []
    errors = gathered.errors.get(p.id) or []
    if errors:
        if status == "grounded":
            status = "missing"
            text, checks = None, []
        program = FETCH_ERROR + "、".join(errors)
    reasons = [r for r in (program, gathered.notes.get(p.id)) if r]
    tally.keep(checks)
    if status == "missing":
        tally.keep(missing_checks)
    return {
        "id": p.id,
        "title": p.title,
        "status": status,
        "text": text,
        "checks": checks,
        "sources": own,
        "missing": missing if status == "missing" else None,
        "reason": "；".join(reasons) or None,
        "consistency": None,
    }


# ---------------------------------------------------------------------- summary


def _summary_messages(kind: str, conclusions: list[str], batch: list[Source]) -> list[dict]:
    instruction = (
        f"请根据【已核实结论】写“{SUMMARY_TITLES[kind]}”，不超过 {SUMMARY_CHARS} 字：{_SUMMARY_FOCUS[kind]}。"
        f"只能使用这些结论{'和资料' if kind == 'fund' else ''}里的内容，不得引入新的数字、新的事实或新的来源；"
        "沿用结论里的来源编号 [n]，不评价好坏、不给买卖建议。\n"
        '只输出 JSON 对象，不要输出其他文字，格式：{"summary": "……[n]"}。'
    )
    return _messages(
        "【资料】\n" + guard.format_sources(batch)
        + "\n\n【已核实结论】\n" + "\n".join(conclusions)
        + "\n\n" + instruction
    )


def _summary_parse(data) -> str:
    text = _str(data.get("summary")) if isinstance(data, dict) else None
    if text is None:
        raise ValueError("摘要为空")
    return text


def _summary(ctx, kind, grounded: list[dict], gathered, *, model, usage, expected_ws, tally):
    by_id = {source.id: source for source in gathered.sources}
    wanted: list[int] = []
    conclusions = []
    for item in grounded:
        conclusions.append(f"- {item['id']} {item['title']}：{item['text']}")
        for sid in consistency.cited_ids(item["text"]):
            if sid in by_id and sid not in wanted:
                wanted.append(sid)
    if kind == "fund":
        for sid in gathered.summary_sources:
            if sid in by_id and sid not in wanted:
                wanted.append(sid)
    sources = [by_id[sid] for sid in wanted]
    selected = _fit(sources, lambda batch: _summary_messages(kind, conclusions, batch), SUMMARY_BUDGET)
    if not selected:
        raise _OutputError(OVER_BUDGET)
    _ensure_workspace(ctx, expected_ws)
    text = _json_call(
        ctx, "industry_summary", _summary_messages(kind, conclusions, selected), model=model,
        max_tokens=SUMMARY_MAX_TOKENS, budget=SUMMARY_BUDGET, validate=_summary_parse, usage=usage,
    )
    cleaned, checks = tally.clean(text, {source.id: source for source in selected})
    if cleaned is None:
        raise _OutputError(UNPARSEABLE)
    tally.keep(checks)
    return {"title": SUMMARY_TITLES[kind], "text": cleaned, "checks": checks}


# -------------------------------------------------------------------------- run


def _progress(on_progress, text: str) -> None:
    if on_progress is not None:
        on_progress(text)


def _plan(gathered, kind: str) -> list[tuple[str, str, list]]:
    """``(part key, part title, points)`` for the report kind."""
    if kind == "fund":
        return [
            (str(s["index"]), f"{s['industry']}（合计占比 {float(s['weight_pct']):.2f}%）",
             framework.fund_points(s["index"]))
            for s in gathered.sections
        ]
    points = framework.points_for(kind)
    return [(key, title, [p for p in points if p.part == key]) for key, title in framework.PARTS]


def _no_materials(text: str) -> bool:
    text = (text or "").strip()
    return not text or text.startswith("无")


def run(ctx, gathered, template: dict, *, model=None, expected_ws=None, on_progress=None) -> dict:
    params = (template or {}).get("params") or {}
    kind = (gathered.subject or {}).get("kind") or "industry"
    usage = _Usage()
    tally = _Tally()
    fatal: str | None = None
    parts = []
    all_points = []

    for index, (key, title, points) in enumerate(_plan(gathered, kind), start=1):
        all_points += points
        sent = [p for p in points if gathered.by_point.get(p.id)]
        answers: dict = {}
        by_id: dict = {}
        error = failure = None
        if fatal is not None:
            error = failure = fatal
        elif sent:
            _progress(on_progress, f"第 {index} 部分")
            try:
                answers, by_id = _call_part(
                    ctx, params, title, sent, gathered,
                    model=model, usage=usage, expected_ws=expected_ws,
                )
            except LlmError as exc:
                error = exc.message
                if exc.kind in FATAL_KINDS:
                    fatal = failure = exc.message
                else:
                    failure = PART_FAILED
            except _OutputError as exc:
                error, failure = str(exc), PART_FAILED
        sent_ids = {p.id for p in sent}
        parts.append({
            "key": key,
            "title": title,
            "error": error,
            "points": [
                _point(p, gathered, sent=p.id in sent_ids, failure=failure,
                       answer=answers.get(p.id), by_id=by_id, tally=tally)
                for p in points
            ],
        })

    items = [item for part in parts for item in part["points"]]
    grounded = [item for item in items if item["status"] == "grounded"]

    consistency_done = False
    if fatal is None and grounded:
        _ensure_workspace(ctx, expected_ws)
        _progress(on_progress, "复核")
        try:
            verdicts, ran = consistency.review_highlights(
                ctx, {}, None, gathered.sources,
                [{"text": item["text"]} for item in grounded],
                model=model, usage=usage, scene="industry_review",
            )
        except LlmError:
            verdicts, ran = [], False
        if ran:
            consistency_done = True
            by_index = {verdict["index"]: verdict for verdict in verdicts}
            for number, item in enumerate(grounded, start=1):
                verdict = by_index.get(number)
                if verdict is not None:
                    item["consistency"] = {
                        "consistent": verdict["consistent"],
                        "reason": verdict["reason"],
                    }

    usable = [
        item for item in grounded
        if (item["consistency"] or {}).get("consistent") is not False
    ]
    summary, summary_error = None, None
    if fatal is not None:
        summary_error = fatal
    elif not usable:
        text = LIBRARY_DOWN_SUMMARY if gathered.library_error else NO_GROUNDED_SUMMARY
        summary = {"title": SUMMARY_TITLES[kind], "text": text, "checks": []}
    else:
        _progress(on_progress, "摘要")
        try:
            summary = _summary(
                ctx, kind, usable, gathered,
                model=model, usage=usage, expected_ws=expected_ws, tally=tally,
            )
        except LlmError as exc:
            summary_error = exc.message
        except _OutputError as exc:
            summary_error = str(exc)

    by_point = {p.id: p for p in all_points}
    materials = []
    for item in items:
        p = by_point[item["id"]]
        if item["status"] == "missing" and not _no_materials(p.materials):
            materials.append({
                "point": item["id"],
                "text": p.materials,
                "note": item["missing"] or item["reason"],
            })

    return {
        "summary": summary,
        "summary_error": summary_error,
        "parts": parts,
        "checklists": {"materials": materials},
        "consistency_done": consistency_done,
        "library_error": gathered.library_error,
        "library_refs": dict(gathered.library_refs),
        "verification": tally.summary(),
        "usage": usage.as_dict(),
    }
