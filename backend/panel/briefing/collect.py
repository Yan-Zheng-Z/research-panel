"""Collect every briefing input into one numbered source table.

The snapshot of holdings, watchlist, settings and cached industry information is taken
under ``ctx.lock`` (no network). Every external call then runs outside the lock through
``fetch_frame``; a failing source only records a Chinese reason and never stops the rest
of the collection.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime

import pandas as pd

from panel import net
from panel.ai.guard import Source
from panel.briefing import rank
from panel.briefing import window as _window_mod
from panel.data import akshare_fund, akshare_stock, briefing_sources, store
from panel.data.source import DataUnavailable, fetch_frame
from panel.instruments.repo import list_watch
from panel.instruments.settle import settle_for
from panel.ledger.repo import positions
from panel.clock import today_cn
from panel.market.calendar import load_calendar
from panel.settings_store import get_all

GROUP_HOLDING = "持仓"
GROUP_WATCH = "关注"


@dataclass
class HoldingBlock:
    instrument: dict
    group: str
    news: list[Source] = field(default_factory=list)
    error: str | None = None
    # 改版：卡片标题上的涨跌（R5）与交易规则标签；取不到为 None
    quote: dict | None = None
    settle: dict | None = None


FRESH_HOURS = 3  # 要闻“新”：生成前 3 小时内（R4）


@dataclass
class Collected:
    window_start: datetime
    window_end: datetime
    sources: list[Source] = field(default_factory=list)
    holdings: list[HoldingBlock] = field(default_factory=list)
    macro: list[Source] = field(default_factory=list)
    overnight: list[Source] = field(default_factory=list)
    market_news: list[Source] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    # 与 market_news 一一对应：{"group", "outlets", "fresh"}
    market_meta: list[dict] = field(default_factory=list)


_DT_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d")
_TERM_SPLIT = re.compile(r"[、,，/;；\s]+")


def _parse_dt(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _plain(value):
    """DataFrame/NumPy scalar -> JSON-friendly Python value."""
    if value is None:
        return None
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            value = value.item()
        except (ValueError, TypeError):
            pass
    if isinstance(value, float) and pd.isna(value):
        return None
    if value is pd.NaT:
        return None
    return value


def _records(df: pd.DataFrame) -> list[dict]:
    if df is None:
        return []
    return [
        {key: _plain(value) for key, value in row.items()}
        for row in df.astype(object).where(pd.notna(df), None).to_dict("records")
    ]


def _fields_text(fields: dict) -> str:
    return "\n".join(f"{key}: {value}" for key, value in fields.items())


def _terms(inst: dict, conn) -> list[str]:
    """Instrument name, code and cached industry words (never triggers network)."""
    values = [inst.get("name") or "", inst.get("code") or ""]
    kind, code = inst.get("kind"), inst.get("code")
    if kind == "stock":
        block = store.get_block(conn, kind, code, "profile")
        rows = block.data if block and isinstance(block.data, list) else []
        if rows:
            values.append(rows[0].get("industry") or "")
    else:
        overview = store.get_block(conn, kind, code, "overview")
        rows = overview.data if overview and isinstance(overview.data, list) else []
        if rows:
            values.append(rows[0].get("fund_type") or "")
        industry = store.get_block(conn, kind, code, "industry")
        rows = industry.data if industry and isinstance(industry.data, list) else []
        values.extend(row.get("industry") or "" for row in rows)
    terms: list[str] = []
    for value in values:
        for part in _TERM_SPLIT.split(str(value)):
            part = part.strip()
            if part and part not in terms:
                terms.append(part)
    return terms


def _in_window(moment: datetime | None, start: datetime, end: datetime) -> bool:
    return moment is not None and start <= moment <= end


def _snapshot(ctx):
    ctx.ensure_connection()
    with ctx.lock:
        conn = ctx.conn
        rows = [row for row in positions(conn) if row.position.quantity > 0]
        watch = list_watch(conn)
        settings = get_all(conn)
        calendar = load_calendar(conn)
        seen: set[int] = set()
        candidates: list[tuple[dict, str]] = []
        for row in rows:
            inst = dict(row.instrument)
            if inst["id"] in seen:
                continue
            seen.add(inst["id"])
            candidates.append((inst, GROUP_HOLDING))
        for inst in watch:
            if inst["id"] in seen:
                continue
            seen.add(inst["id"])
            candidates.append((dict(inst), GROUP_WATCH))
        keywords = {f"{inst['kind']}:{inst['code']}": _terms(inst, conn) for inst, _ in candidates}
        extras = {inst["id"]: (_quote_of(conn, inst), settle_for(conn, inst)) for inst, _ in candidates}
    return candidates, keywords, settings, calendar, extras


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # NaN → None


def _fund_quote(estimate: dict | None, nav: list | None, today: str) -> dict | None:
    """场外基金：当天的估值优先，否则最近一期净值的日涨跌（R5）。"""
    if isinstance(estimate, dict):
        pct = _num(estimate.get("estimate_pct"))
        as_of = str(estimate.get("as_of") or "")
        if pct is not None and as_of[:10] == today:
            return {"pct": pct, "kind": "estimate", "as_of": as_of}
    rows = [r for r in (nav or []) if isinstance(r, dict) and r.get("date")]
    if rows:
        last = max(rows, key=lambda r: str(r["date"]))
        pct = _num(last.get("daily_pct"))
        if pct is not None:
            return {"pct": pct, "kind": "nav", "as_of": str(last["date"])[:10]}
    return None


def _quote_of(conn, inst: dict) -> dict | None:
    """卡片标题上的涨跌，只读本地缓存（锁内调用，不联网）。"""
    kind, code = inst["kind"], inst["code"]
    if kind == "fund":
        est = store.get_block(conn, kind, code, "estimate")
        nav = store.get_block(conn, kind, code, "nav")
        return _fund_quote(
            est.data if est else None, nav.data if nav else None, today_cn().isoformat()
        )
    block = store.get_block(conn, kind, code, "quote")
    data = block.data if block else None
    if isinstance(data, dict) and _num(data.get("pct")) is not None:
        return {"pct": _num(data.get("pct")), "kind": "quote", "as_of": data.get("time")}
    return None


def _news_for(inst: dict, terms: list[str], settings: dict, start, end) -> list[Source]:
    out: list[Source] = []
    if inst["kind"] == "stock":
        df = fetch_frame(
            f"briefing.news:{inst['code']}",
            lambda: akshare_stock.fetch_news(inst["code"]),
            settings=settings,
        )
        for row in _records(df):
            moment = _parse_dt(row.get("published_at"))
            if not _in_window(moment, start, end):
                continue
            title = str(row.get("title") or "").strip()
            if not title:
                continue
            out.append(
                Source(
                    id=0,
                    kind="news",
                    title=f"【{inst['name']}】{title}",
                    time=row.get("published_at"),
                    text=str(row.get("content") or title),
                    url=row.get("url"),
                    keywords=list(terms),
                )
            )
        return out

    df = fetch_frame(
        f"briefing.announcements:{inst['code']}",
        lambda: akshare_fund.fetch_announcements(inst["code"]),
        settings=settings,
    )
    for row in _records(df):
        moment = _parse_dt(row.get("date"))
        if moment is None or not (start.date() <= moment.date() <= end.date()):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        category = str(row.get("category") or "").strip()
        text = f"{title}（{category}）" if category else title
        out.append(
            Source(
                id=0,
                kind="announcement",
                title=f"【{inst['name']}】{title}",
                time=row.get("date"),
                text=text,
                url=None,
                keywords=list(terms),
            )
        )
    return out


def _macro_sources(settings: dict, today: date) -> tuple[list[Source], str | None]:
    try:
        df = fetch_frame(
            "briefing.macro",
            lambda: briefing_sources.fetch_macro_calendar(today),
            settings=settings,
            allow_empty=True,
        )
    except DataUnavailable as exc:
        return [], f"宏观日历取数失败：{exc.reason}"
    out = []
    for row in _records(df):
        fields = {
            "时间": row.get("time"),
            "地区": row.get("region"),
            "事件": row.get("event"),
            "公布": row.get("actual"),
            "预期": row.get("forecast"),
            "前值": row.get("previous"),
            "重要性": row.get("importance"),
        }
        out.append(
            Source(
                id=0,
                kind="macro",
                title=str(row.get("event") or "宏观事件"),
                time=row.get("time"),
                text=_fields_text(fields),
                fields=fields,
            )
        )
    return out, None


def _overnight_sources(settings: dict) -> tuple[list[Source], str | None]:
    out: list[Source] = []
    errors: list[str] = []

    def add(label: str, fn, formatter) -> None:
        try:
            df = fetch_frame(f"briefing.overnight:{label}", fn, settings=settings)
        except DataUnavailable as exc:
            errors.append(f"{label}取数失败：{exc.reason}")
            return
        for row in _records(df):
            source = formatter(row)
            if source is not None:
                out.append(source)

    def index_row(row: dict) -> Source | None:
        name = row.get("name")
        if not name:
            return None
        fields = {
            "日期": row.get("date"),
            "收盘": row.get("close"),
            "涨跌": row.get("change"),
            "涨跌幅": f"{row.get('pct')}%" if row.get("pct") is not None else None,
        }
        return Source(
            id=0,
            kind="market",
            title=str(name),
            time=row.get("date"),
            text=_fields_text(fields),
            fields=fields,
        )

    def commodity_row(row: dict) -> Source | None:
        name = row.get("name")
        if not name:
            return None
        fields = {
            "时间": row.get("time"),
            "最新价": row.get("price"),
            "涨跌": row.get("change"),
            "涨跌幅": f"{row.get('pct')}%" if row.get("pct") is not None else None,
        }
        return Source(
            id=0,
            kind="market",
            title=str(name),
            time=row.get("time"),
            text=_fields_text(fields),
            fields=fields,
        )

    def us10y_row(row: dict) -> Source | None:
        fields = {
            "日期": row.get("date"),
            "收益率": f"{row.get('value')}%" if row.get("value") is not None else None,
            "变化": f"{row.get('change_bp')}bp" if row.get("change_bp") is not None else None,
        }
        return Source(
            id=0,
            kind="market",
            title=str(row.get("name") or "10年期美债收益率"),
            time=row.get("date"),
            text=_fields_text(fields),
            fields=fields,
        )

    def fx_row(row: dict) -> Source | None:
        fields = {
            "时间": row.get("time"),
            "现价": row.get("price"),
            "涨跌": row.get("change"),
            "涨跌幅": f"{row.get('pct')}%" if row.get("pct") is not None else None,
        }
        return Source(
            id=0,
            kind="market",
            title=str(row.get("name") or "美元兑人民币"),
            time=row.get("time"),
            text=_fields_text(fields),
            fields=fields,
        )

    add("美股", briefing_sources.fetch_us_indices, index_row)
    add("富时A50", briefing_sources.fetch_a50, index_row)
    add("黄金原油", briefing_sources.fetch_commodities, commodity_row)
    add("美债", briefing_sources.fetch_us10y, us10y_row)

    client = net.httpx_client(settings)
    try:
        add(
            "美元兑人民币",
            lambda: briefing_sources.fetch_usdcny(client),
            fx_row,
        )
    finally:
        close = getattr(client, "close", None)
        if close is not None:
            close()

    return out, ("；".join(errors) if errors else None)


def _flash_sources(
    settings: dict, keywords: dict[str, list[str]], start, end
) -> tuple[list[Source], str | None, list[dict]]:
    try:
        df = fetch_frame(
            "briefing.flash",
            briefing_sources.fetch_flash_news,
            settings=settings,
        )
    except DataUnavailable as exc:
        return [], f"市场快讯取数失败：{exc.reason}", []
    items = []
    for row in _records(df):
        moment = _parse_dt(row.get("time"))
        if not _in_window(moment, start, end):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        items.append(row)
    # 改版：先把同一事件的多条报道合并（R2），再按命中次数和时间取前 10
    top = rank.top_market_news(rank.cluster(items), keywords, n=10)
    terms = [t for values in keywords.values() for t in values]
    meta = []
    for row in top:
        moment = _parse_dt(row.get("time"))
        fresh = moment is not None and 0 <= (end - moment).total_seconds() <= FRESH_HOURS * 3600
        meta.append(
            {"group": rank.group_of(row, terms), "outlets": list(row.get("outlets") or []), "fresh": fresh}
        )
    return [
        Source(
            id=0,
            kind="flash",
            title=str(row.get("title") or ""),
            time=row.get("time"),
            text=str(row.get("content") or row.get("title") or ""),
            url=row.get("url"),
        )
        for row in top
    ], None, meta


DEFAULT_INCLUDE = frozenset({"macro", "overnight", "flash"})


def gather(
    ctx,
    now: datetime,
    *,
    window: tuple[datetime, datetime] | None = None,
    include: frozenset[str] = DEFAULT_INCLUDE,
    macro_day: date | None = None,
) -> Collected:
    """Snapshot inputs, fetch every source once and return the globally numbered set.

    ``window`` overrides the news window, ``include`` picks which of macro / overnight /
    flash blocks are fetched, ``macro_day`` overrides the macro calendar day (default
    ``now.date()``). With no optional arguments the behaviour is the morning briefing's.
    """
    candidates, keywords, settings, calendar, extras = _snapshot(ctx)
    start, end = window if window is not None else _window_mod.compute(calendar, now)

    holdings: list[HoldingBlock] = []
    errors: dict[str, str] = {}
    for inst, group in candidates:
        quote, settle = extras.get(inst["id"], (None, None))
        block = HoldingBlock(instrument=inst, group=group, quote=quote, settle=settle)
        terms = keywords[f"{inst['kind']}:{inst['code']}"]
        try:
            block.news = _news_for(inst, terms, settings, start, end)
        except DataUnavailable as exc:
            label = "新闻" if inst["kind"] == "stock" else "公告"
            block.error = f"{inst['name']}{label}取数失败：{exc.reason}"
            errors[f"{inst['kind']}:{inst['code']}"] = block.error
        holdings.append(block)

    macro, macro_error = [], None
    overnight, overnight_error = [], None
    market_news, flash_error, market_meta = [], None, []
    if "macro" in include:
        macro, macro_error = _macro_sources(settings, macro_day or now.date())
    if "overnight" in include:
        overnight, overnight_error = _overnight_sources(settings)
    if "flash" in include:
        market_news, flash_error, market_meta = _flash_sources(settings, keywords, start, end)

    next_id = 1
    for block in holdings:
        for source in block.news:
            source.id = next_id
            next_id += 1
    for section in (macro, overnight, market_news):
        for source in section:
            source.id = next_id
            next_id += 1

    sources = [source for block in holdings for source in block.news]
    sources += macro + overnight + market_news
    if macro_error:
        errors["macro"] = macro_error
    if overnight_error:
        errors["overnight"] = overnight_error
    if flash_error:
        errors["market_news"] = flash_error
    return Collected(
        window_start=start,
        window_end=end,
        sources=sources,
        holdings=holdings,
        macro=macro,
        overnight=overnight,
        market_news=market_news,
        errors=errors,
        market_meta=market_meta,
    )
