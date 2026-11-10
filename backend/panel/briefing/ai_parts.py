"""AI steps shared by the morning, midday and close reports.

Three building blocks: the "值得关注" focus list (direction, affected sectors, a short
analysis per item), a per-angle analysis, and the summary (headline, highlights, watch
items, review of earlier watch items).  Model failures never raise; they land in the
``error`` of the affected block.  :class:`WorkspaceChanged` does propagate.
"""

from dataclasses import asdict

from panel.ai import guard
from panel.ai.guard import Source
from panel.briefing.generate import (
    FATAL_KINDS,
    _OutputError,
    _Usage,
    _ensure_workspace,
    _json_call,
    _messages,
    _verify_cited,
)
from panel.llm.client import LlmError, estimate_messages

FOCUS_MAX = 8
FOCUS_BUDGET = 12000
FOCUS_MAX_TOKENS = 2000
ANGLE_BUDGET = 6000
ANGLE_MAX_TOKENS = 400
SUMMARY_BUDGET = 24000
SUMMARY_MAX_TOKENS = 1500
DIRECTIONS = ("利好", "利空", "中性")
VERDICTS = ("应验", "未应验", "无法判断")
NO_SOURCES = "没有可用于生成要点的资料"
# 行情数字页面上方已单独显示：要点写判断和影响，不罗列数据（用户 2026-11-05）
SUMMARY_STYLE = (
    "要点写判断、原因和对板块或持仓的影响，不要罗列行情数据（行情数字页面上已单独显示）；"
    "每条最多引用 1 到 2 个关键数字，引用时只写〔F编号〕。"
)


class _NothingToSend(Exception):
    pass


def pick_focus(candidates: list[tuple[Source, tuple]], limit: int = FOCUS_MAX) -> list[Source]:
    ordered = sorted(candidates, key=lambda pair: pair[1])
    return [source for source, _ in ordered[:limit]]


def _fit(sources: list[Source], build, budget: int) -> list[Source]:
    """Trim to the scene budget keeping input order as priority (never raises)."""
    order = {source.id: index for index, source in enumerate(sources)}
    reserve = estimate_messages(build([])) + 64
    selected, _ = guard.select_sources(
        sources, max(budget - reserve, 1), lambda source: (order[source.id],)
    )
    selected.sort(key=lambda source: order[source.id])
    for _ in range(len(selected) + 1):
        if not selected or estimate_messages(build(selected)) <= budget:
            break
        selected.pop()
    return selected


def _text(value) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _checked(text: str, by_id: dict) -> dict:
    return {"text": text, "checks": [asdict(c) for c in _verify_cited(text, by_id)]}


# ------------------------------------------------------------------ focus list


def _focus_messages(sources: list[Source], sectors: list[str]) -> list[dict]:
    instruction = (
        "请对以上每条资料判断对市场的影响方向，并写出受影响的行业和简短分析。\n"
        f"行业名单（sectors 只能从中选 1 到 3 个）：{'、'.join(sectors) if sectors else '（无）'}\n"
        "analysis 要求：一到两句话、不超过 60 字、以“分析：”开头，并带来源编号，例如 [3]；"
        "不要写资料里没有的数字。\n"
        "只输出 JSON 数组，不要输出其他文字，格式："
        '[{"source": 资料编号, "direction": "利好" 或 "利空" 或 "中性", '
        '"sectors": ["行业名"], "analysis": "分析：……[n]"}]。'
    )
    return _messages("【资料】\n" + guard.format_sources(sources) + "\n\n" + instruction)


def _focus_parse(data) -> dict[int, dict]:
    if not isinstance(data, list):
        raise ValueError("关注结果不是数组")
    out: dict[int, dict] = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        sid = item.get("source")
        if isinstance(sid, bool) or not isinstance(sid, int):
            continue
        out[sid] = item
    return out


def focus_section(
    ctx,
    sources: list[Source],
    sectors: list[str],
    *,
    model,
    usage: _Usage,
    scene: str = "briefing.focus",
    expected_ws: str | None = None,
) -> dict:
    if not sources:
        return {"items": [], "error": None, "fatal": False}
    selected = _fit(sources, lambda batch: _focus_messages(batch, sectors), FOCUS_BUDGET)
    by_id = {source.id: source for source in sources}
    found: dict[int, dict] = {}
    error = None
    fatal = False
    try:
        if not selected:  # every source trimmed: nothing to ground a model answer
            raise _NothingToSend()
        _ensure_workspace(ctx, expected_ws)
        found = _json_call(
            ctx,
            scene,
            _focus_messages(selected, sectors),
            model=model,
            max_tokens=FOCUS_MAX_TOKENS,
            budget=FOCUS_BUDGET,
            validate=_focus_parse,
            usage=usage,
        )
    except _NothingToSend:
        pass
    except LlmError as exc:
        error = exc.message
        fatal = exc.kind in FATAL_KINDS
    except _OutputError as exc:
        error = str(exc)
    allowed = set(sectors)
    items = []
    for source in sources:
        raw = found.get(source.id) or {}
        direction = raw.get("direction")
        listed = raw.get("sectors") if isinstance(raw.get("sectors"), list) else []
        kept: list[str] = []
        for name in listed:
            if isinstance(name, str) and name in allowed and name not in kept:
                kept.append(name)
        text = _text(raw.get("analysis"))
        items.append(
            {
                "source": source.id,
                "kind": source.kind,
                "title": source.title,
                "time": source.time,
                "url": source.url,
                "direction": direction if direction in DIRECTIONS else None,
                "sectors": kept[:3],
                "analysis": _checked(text, by_id) if text else None,
            }
        )
    return {"items": items, "error": error, "fatal": fatal}


# ---------------------------------------------------------------- angle analysis


def _angle_messages(question: str, sources: list[Source]) -> list[dict]:
    instruction = (
        f"问题：{question}\n"
        "请只根据资料回答，一到两句话、不超过 60 字、以“分析：”开头，并带来源编号，例如 [3]；"
        "不要写资料里没有的数字。\n"
        '只输出 JSON 对象，不要输出其他文字，格式：{"analysis": "分析：……[n]"}。'
    )
    return _messages("【资料】\n" + guard.format_sources(sources) + "\n\n" + instruction)


def _angle_parse(data) -> str:
    text = _text(data.get("analysis")) if isinstance(data, dict) else None
    if text is None:
        raise ValueError("分析结果为空")
    return text


def angle_analysis(
    ctx,
    key: str,
    question: str,
    sources: list[Source],
    *,
    model,
    usage: _Usage,
    expected_ws: str | None = None,
    scene: str | None = None,
) -> dict:
    """Returns ``{"analysis": {"text","checks"} | None, "error": str | None, "fatal": bool}``.

    ``scene`` overrides the default ``briefing.angle.<key>`` scene name."""
    if not sources:
        return {"analysis": None, "error": NO_SOURCES, "fatal": False}
    selected = _fit(sources, lambda batch: _angle_messages(question, batch), ANGLE_BUDGET)
    if not selected:
        return {"analysis": None, "error": NO_SOURCES, "fatal": False}
    by_id = {source.id: source for source in sources}
    try:
        _ensure_workspace(ctx, expected_ws)
        text = _json_call(
            ctx,
            scene or f"briefing.angle.{key}",
            _angle_messages(question, selected),
            model=model,
            max_tokens=ANGLE_MAX_TOKENS,
            budget=ANGLE_BUDGET,
            validate=_angle_parse,
            usage=usage,
        )
    except LlmError as exc:
        return {"analysis": None, "error": exc.message, "fatal": exc.kind in FATAL_KINDS}
    except _OutputError as exc:
        return {"analysis": None, "error": str(exc), "fatal": False}
    return {"analysis": _checked(text, by_id), "error": None, "fatal": False}


# ---------------------------------------------------------------------- summary


def _summary_messages(
    sources: list[Source],
    count: int,
    want_watch: bool,
    review_items: list[str],
    extra_context: list[str],
) -> list[dict]:
    fmt = [
        '"headline": "一句话标题，不超过 40 字，带来源编号"',
        f'"highlights": ["要点，共 {count} 条，每条带来源编号 [n]"]',
    ]
    head = f"请根据资料生成：一句话标题、{count} 条今日要点"
    if want_watch:
        head += "、2 到 3 条后续值得关注的事项"
        fmt.append('"watch": ["待验证事项，带来源编号"]')
    if review_items:
        head += "，并逐条复盘以下此前的待验证事项是否应验"
        fmt.append(
            '"review": [{"index": 序号, "verdict": "应验" 或 "未应验" 或 "无法判断", '
            '"reason": "依据，带来源编号"}]'
        )
    parts = [head + "。", SUMMARY_STYLE]
    if extra_context:
        parts.append("补充背景：\n" + "\n".join(f"- {line}" for line in extra_context))
    if review_items:
        parts.append(
            "此前的待验证事项：\n"
            + "\n".join(f"{i}. {text}" for i, text in enumerate(review_items, start=1))
        )
    parts.append("只输出 JSON 对象，不要输出其他文字，格式：{" + ", ".join(fmt) + "}。")
    return _messages("【资料】\n" + guard.format_sources(sources) + "\n\n" + "\n".join(parts))


def _summary_parse(data) -> dict:
    if isinstance(data, list):  # legacy: bare highlights array
        texts = [
            item["text"].strip()
            for item in data
            if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip()
        ]
        if not texts:
            raise ValueError("要点结果为空")
        return {"headline": None, "highlights": texts, "watch": [], "review": []}
    if not isinstance(data, dict):
        raise ValueError("汇总结果格式不对")

    def strings(value) -> list[str]:
        if not isinstance(value, list):
            return []
        out = []
        for item in value:
            if isinstance(item, dict):
                item = item.get("text")
            text = _text(item)
            if text:
                out.append(text)
        return out

    highlights = strings(data.get("highlights"))
    if not highlights:
        raise ValueError("要点结果为空")
    review = data.get("review")
    return {
        "headline": _text(data.get("headline")),
        "highlights": highlights,
        "watch": strings(data.get("watch")),
        "review": review if isinstance(review, list) else [],
    }


def _fail(result: dict, message: str, want_watch: bool, review_items: list[str]) -> None:
    result["highlights"]["error"] = message
    if want_watch:
        result["watch"]["error"] = message
    if review_items:
        result["review"]["error"] = message


def summary_section(
    ctx,
    sources: list[Source],
    *,
    model,
    usage: _Usage,
    count: int,
    want_watch: bool,
    review_items: list[str],
    extra_context: list[str],
    scene: str,
    expected_ws: str | None = None,
) -> dict:
    result = {
        "headline": None,
        "highlights": {"items": [], "error": None, "consistency_done": False},
        "watch": {"items": [], "error": None},
        "review": {
            "items": [
                {"text": text, "verdict": "无法判断", "reason": None} for text in review_items
            ],
            "error": None,
        },
        "fatal": False,
    }
    if not sources:
        result["highlights"]["error"] = NO_SOURCES
        return result
    selected = _fit(
        sources,
        lambda batch: _summary_messages(batch, count, want_watch, review_items, extra_context),
        SUMMARY_BUDGET,
    )
    if not selected:
        result["highlights"]["error"] = NO_SOURCES
        return result
    by_id = {source.id: source for source in sources}
    try:
        _ensure_workspace(ctx, expected_ws)
        data = _json_call(
            ctx,
            scene,
            _summary_messages(selected, count, want_watch, review_items, extra_context),
            model=model,
            max_tokens=SUMMARY_MAX_TOKENS,
            budget=SUMMARY_BUDGET,
            validate=_summary_parse,
            usage=usage,
        )
    except LlmError as exc:
        _fail(result, exc.message, want_watch, review_items)
        result["fatal"] = exc.kind in FATAL_KINDS
        return result
    except _OutputError as exc:
        _fail(result, str(exc), want_watch, review_items)
        return result

    if data["headline"]:
        result["headline"] = _checked(data["headline"], by_id)
    for text in data["highlights"][:count]:
        result["highlights"]["items"].append(
            {**_checked(text, by_id), "consistent": None, "consistency_reason": None}
        )
    if want_watch:
        result["watch"]["items"] = [_checked(text, by_id) for text in data["watch"]]
    for entry in data["review"]:
        if not isinstance(entry, dict):
            continue
        index = entry.get("index")
        if isinstance(index, bool) or not isinstance(index, int):
            continue
        if not 1 <= index <= len(review_items):
            continue
        verdict = entry.get("verdict")
        if verdict not in VERDICTS:
            continue
        reason = _text(entry.get("reason"))
        item = result["review"]["items"][index - 1]
        item["verdict"] = verdict
        item["reason"] = _checked(reason, by_id) if reason else None
    return result
