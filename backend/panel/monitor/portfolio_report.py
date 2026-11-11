"""组合周报 / 月报：本期组合收益对沪深 300、最大回撤、期末市值（程序算），涨跌前后各三的持仓
和异常波动原因（AI，只用该标的本期新闻 / 公告），本期要点与下期关注（AI）。

复用午报 / 复盘的报告表和后台生成流程（kind = weekly / monthly，Q67）。数字全部来自本地缓存的
价格历史和流水，不联网；只有持仓新闻 / 公告取数会联网（经 ``collect.gather``，不在锁内）。
"""

import calendar as _cal
from datetime import date, datetime, time, timedelta

from panel.ai import guard
from panel.ai.guard import Source
from panel.archive import metrics
from panel.briefing import ai_parts, collect
from panel.briefing.generate import (
    WorkspaceChanged,
    _summary_context,
    _unavailable,
    _Usage,
    _verify_cited,
)
from panel.ledger import repo as ledger_repo
from panel.monitor import portfolio

KINDS = ("weekly", "monthly")
FLAT_PP = 0.5  # 与沪深 300 相差不超过 0.5 个百分点算持平
MOVERS_EACH = 3
NO_MENTION = "资料中未提及"
NO_HOLDINGS = "本期无持仓"
DEFAULT_COUNT = 3
DIGEST_LIMIT = 40
MOVER_NEWS_LIMIT = 8
SUMMARY_SCENE = "briefing.portfolio.summary"
MOVER_SCENE = "briefing.portfolio.mover"
BENCHMARK_NAME = "沪深300"


# ------------------------------------------------------------------ period


def _bounds(kind: str, day: date) -> tuple[date, date]:
    """Calendar bounds (first, last day) of the week (Mon..Fri) / month containing ``day``."""
    if kind == "weekly":
        monday = day - timedelta(days=day.weekday())
        return monday, monday + timedelta(days=4)
    last = _cal.monthrange(day.year, day.month)[1]
    return day.replace(day=1), day.replace(day=last)


def period(calendar, kind: str, day: date) -> tuple[date, date]:
    """``(period_start, period_end)``: first and last trading day of the period up to ``day``."""
    first, last = _bounds(kind, day)
    end = calendar.last_trading_day(min(day, last))
    start = first
    while start < end and not calendar.is_trading_day(start):
        start += timedelta(days=1)
    return min(start, end), end


def is_period_end(calendar, kind: str, day: date) -> bool:
    """Whether ``day`` is the last trading day of its week / month."""
    if not calendar.is_trading_day(day):
        return False
    _, last = _bounds(kind, day)
    cursor = day + timedelta(days=1)
    while cursor <= last:
        if calendar.is_trading_day(cursor):
            return False
        cursor += timedelta(days=1)
    return True


# ------------------------------------------------------------------ program numbers


def _span(pairs: list[tuple[str, float]], start: date, end: date) -> list[tuple[str, float]]:
    """Points from the one just before ``start`` (the base) through ``end``; [] when none inside."""
    s, e = start.isoformat(), end.isoformat()
    inside = [p for p in pairs if s <= p[0] <= e]
    if not inside:
        return []
    before = [p for p in pairs if p[0] < s]
    return ([before[-1]] if before else []) + inside


def _change(points: list[tuple[str, float]]) -> float | None:
    if len(points) < 2 or not points[0][1]:
        return None
    return points[-1][1] / points[0][1] - 1


def _pct(value: float | None) -> str:
    return "暂无数据" if value is None else f"{value * 100:+.2f}%"


def signal(portfolio_pct: float | None, benchmark_pct: float | None) -> dict:
    """跑赢 / 跑输 / 持平（相差 0.5 个百分点以内）。缺任一数据时只给依据、不下结论。"""
    basis = f"组合 {_pct(portfolio_pct)} · {BENCHMARK_NAME} {_pct(benchmark_pct)}"
    if portfolio_pct is None or benchmark_pct is None:
        return {"label": None, "basis": basis}
    diff = round((portfolio_pct - benchmark_pct) * 100, 6)
    if abs(diff) <= FLAT_PP + 1e-9:
        label = "持平"
    else:
        label = "跑赢" if diff > 0 else "跑输"
    return {"label": label, "basis": basis}


def _series_numbers(conn, start: date, end: date) -> dict:
    series = portfolio.daily_series(conn, end)
    index = _span([(p["date"], p["index"]) for p in series["points"]], start, end)
    bench = _span([(b["date"], b["value"]) for b in series["benchmark"]], start, end)
    values = [p for p in series["points"] if start.isoformat() <= p["date"] <= end.isoformat()]
    return {
        "portfolio": _change(index),
        "benchmark": _change(bench),
        "drawdown": metrics.max_drawdown([v for _, v in index]),
        "end_value": values[-1]["value"] if values else None,
    }


def _movers(conn, start: date, end: date) -> list[dict]:
    """Period price change of every held instrument (cached kline / nav), best first."""
    out, seen = [], set()
    for row in ledger_repo.positions(conn):
        inst = row.instrument
        if row.position.quantity <= 0 or inst["id"] in seen:
            continue
        seen.add(inst["id"])
        pct = _change(_span(portfolio._history(conn, inst), start, end))
        if pct is None:
            continue
        out.append({"instrument": {"kind": inst["kind"], "code": inst["code"], "name": inst["name"]}, "pct": pct})
    out.sort(key=lambda m: -m["pct"])
    return out


def _pick_movers(ranked: list[dict]) -> list[dict]:
    top = ranked[:MOVERS_EACH]
    bottom = [m for m in reversed(ranked[MOVERS_EACH:])][:MOVERS_EACH]
    return [{**m, "side": "top"} for m in top] + [{**m, "side": "bottom"} for m in bottom]


# ------------------------------------------------------------------ sources


def _field_source(title: str, fields: dict) -> Source:
    return Source(
        id=0, kind="portfolio", title=title, time=None,
        text="\n".join(f"{k}: {v}" for k, v in fields.items()), fields=fields,
    )


def _name(kind: str) -> str:
    return "周" if kind == "weekly" else "月"


def _bubble_sources(kind: str, numbers: dict) -> list[Source]:
    name = _name(kind)
    out = []
    if numbers["portfolio"] is not None:
        out.append(_field_source(f"本{name}组合收益", {"收益": _pct(numbers["portfolio"])}))
    if numbers["benchmark"] is not None:
        out.append(_field_source(f"本{name}{BENCHMARK_NAME}涨跌", {"涨跌幅": _pct(numbers["benchmark"])}))
    if numbers["drawdown"] is not None:
        out.append(_field_source(f"本{name}最大回撤", {"最大回撤": _pct(numbers["drawdown"])}))
    if numbers["end_value"] is not None:
        out.append(_field_source(f"本{name}期末组合市值", {"市值": f"{numbers['end_value']:,.2f} 元"}))
    return out


def _newest(sources: list[Source]) -> list[Source]:
    return sorted(sources, key=lambda s: str(s.time or ""), reverse=True)


# ------------------------------------------------------------------ content


def empty_content(kind: str, message: str) -> dict:
    return {
        "signal": {"label": None, "basis": None},
        "headline": None,
        "bubbles": [],
        "movers": [],
        "highlights": {"items": [], "error": message, "consistency_done": False},
        "watch": {"items": [], "error": message},
        "period": {"start": None, "end": None},
        "verification": {"total": 0, "verified": 0, "unverified": 0},
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0, "cached_calls": 0},
        "sources": [],
    }


def run(
    ctx,
    kind: str,
    period_start: date,
    period_end: date,
    *,
    template: dict,
    settings: dict,
    api_key: str | None,
    now: datetime,
    expected_ws: str | None = None,
) -> dict:
    """Generate the content dict of a weekly / monthly portfolio report.

    The numbered source list (program numbers first, then the holdings' news) is returned
    under ``content["sources"]``; the caller stores it as the record's ``sources``.
    """
    params = dict(template.get("params") or {})
    model = params.get("model") or None
    usage = _Usage()
    with ctx.lock:
        if expected_ws is not None and (ctx.workspace_id != expected_ws or ctx.conn is None):
            raise WorkspaceChanged()
        numbers = _series_numbers(ctx.conn, period_start, period_end)
        ranked = _movers(ctx.conn, period_start, period_end)
        held = any(r.position.quantity > 0 for r in ledger_repo.positions(ctx.conn))
    if not held and numbers["end_value"] is None:
        # 本期从头到尾都没有持仓：不取新闻、不调用模型
        content = empty_content(kind, NO_HOLDINGS)
        content["period"] = {"start": period_start.isoformat(), "end": period_end.isoformat()}
        return content

    # holdings' news / announcements inside the period (network; never under the lock)
    window = (datetime.combine(period_start, time.min), datetime.combine(period_end, time(23, 59, 59)))
    collected = collect.gather(ctx, now, window=window, include=frozenset())
    blocks = {
        (b.instrument["kind"], b.instrument["code"]): b
        for b in collected.holdings
        if b.group == collect.GROUP_HOLDING
    }

    # numbering: program numbers, then each shown mover's own number, then the news
    bubble_sources = _bubble_sources(kind, numbers)
    picked = _pick_movers(ranked)
    mover_sources = [
        _field_source(f"{m['instrument']['name']}本期涨跌", {"区间涨跌幅": _pct(m["pct"])}) for m in picked
    ]
    sources: list[Source] = bubble_sources + mover_sources
    news_of: dict[tuple, list[Source]] = {}
    for m in picked:
        key = (m["instrument"]["kind"], m["instrument"]["code"])
        news_of[key] = list(blocks[key].news) if key in blocks else []
    all_news = [s for b in blocks.values() for s in b.news]
    sources += all_news
    for number, source in enumerate(sources, start=1):
        source.id = number
    by_id = {s.id: s for s in sources}

    bubbles = [{"source": s.id, "title": s.title, "fields": s.fields} for s in bubble_sources]
    highlights = {"items": [], "error": None, "consistency_done": False}
    watch = {"items": [], "error": None}
    headline = None
    texts: list[str] = []
    movers: list[dict] = []
    for m, source in zip(picked, mover_sources):
        key = (m["instrument"]["kind"], m["instrument"]["code"])
        movers.append(
            {
                **m,
                "pct_text": _pct(m["pct"]),
                "source": source.id,
                "sources": [s.id for s in news_of[key]],
                "reason": None,
                "reason_error": None,
            }
        )

    reason_failure = _unavailable(settings, api_key)
    if reason_failure is None:
        digest = _newest(all_news)[:DIGEST_LIMIT]
        context = [
            f"这是组合{_name(kind)}报，统计期 {period_start.isoformat()} 至 {period_end.isoformat()}。"
            "要点写本期组合相对沪深300的表现、主要拉升和拖累组合的持仓；下期关注写后续值得跟踪的事项。"
        ] + _summary_context(params, [], {})
        result = ai_parts.summary_section(
            ctx,
            bubble_sources + mover_sources + digest,
            model=model,
            usage=usage,
            count=params.get("highlight_count") or DEFAULT_COUNT,
            want_watch=True,
            review_items=[],
            extra_context=context,
            scene=SUMMARY_SCENE,
            expected_ws=expected_ws,
        )
        headline, highlights, watch = result["headline"], result["highlights"], result["watch"]
        if result.get("fatal"):
            reason_failure = highlights["error"]
    else:
        highlights["error"] = reason_failure
        watch["error"] = reason_failure

    # per-mover reason: only that instrument's own news; none -> "资料中未提及" (no model call)
    for entry, source in zip(movers, mover_sources):
        key = (entry["instrument"]["kind"], entry["instrument"]["code"])
        news = _newest(news_of[key])[:MOVER_NEWS_LIMIT]
        block = blocks.get(key)
        if not news:
            if block is not None and block.error:
                entry["reason_error"] = block.error
            else:
                entry["reason"] = {"text": NO_MENTION, "checks": []}
            continue
        if reason_failure is not None:
            entry["reason_error"] = reason_failure
            continue
        out = ai_parts.angle_analysis(
            ctx,
            "mover",
            f"{entry['instrument']['name']}本期{'上涨' if entry['pct'] >= 0 else '下跌'}"
            "（涨跌幅见资料里的区间涨跌幅），资料中提到了哪些可能的原因？没有相关内容就写“资料中未提及”。",
            [source] + news,
            model=model,
            usage=usage,
            scene=MOVER_SCENE,
            expected_ws=expected_ws,
        )
        entry["reason"] = out["analysis"]
        entry["reason_error"] = out["error"]
        if out.get("fatal"):
            reason_failure = out["error"]

    texts += [item["text"] for item in highlights["items"]]
    texts += [item["text"] for item in watch["items"]]
    if headline:
        texts.append(headline["text"])
    texts += [m["reason"]["text"] for m in movers if m["reason"]]
    checks = []
    for text in texts:
        checks.extend(_verify_cited(text, by_id))

    return {
        "signal": signal(numbers["portfolio"], numbers["benchmark"]),
        "headline": headline,
        "bubbles": bubbles,
        "movers": movers,
        "highlights": highlights,
        "watch": watch,
        "period": {"start": period_start.isoformat(), "end": period_end.isoformat()},
        "verification": guard.summary(checks),
        "usage": usage.as_dict(),
        "sources": sources,
    }
