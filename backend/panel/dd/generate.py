"""Turn a :class:`~panel.dd.sources.Gathered` snapshot into due-diligence report content.

Design 5.1: one model call per part (only checkpoints that have sources are sent), the
anti-hallucination cleaning chain on every model text, program status corrections
(no valid citation / fetch error -> "待补充"), one consistency review of the grounded
conclusions, one summary call over verified conclusions only, and checklists whose
fixed texts come only from the framework (appendix A).  Model failures never raise;
:class:`WorkspaceChanged` does.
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
from panel.dd import framework
from panel.llm.client import LlmError

__all__ = ["run", "WorkspaceChanged"]

PART_BUDGET = 14000
PART_MAX_TOKENS = 2500
SUMMARY_BUDGET = 8000
SUMMARY_MAX_TOKENS = 800
ESTIMATE_TOKENS = 108300  # Q133: 5×(14000+2500) + (8000+800) + (16000+1000)
NO_GROUNDED_SUMMARY = "公开资料不足，本报告主要列出待补充材料和访谈问题。"
PART_FAILED = "本部分生成失败，可重新生成"
_CHECKPOINT_ID = re.compile(r"(?<![\d-])\d-\d(?![\d-])")
NO_RESULT = "模型未给出有效结论"
NO_CITATION = "没有可核对的出处"
FETCH_ERROR = "数据暂时取不到："
OVER_BUDGET = "资料超出场景预算，已跳过大模型调用"
SUMMARY_CHARS = 200

_STATUS = {
    "有依据": "grounded",
    "待补充": "missing",
    "需要访谈": "interview",
    "grounded": "grounded",
    "missing": "missing",
    "interview": "interview",
}
_TRAILING = "。.！!，,；;、 \t\r\n"
_CHECK_FIELDS = {f.name for f in fields(guard.NumberCheck)}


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


def _part_messages(
    params: dict, title: str, checkpoints: list, by_checkpoint: dict, batch: list[Source]
) -> list[dict]:
    present = {source.id for source in batch}
    writing = params.get("writing") or ""
    tone = params.get("tone") or ""
    max_chars = params.get("max_chars") or 150
    lines = [f"请对以下尽调检查点（{title}）逐条判断。"]
    for cp in checkpoints:
        ids = [i for i in by_checkpoint.get(cp.id) or [] if i in present]
        lines.append(
            f"- 检查点 {cp.id} {cp.title}：可用资料编号 "
            + ("、".join(str(i) for i in ids) if ids else "无")
            + f"；要判断的问题（只作判断依据，不要在结论里复述）：{cp.question}"
        )
    if writing:
        lines.append(f"写作要求：{writing}")
    if tone:
        lines.append(f"口吻：{tone}。")
    lines += [
        f"每个检查点的结论不超过 {max_chars} 字。",
        "状态只能是“有依据”“待补充”“需要访谈”之一：资料足以回答时写“有依据”，"
        "结论必须引用该检查点自己的资料编号 [n]；资料不足时写“待补充”，并在 missing 里写缺什么；"
        "必须当面问管理人才能判断时写“需要访谈”。",
        "资料里带〔F编号〕的数字，引用时只写〔F编号〕，不要自己改写数字。",
        "只输出 JSON 数组，不要输出其他文字，格式："
        '[{"id": "1-1", "status": "有依据" 或 "待补充" 或 "需要访谈", '
        '"text": "结论……[n]", "missing": "缺什么"}]。id 只写编号（如 1-1），每个检查点一条。',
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
            cid = item.get("id")
            if isinstance(cid, str):
                # the model may echo the prompt label: "检查点 1-1" -> "1-1"
                m = _CHECKPOINT_ID.search(cid)
                cid = m.group(0) if m else cid.strip()
            if cid in wanted and cid not in out:  # extra ids ignored, first one wins
                out[cid] = item
        if not out:
            raise ValueError("没有可用的检查点结果")
        return out

    return parse


def _part_sources(sent: list, gathered) -> list[Source]:
    by_id = {source.id: source for source in gathered.sources}
    ordered: list[int] = []
    for cp in sent:
        for sid in gathered.by_checkpoint.get(cp.id) or []:
            if sid in by_id and sid not in ordered:
                ordered.append(sid)
    return [by_id[sid] for sid in ordered]


def _call_part(ctx, params, title, sent, gathered, *, model, usage, expected_ws):
    """Returns ``(answers by cid, by_id of the sources the model saw)``."""
    sources = _part_sources(sent, gathered)

    def build(batch):
        return _part_messages(params, title, sent, gathered.by_checkpoint, batch)

    selected = _fit(sources, build, PART_BUDGET)
    if not selected:
        raise _OutputError(OVER_BUDGET)
    _ensure_workspace(ctx, expected_ws)
    answers = _json_call(
        ctx,
        "dd_part",
        build(selected),
        model=model,
        max_tokens=PART_MAX_TOKENS,
        budget=PART_BUDGET,
        validate=_part_parser({cp.id for cp in sent}),
        usage=usage,
    )
    return answers, {source.id: source for source in selected}


# ------------------------------------------------------------------ checkpoints


class _Tally:
    def __init__(self):
        self.checks: list[dict] = []
        self.removed = 0

    def clean(self, text: str | None, by_id: dict) -> tuple[str | None, list[dict]]:
        if not text:
            return None, []
        cleaned, checks, removed = clean.clean_text(text, by_id)
        self.removed += removed
        cleaned = cleaned.strip()
        if not cleaned:
            return None, []
        return cleaned, checks

    def keep(self, checks: list[dict]) -> None:
        """Count the checks of a text that stays in the report."""
        self.checks.extend(checks)

    def summary(self) -> dict:
        objs = [
            guard.NumberCheck(**{k: v for k, v in check.items() if k in _CHECK_FIELDS})
            for check in self.checks
        ]
        return {**guard.summary(objs), "removed": self.removed}


def _checkpoint(cp, gathered, *, public: bool, sent: bool, failure: str | None,
                answer: dict | None, by_id: dict, tally: _Tally) -> dict:
    own = list(gathered.by_checkpoint.get(cp.id) or [])
    text, checks, missing, missing_checks = None, [], None, []
    program = None
    if failure is not None:
        status, program = "missing", failure
    elif not sent:
        default = cp.default_public if public else cp.default_private
        status = "missing" if default == "grounded" else default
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
                # an unsourced "有依据" sentence is not shown at all
                status, program = "missing", NO_CITATION
                text, checks = None, []
    errors = gathered.errors.get(cp.id) or []
    if errors:
        if status == "grounded":
            status = "missing"
        program = FETCH_ERROR + "、".join(errors)
    reasons = [r for r in (program, gathered.notes.get(cp.id)) if r]
    tally.keep(checks)
    if status == "missing":
        tally.keep(missing_checks)
    questions = []
    if status == "interview" or (status == "missing" and cp.ask_when_missing):
        questions = [cp.question]
    return {
        "id": cp.id,
        "title": cp.title,
        "status": status,
        "text": text,
        "checks": checks,
        "sources": own,
        "missing": missing if status == "missing" else None,
        "reason": "；".join(reasons) or None,
        "questions": questions,
        "groups": list(gathered.groups.get(cp.id) or []),
        "consistency": None,
    }


# ---------------------------------------------------------------------- summary


def _summary_messages(conclusions: list[str], batch: list[Source]) -> list[dict]:
    instruction = (
        f"请根据【已核实结论】写一段整体摘要，不超过 {SUMMARY_CHARS} 字。"
        "只能使用这些结论里的内容，不得引入新的数字、新的事实或新的来源；"
        "沿用结论里的来源编号 [n]，不评价好坏、不给买卖建议。\n"
        '只输出 JSON 对象，不要输出其他文字，格式：{"summary": "摘要……[n]"}。'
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


def _summary(ctx, grounded: list[dict], gathered, *, model, usage, expected_ws, tally):
    by_id = {source.id: source for source in gathered.sources}
    wanted: list[int] = []
    conclusions = []
    for item in grounded:
        conclusions.append(f"- {item['id']} {item['title']}：{item['text']}")
        for sid in consistency.cited_ids(item["text"]):
            if sid in by_id and sid not in wanted:
                wanted.append(sid)
    sources = [by_id[sid] for sid in wanted]
    selected = _fit(sources, lambda batch: _summary_messages(conclusions, batch), SUMMARY_BUDGET)
    if not selected:
        raise _OutputError(OVER_BUDGET)
    _ensure_workspace(ctx, expected_ws)
    text = _json_call(
        ctx,
        "dd_summary",
        _summary_messages(conclusions, selected),
        model=model,
        max_tokens=SUMMARY_MAX_TOKENS,
        budget=SUMMARY_BUDGET,
        validate=_summary_parse,
        usage=usage,
    )
    cleaned, checks = tally.clean(text, {source.id: source for source in selected})
    if cleaned is None:
        raise _OutputError(UNPARSEABLE)
    tally.keep(checks)
    return {"text": cleaned, "checks": checks}


# -------------------------------------------------------------------------- run


def _progress(on_progress, text: str) -> None:
    if on_progress is not None:
        on_progress(text)


def run(ctx, gathered, template: dict, *, model=None, expected_ws=None, on_progress=None) -> dict:
    params = (template or {}).get("params") or {}
    public = (gathered.subject or {}).get("kind") == "public"
    usage = _Usage()
    tally = _Tally()
    fatal: str | None = None
    parts = []

    for index, (key, title) in enumerate(framework.PARTS, start=1):
        cps = [cp for cp in framework.CHECKPOINTS if cp.part == key]
        sent = [cp for cp in cps if gathered.by_checkpoint.get(cp.id)]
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
        sent_ids = {cp.id for cp in sent}
        parts.append({
            "key": key,
            "title": title,
            "error": error,
            "checkpoints": [
                _checkpoint(
                    cp, gathered, public=public, sent=cp.id in sent_ids, failure=failure,
                    answer=answers.get(cp.id), by_id=by_id, tally=tally,
                )
                for cp in cps
            ],
        })

    items = [item for part in parts for item in part["checkpoints"]]
    grounded = [item for item in items if item["status"] == "grounded"]

    consistency_done = False
    if fatal is None and grounded:
        _ensure_workspace(ctx, expected_ws)
        _progress(on_progress, "复核")
        try:
            verdicts, ran = consistency.review_highlights(
                ctx, {}, None, gathered.sources,
                [{"text": item["text"]} for item in grounded],
                model=model, usage=usage, scene="dd_review",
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

    # conclusions the review flagged as inconsistent stay out of the summary
    usable = [
        item for item in grounded
        if (item["consistency"] or {}).get("consistent") is not False
    ]
    summary, summary_error = None, None
    if fatal is not None:
        summary_error = fatal
    elif not usable:
        summary = {"text": NO_GROUNDED_SUMMARY, "checks": []}
    else:
        _progress(on_progress, "摘要")
        try:
            summary = _summary(
                ctx, usable, gathered,
                model=model, usage=usage, expected_ws=expected_ws, tally=tally,
            )
        except LlmError as exc:
            summary_error = exc.message
        except _OutputError as exc:
            summary_error = str(exc)

    materials, questions = [], []
    for item in items:
        cp = framework.checkpoint(item["id"])
        if item["status"] == "missing":
            materials.append({
                "checkpoint": item["id"],
                "text": cp.materials,
                "note": item["missing"] or item["reason"],
            })
        for question in item["questions"]:
            questions.append({"checkpoint": item["id"], "text": question})

    return {
        "summary": summary,
        "summary_error": summary_error,
        "parts": parts,
        "checklists": {"materials": materials, "questions": questions},
        "consistency_done": consistency_done,
        "library_error": gathered.library_error,
        "library_refs": dict(gathered.library_refs),
        "verification": tally.summary(),
        "usage": usage.as_dict(),
    }
