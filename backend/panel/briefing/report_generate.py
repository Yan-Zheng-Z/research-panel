"""Content generation for the midday report (午报) and the six-angle close review (复盘).

Data blocks (bubbles, angle lines, "more") are program text built from the numbered
sources and never depend on the model.  AI blocks (headline, highlights, focus, angle
analysis, watch, review) fail independently; with no usable model each one records the
Chinese reason.  :class:`~panel.briefing.generate.WorkspaceChanged` propagates.
"""

from dataclasses import replace

from panel.ai import guard
from panel.ai.guard import Source
from panel.briefing import ai_parts
from panel.briefing import market as market_mod
from panel.briefing.generate import (
    FATAL_KINDS,  # noqa: F401 - re-exported for the report service
    _classify,
    _digest_candidates,
    _ensure_workspace,
    _focus_candidates,
    _holdings_content,
    _section_items,
    _summary_context,
    _unavailable,
    _Usage,
    _verify_cited,
    strip_foreign_markers,
)

ANGLES = {
    "index": ("指数与量能", "放量还是缩量，涨跌是否有量配合"),
    "sentiment": ("情绪与赚钱效应", "赚钱效应强弱，追高风险"),
    "sectors": ("板块与题材", "主线是什么，是新题材还是延续"),
    "funds": ("资金", "资金往哪去，杠杆资金态度"),
    "style": ("风格", "今天是大盘还是小盘、成长还是价值占优"),
    "news": ("消息面", "哪些消息被市场反映了，哪些没有"),
}
MIDDAY_TITLE = "上午板块"
DEFAULT_COUNT = 3


def section_sources(kind: str, collected, market: market_mod.MarketData) -> list[Source]:
    """Collected sources first, then the market sources renumbered to continue after them.

    Mutates the market ``Source`` ids (idempotent: numbering always restarts after the
    last collected id), so every later check uses the same combined list.
    """
    last = max((s.id for s in collected.sources), default=0)
    for offset, source in enumerate(market.sources, start=1):
        source.id = last + offset
    return list(collected.sources) + list(market.sources)


# ------------------------------------------------------------------ program text


def _f(source: Source | None, key: str) -> str | None:
    if source is None:
        return None
    value = (source.fields or {}).get(key)
    return None if value is None else str(value)


def _ranked(source: Source | None, prefix: str, limit: int = 3) -> str:
    items = [_f(source, f"{prefix}{i}") for i in range(1, limit + 1)]
    return "、".join(item for item in items if item)


def _index_line(m: market_mod.MarketData) -> str:
    turnover = m.by_key.get("turnover")
    amount = _f(turnover, "成交额(亿元)")
    if amount is None:
        return ""
    line = f"两市 {amount} 亿元"
    change = _f(turnover, "比上一交易日同时段")
    return line + (f"，比上一交易日同时段 {change}" if change else "")


def _sentiment_line(m: market_mod.MarketData) -> str:
    breadth = m.by_key.get("breadth")
    up, down = _f(breadth, "上涨家数"), _f(breadth, "下跌家数")
    if up is None or down is None:
        return ""
    line = f"上涨 {up} 家，下跌 {down} 家"
    zt, dt = _f(breadth, "涨停"), _f(breadth, "跌停")
    if zt is not None and dt is not None:
        line += f"，涨停 {zt} / 跌停 {dt}"
    highest = _f(m.by_key.get("limit_up"), "最高连板")
    if highest is not None:
        line += f"，最高连板 {highest}"
    activity = _f(breadth, "活跃度")
    if activity is not None:
        line += f"，活跃度 {activity}"
    return line


def _sectors_line(m: market_mod.MarketData, with_flow: bool = False) -> str:
    top = _ranked(m.by_key.get("industry_top"), "领涨")
    if not top:
        return ""
    line = f"行业领涨：{top}"
    flow = m.by_key.get("flow_top") if with_flow else None
    inflow = _ranked(flow, "净流入")
    if inflow:
        line += f"；净流入：{inflow}"
        outflow = _ranked(flow, "净流出", 1)
        if outflow:
            line += f"；净流出：{outflow}"
    concept = _f(m.by_key.get("concept_top"), "领涨1")
    if concept:
        line += f"；概念领涨：{concept}"
    return line


def _funds_line(m: market_mod.MarketData) -> str:
    flow = m.by_key.get("flow_top")
    inflow = _ranked(flow, "净流入")
    if not inflow:
        return ""
    line = f"净流入：{inflow}"
    outflow = _ranked(flow, "净流出", 1)
    if outflow:
        line += f"；净流出：{outflow}"
    balance = _f(m.by_key.get("margin"), "融资余额(亿元)")
    if balance is not None:
        line += f"；融资余额 {balance} 亿元"
    return line


def _style_line(m: market_mod.MarketData) -> str:
    style = m.by_key.get("style")
    if style is None:
        return ""
    return "；".join(f"{key} {value}" for key, value in (style.fields or {}).items())


# angle key -> (line builder, market error keys to report when the line is empty)
_LINES = {
    "index": (_index_line, ("turnover", "indices")),
    "sentiment": (_sentiment_line, ("breadth",)),
    "sectors": (_sectors_line, ("industry_top",)),
    "funds": (_funds_line, ("flow_top",)),
    "style": (_style_line, ("style",)),
}


def _angle_sources(key: str, m: market_mod.MarketData, midday: bool = False) -> list[Source]:
    indices = [s for name, s in m.by_key.items() if name.startswith("index:")]
    names = {
        "index": None,
        "sentiment": ("breadth", "limit_up"),
        "sectors": ("industry_top", "flow_top") if midday else ("industry_top", "concept_top", "streaks"),
        "funds": ("flow_top", "margin"),
        "style": ("style",),
    }[key]
    if key == "index":
        return indices + ([m.by_key["turnover"]] if "turnover" in m.by_key else [])
    found = [m.by_key[name] for name in names if name in m.by_key]
    return (found + indices) if key == "style" else found


def _bubbles(m: market_mod.MarketData) -> list[dict]:
    sources = [s for name, s in m.by_key.items() if name.startswith("index:")]
    if "turnover" in m.by_key:
        sources.append(m.by_key["turnover"])
    return [{"source": s.id, "title": s.title, "fields": s.fields} for s in sources]


# --------------------------------------------------------------------- main


def _titles(record) -> set[str]:
    out = set()
    for source in (record or {}).get("sources") or []:
        title = source.get("title") if isinstance(source, dict) else None
        if isinstance(title, str):
            out.add(title)
    return out


def _watch_texts(record) -> list[str]:
    watch = ((record or {}).get("content") or {}).get("watch") or {}
    texts = []
    for item in watch.get("items") or []:
        text = item.get("text") if isinstance(item, dict) else None
        cleaned = strip_foreign_markers(text) if isinstance(text, str) else ""
        if cleaned:
            texts.append(cleaned)
    return texts


def run(
    ctx,
    kind: str,
    collected,
    market: market_mod.MarketData,
    template: dict,
    settings: dict,
    api_key: str | None,
    *,
    earlier: dict,
    expected_ws: str | None = None,
) -> dict:
    """Generate the content dict for a midday (``kind="midday"``) or close report."""
    close = kind == "close"
    params = dict(template.get("params") or {})
    model = params.get("model") or None
    usage = _Usage()
    omitted = {"classify": 0, "highlights": 0, "review": 0}
    summaries: dict[int, dict] = {}
    _ensure_workspace(ctx, expected_ws)

    all_sources = section_sources(kind, collected, market)
    by_id = {source.id: source for source in all_sources}

    # review items: earlier watch texts. Midday reviews the previous close's 明日关注 and the
    # morning's 盘中待验证 (Q57); close reviews morning and midday.
    review_items: list[str] = []
    review_from: list[str] = []
    origins = (("morning", "morning"), ("midday", "midday")) if close else (
        ("previous_close", "close"), ("morning", "morning"))
    for origin, label in origins:
        for text in _watch_texts((earlier or {}).get(origin)):
            review_items.append(text)
            review_from.append(label)

    angle_keys = list(ANGLES) if close else ["sectors"]
    headline = None
    highlights = {"items": [], "error": None, "consistency_done": False}
    focus = {"items": [], "error": None}
    watch = {"items": [], "error": None}
    review = {"items": [], "error": None}

    # data blocks first: they never depend on the model
    angles: list[dict] = []
    for key in angle_keys:
        title = ANGLES[key][0] if close or key != "sectors" else MIDDAY_TITLE
        if key == "news":
            angles.append(
                {"key": key, "title": title, "line": "", "sources": [], "analysis": None, "error": None}
            )
            continue
        build, error_keys = _LINES[key]
        line = _sectors_line(market, with_flow=True) if not close and key == "sectors" else build(market)
        error = None
        if not line:
            error = next(
                (market.errors[k] for k in error_keys if k in market.errors), "数据暂缺"
            )
        angles.append(
            {
                "key": key,
                "title": title,
                "line": line,
                "sources": [s.id for s in _angle_sources(key, market, not close)] if line else [],
                "analysis": None,
                "error": error,
            }
        )

    def fail_ai(message: str) -> None:
        """Give every AI block that has no content yet the reason (no model calls follow)."""
        if highlights["error"] is None and not highlights["items"]:
            highlights["error"] = message
        if focus["error"] is None:
            focus["error"] = message
        if watch["error"] is None and not watch["items"]:
            watch["error"] = message
        if review_items and review["error"] is None:
            review["error"] = message
        for angle in angles:
            if angle["error"] is None and angle["analysis"] is None:
                angle["error"] = message

    # the focus / digest views never include macro in the close (that is tomorrow's calendar)
    view = replace(collected, macro=[]) if close else collected
    classified: dict = {}
    picked: list[Source] = []
    stop = False
    reason = _unavailable(settings, api_key)
    if reason is not None:
        for block in collected.holdings:
            if block.news and block.error is None:
                block.error = reason
        fail_ai(reason)
    else:
        classified, fatal = _classify(
            ctx, collected, model, usage, omitted, expected_ws=expected_ws, summaries=summaries
        )
        if fatal is not None:
            for block in collected.holdings:
                if block.news and block.error is None:
                    block.error = fatal
            fail_ai(fatal)
        else:
            # focus list
            skip = _titles((earlier or {}).get("morning")) if not close else set()
            candidates = [
                pair for pair in _focus_candidates(view, classified) if pair[0].title not in skip
            ]
            picked = ai_parts.pick_focus(candidates)
            if picked:
                sectors = list(market.sector_names)
                sector_error = None
                if not sectors:
                    sectors, sector_error = market_mod.sector_whitelist(settings)  # network: no lock
                focus = ai_parts.focus_section(
                    ctx, picked, sectors, model=model, usage=usage,
                    scene=f"briefing.{kind}.focus", expected_ws=expected_ws,
                )
                if sector_error and focus["error"] is None:
                    focus["error"] = sector_error
                if focus.get("fatal"):
                    fail_ai(focus["error"])
                    stop = True

            # summary: market numbers first, then the news digest by priority
            if not stop:
                digest, priority = _digest_candidates(view, classified)
                digest.sort(key=lambda s: priority.get(s.id, (9, 0.0)))
                selected = list(market.sources) + digest
                result = ai_parts.summary_section(
                    ctx,
                    selected,
                    model=model,
                    usage=usage,
                    count=params.get("highlight_count") or DEFAULT_COUNT,
                    want_watch=True,
                    review_items=review_items,
                    extra_context=_summary_context(params, digest, classified),
                    scene=f"briefing.{kind}.summary",
                    expected_ws=expected_ws,
                )
                headline = result["headline"]
                highlights = result["highlights"]
                watch = result["watch"]
                review = {
                    "items": [
                        {**item, "from": origin}
                        for item, origin in zip(result["review"]["items"], review_from)
                    ],
                    "error": result["review"]["error"],
                }
                if result.get("fatal"):
                    fail_ai(highlights["error"])
                    stop = True

            # per-angle analysis (the news angle gets its line only once a selection exists)
            for angle in angles if not stop else []:
                key = angle["key"]
                if key == "news":
                    sources = picked
                    angle["sources"] = [s.id for s in sources]
                    angle["line"] = f"值得关注消息 {len(sources)} 条"
                elif angle["error"] is not None:
                    continue  # no line: nothing to ground a question on
                else:
                    sources = _angle_sources(key, market, not close)
                out = ai_parts.angle_analysis(
                    ctx, key, ANGLES[key][1], sources,
                    model=model, usage=usage, expected_ws=expected_ws,
                )
                angle["analysis"] = out["analysis"]
                angle["error"] = out["error"]
                if out.get("fatal"):
                    fail_ai(out["error"])
                    break

    holdings, impact_checks = _holdings_content(collected, classified, by_id, summaries)
    all_checks = list(impact_checks)
    texts = [item["text"] for item in highlights["items"]]
    texts += [item["text"] for item in watch["items"]]
    if headline:
        texts.append(headline["text"])
    for item in focus["items"]:
        if item.get("analysis"):
            texts.append(item["analysis"]["text"])
    for item in review["items"]:
        if item.get("reason"):
            texts.append(item["reason"]["text"])
    for angle in angles:
        if angle.get("analysis"):
            texts.append(angle["analysis"]["text"])
    for text in texts:
        all_checks.extend(_verify_cited(text, by_id))

    content = {
        "signal": market.signal,
        "headline": headline,
        "bubbles": _bubbles(market),
        "highlights": highlights,
        "angles": angles,
        "focus": focus,
        "holdings": holdings,
        "review": review,
        "watch": watch,
        "more": {
            "industries": market.industries,
            "concepts": market.concepts,
            "flows": market.flows,
        },
        "verification": guard.summary(all_checks),
        "omitted": omitted,
        "usage": usage.as_dict(),
    }
    if close:
        important = []
        for source in collected.macro:
            try:
                if int((source.fields or {}).get("重要性")) >= 2:
                    important.append(source)
            except (TypeError, ValueError):
                continue
        content["tomorrow"] = {
            "macro": _section_items(important),
            "error": collected.errors.get("macro"),
        }
        content["nav_updated"] = False
    return content
