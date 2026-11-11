"""Assemble the numbered sources and the fenced "资料块" for one chat question.

Order is priority (Task 10 / L10); over budget the tail is cut first:

1. ``manual``     – library items the user added (``context["items"]``, every chunk) and
                    archive entries (``context["archive"]``) — the ONLY way archive rows
                    or AI-generated items reach the model (Q35);
2. ``facts``      – extracted key figures of those items and of the search hits;
3. ``chunks``     – hybrid search hits (``search.search_ctx``; skips archive / AI items);
4. ``instrument`` – cached archive data of the conversation's instrument (or, in the
                    综合工作区, of each instrument in ``context["instruments"]``), read with
                    ``read_block(..., trigger=False)`` so nothing goes to the network;
                    structured values go through ``facts.annotate_fields`` placeholders;
5. ``briefing``   – today's cleaned morning briefing (only when the switch is on).

``ctx.conn`` is only touched under ``ctx.lock``; embedding happens inside
``search_ctx`` outside the lock.
"""

import json
import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from panel import clock
from panel.ai import guard
from panel.archive import holding
from panel.archive import service as archive_service
from panel.briefing import clean as briefing_clean
from panel.briefing import repo as briefing_repo
from panel.instruments import repo as instruments_repo
from panel.library import embed
from panel.library import repo as lib
from panel.library import search
from panel.llm.client import estimate_tokens

log = logging.getLogger("panel.chat")

FENCE_START = "<<<资料开始>>>"
FENCE_END = "<<<资料结束>>>"
SECTIONS = ("manual", "facts", "chunks", "instrument", "briefing")

MAX_FACTS = 40
NEWS_DAYS = 7
MAX_TITLES = 20
FIN_PERIODS = 4
TOP_HOLDINGS = 10
MAX_RANKING_ROWS = 12
MAX_PAYLOAD_CHARS = 4000

_CITATION = re.compile(r"\[\d+\]")
_PAYLOAD_TEXT_KEYS = frozenset({"text", "impact", "title", "name"})
_PAYLOAD_SKIP = frozenset({"checks", "sources", "template", "verification"})
_MAIN_FINANCIALS = (
    ("营业总收入", "amount"),
    ("归母净利润", "amount"),
    ("扣非净利润", "amount"),
    ("经营现金流量净额", "amount"),
    ("基本每股收益", "per_share"),
    ("每股净资产", "per_share"),
    ("净资产收益率(ROE)", "pct"),
    ("毛利率", "pct"),
    ("销售净利率", "pct"),
    ("资产负债率", "pct"),
)
_COMMON = "常用指标"


@dataclass
class ChatSource(guard.Source):
    """A ``guard.Source`` plus what a citation needs (Task 11 jumps to the original)."""

    section: str = "chunks"
    doc_title: str | None = None
    page: int | None = None
    item_id: int | None = None
    chunk_id: int | None = None
    archive_id: int | None = None
    instrument_id: int | None = None
    ocr: bool = False


def section_of(source: guard.Source) -> str:
    return getattr(source, "section", "chunks")


# ------------------------------------------------------------------ number formatting


def _num(value) -> str | None:
    """Plain decimal text, never scientific notation (the verifier reads digits)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    if d == d.to_integral_value():
        return str(d.quantize(Decimal(1)))
    return format(d.quantize(Decimal("0.0001")).normalize(), "f")


def _suffixed(value, suffix: str) -> str | None:
    text = _num(value)
    return None if text is None else text + suffix


def _yi(value) -> str | None:
    """元 → 亿元 with two decimals."""
    text = _num(value)
    if text is None:
        return None
    return f"{Decimal(text) / Decimal(100000000):.2f}亿元"


def _fields(pairs) -> dict | None:
    out = {key: value for key, value in pairs if value not in (None, "")}
    return out if any(key != "日期" for key in out) else None


# ------------------------------------------------------------------ library sections


def _chunk_source(row: dict, title: str, section: str) -> ChatSource:
    ocr = bool(row.get("ocr"))
    page = row.get("page")
    label = title + (f"（第{page}页）" if page else "")
    return ChatSource(
        id=0,
        kind="资料片段（OCR识别，可能有错字）" if ocr else "资料片段",
        title=label,
        time=row.get("doc_date"),
        text=str(row.get("body") or ""),
        section=section,
        doc_title=title,
        page=page,
        item_id=row.get("item_id"),
        chunk_id=row.get("chunk_id"),
        ocr=ocr,
    )


def _fact_source(fact: dict, title: str, ocr: bool) -> ChatSource:
    head = " ".join(str(x) for x in (fact.get("subject"), fact.get("period"), fact.get("metric")) if x)
    text = f"{head}：{fact.get('value')}{fact.get('unit') or ''}\n原文：{fact.get('quote') or ''}"
    page = fact.get("page")
    return ChatSource(
        id=0,
        kind="抽取记录（OCR识别，可能有错字）" if ocr else "抽取记录",
        title=title + (f"（第{page}页）" if page else ""),
        time=None,
        text=text,
        section="facts",
        doc_title=title,
        page=page,
        item_id=fact.get("item_id"),
        chunk_id=fact.get("chunk_id"),
        ocr=ocr,
    )


def _payload_text(payload) -> str:
    """Readable text of an archived / briefing payload: its prose fields, citations removed."""
    parts: list[str] = []

    def walk(value, key=None):
        if isinstance(value, dict):
            for k, v in value.items():
                if k not in _PAYLOAD_SKIP:
                    walk(v, k)
        elif isinstance(value, list):
            for v in value:
                walk(v, key)
        elif isinstance(value, str) and key in _PAYLOAD_TEXT_KEYS and value.strip():
            parts.append(value.strip())

    walk(payload.get("content", payload) if isinstance(payload, dict) else payload)
    text = "\n".join(dict.fromkeys(parts))
    text = _CITATION.sub("", text).replace(guard.DELETED_MARK, "")
    return text[:MAX_PAYLOAD_CHARS]


def _manual(conn, context: dict) -> tuple[list[ChatSource], list[int]]:
    """Manually added items (all chunks, in order) then archive entries."""
    out: list[ChatSource] = []
    item_ids: list[int] = []
    for item_id in context["items"]:
        item = lib.get_item(conn, item_id)
        if item is None:
            continue
        item_ids.append(item_id)
        rows = conn.execute(
            "SELECT id AS chunk_id, item_id, body, page, ocr FROM library_chunks"
            " WHERE item_id=? ORDER BY seq",
            (item_id,),
        ).fetchall()
        for row in rows:
            out.append(_chunk_source({**dict(row), "doc_date": item["doc_date"]}, item["title"], "manual"))
    for archive_id in context["archive"]:
        row = conn.execute("SELECT * FROM library_archive WHERE id=?", (archive_id,)).fetchone()
        if row is None:
            continue
        try:
            payload = json.loads(row["payload_json"])
        except ValueError:
            continue
        text = _payload_text(payload)
        if not text:
            continue
        out.append(
            ChatSource(
                id=0,
                kind="归档资料",
                title=row["title"],
                time=str(row["archived_at"])[:10],
                text=text,
                section="manual",
                doc_title=row["title"],
                archive_id=row["id"],
            )
        )
    return out, item_ids


def _facts(conn, facts: list[dict]) -> list[ChatSource]:
    out = []
    titles: dict[int, str] = {}
    for fact in facts[:MAX_FACTS]:
        item_id = fact["item_id"]
        if item_id not in titles:
            item = lib.get_item(conn, item_id)
            titles[item_id] = item["title"] if item else ""
        ocr = False
        if fact.get("chunk_id"):
            row = conn.execute("SELECT ocr FROM library_chunks WHERE id=?", (fact["chunk_id"],)).fetchone()
            ocr = bool(row and row["ocr"])
        out.append(_fact_source(fact, titles[item_id], ocr))
    return out


# ------------------------------------------------------------------ instrument data


def _data(ctx, inst: dict, name: str):
    """Cached dataset rows (no network: ``trigger=False``); ``None`` when absent."""
    block = archive_service.read_block(ctx, inst, name, trigger=False)
    return block["data"] if block["status"] == "ok" else None


def _latest(rows, key="date"):
    rows = [r for r in rows or [] if isinstance(r, dict) and r.get(key)]
    return max(rows, key=lambda r: str(r[key])) if rows else None


def _recent(rows, key: str, since: str) -> list[dict]:
    rows = [r for r in rows or [] if isinstance(r, dict) and str(r.get(key) or "")[:10] >= since]
    return sorted(rows, key=lambda r: str(r[key]), reverse=True)[:MAX_TITLES]


def _structured(inst: dict, title: str, time, fields) -> ChatSource | None:
    if not fields:
        return None
    return ChatSource(
        id=0,
        kind="标的档案数据",
        title=f"{inst['name']}（{inst['code']}）{title}",
        time=time,
        text="",
        fields=fields,
        section="instrument",
        doc_title=f"{inst['name']}（{inst['code']}）{title}",
        instrument_id=inst["id"],
    )


def _titles(inst: dict, title: str, rows: list[dict], date_key: str) -> ChatSource | None:
    if not rows:
        return None
    lines = [f"{str(r.get(date_key) or '')[:16]} {r.get('title') or ''}".strip() for r in rows]
    return ChatSource(
        id=0,
        kind="标题列表",
        title=f"{inst['name']}（{inst['code']}）{title}",
        time=str(rows[0].get(date_key) or "")[:10] or None,
        text="\n".join(lines),
        section="instrument",
        doc_title=f"{inst['name']}（{inst['code']}）{title}",
        instrument_id=inst["id"],
    )


def _kline_source(inst, rows):
    last = _latest(rows)
    if last is None:
        return None
    return _structured(inst, "最新行情", last["date"], _fields([
        ("日期", last.get("date")),
        ("收盘", _num(last.get("close"))),
        ("开盘", _num(last.get("open"))),
        ("最高", _num(last.get("high"))),
        ("最低", _num(last.get("low"))),
        ("成交额", _yi(last.get("amount"))),
    ]))


def _stock(ctx, inst) -> list[ChatSource | None]:
    out = [_kline_source(inst, _data(ctx, inst, "kline"))]
    last = _latest(_data(ctx, inst, "valuation"))
    if last is not None:
        out.append(_structured(inst, "估值", last["date"], _fields([
            ("日期", last.get("date")),
            ("收盘价", _num(last.get("close"))),
            ("涨跌幅", _suffixed(last.get("pct"), "%")),
            ("总市值", _yi(last.get("total_mv"))),
            ("流通市值", _yi(last.get("float_mv"))),
            ("市盈率TTM", _num(last.get("pe_ttm"))),
            ("市盈率(静)", _num(last.get("pe_static"))),
            ("市净率", _num(last.get("pb"))),
        ])))
    table: dict[str, dict[str, object]] = {}
    for row in _data(ctx, inst, "financials") or []:
        if isinstance(row, dict) and row.get("category") == _COMMON and row.get("period"):
            table.setdefault(str(row["period"]), {})[row.get("indicator")] = row.get("value")
    for period in sorted(table, reverse=True)[:FIN_PERIODS]:
        values = table[period]
        pairs = [("日期", period)]
        for name, kind in _MAIN_FINANCIALS:
            value = values.get(name)
            if kind == "amount":
                pairs.append((name, _yi(value)))
            elif kind == "pct":
                pairs.append((name, _suffixed(value, "%")))
            else:
                pairs.append((name, _suffixed(value, "元")))
        out.append(_structured(inst, f"主要财务指标 {period}", period, _fields(pairs)))
    return out


def _fund(ctx, inst) -> list[ChatSource | None]:
    out: list[ChatSource | None] = []
    if inst["kind"] == "etf":
        out.append(_kline_source(inst, _data(ctx, inst, "kline")))
    else:
        last = _latest(_data(ctx, inst, "nav"))
        if last is not None:
            out.append(_structured(inst, "最新净值", last["date"], _fields([
                ("日期", last.get("date")),
                ("单位净值", _num(last.get("unit"))),
                ("累计净值", _num(last.get("acc"))),
                ("日增长率", _suffixed(last.get("daily_pct"), "%")),
            ])))
    overview = _data(ctx, inst, "overview")
    row = overview[0] if isinstance(overview, list) and overview else None
    if isinstance(row, dict):
        out.append(_structured(inst, "基金概况", None, _fields([
            ("基金类型", row.get("fund_type")),
            ("净资产规模", row.get("net_assets")),
            ("份额规模", row.get("shares")),
            ("基金管理人", row.get("company")),
            ("基金经理", row.get("managers")),
            ("管理费率", row.get("mgmt_fee")),
            ("托管费率", row.get("custody_fee")),
            ("业绩比较基准", row.get("benchmark")),
            ("跟踪标的", row.get("tracking")),
        ])))
    ranking = [r for r in _data(ctx, inst, "ranking") or [] if isinstance(r, dict)]
    pairs = []
    for r in ranking[:MAX_RANKING_ROWS]:
        period = r.get("period") or ""
        pairs += [
            (f"{period}收益率", _suffixed(r.get("return_pct"), "%")),
            (f"{period}最大回撤", _suffixed(r.get("max_drawdown_pct"), "%")),
            (f"{period}同类排名", r.get("rank")),
        ]
    out.append(_structured(inst, "阶段业绩", None, _fields(pairs)))
    # 占比不是数字（"--"、空）的那一行跳过，不连累整个档案块
    holdings = [
        r for r in _data(ctx, inst, "holdings") or []
        if isinstance(r, dict) and _num(r.get("weight_pct")) is not None
    ]
    holdings.sort(key=lambda r: -Decimal(_num(r["weight_pct"])))
    top = holdings[:TOP_HOLDINGS]
    if top:
        quarter = str(top[0].get("quarter") or "")
        out.append(_structured(inst, f"前十大持仓 {quarter}".strip(), None, _fields([
            (f"{r.get('stock_name')}（{r.get('stock_code')}）占净值比例", _suffixed(r.get("weight_pct"), "%"))
            for r in top
        ])))
    return out


def _positions(inst, rows: list[dict]) -> list[ChatSource | None]:
    out = []
    for row in rows:
        if _num(row.get("quantity")) in (None, "0"):
            continue
        account = (row.get("account") or {}).get("name") or ""
        out.append(_structured(inst, f"我的持仓｜{account}", row.get("price_as_of"), _fields([
            ("日期", row.get("price_as_of")),
            ("持有数量", _num(row.get("quantity"))),
            ("摊薄成本", _num(row.get("diluted_unit"))),
            ("持仓均价", _num(row.get("avg_unit"))),
            ("现价", _num(row.get("price"))),
            ("市值", _suffixed(row.get("market_value"), "元")),
            ("浮动盈亏", _suffixed(row.get("floating_pnl"), "元")),
            ("浮动盈亏率", _suffixed(row.get("floating_pnl_pct"), "%")),
            ("持有天数", _num(row.get("holding_days"))),
        ])))
    return out


def _instrument(ctx, instrument_id: int) -> list[ChatSource]:
    with ctx.lock:
        row = instruments_repo.get_instrument(ctx.conn, instrument_id)
        if row is None:
            return []
        inst = dict(row)
        positions = holding.compute(ctx.conn, instrument_id, clock.today_cn())
    since = (clock.today_cn() - timedelta(days=NEWS_DAYS)).isoformat()
    if inst["kind"] == "stock":
        out = _stock(ctx, inst)
        out += _positions(inst, positions)
        out.append(_titles(inst, f"近{NEWS_DAYS}天新闻标题",
                           _recent(_data(ctx, inst, "news"), "published_at", since), "published_at"))
        out.append(_titles(inst, f"近{NEWS_DAYS}天公告标题",
                           _recent(_data(ctx, inst, "notices"), "date", since), "date"))
    elif inst["kind"] in ("fund", "etf"):
        out = _fund(ctx, inst)
        out += _positions(inst, positions)
        out.append(_titles(inst, f"近{NEWS_DAYS}天公告标题",
                           _recent(_data(ctx, inst, "announcements"), "date", since), "date"))
    else:
        out = _positions(inst, positions)
    return [source for source in out if source is not None]


def _briefing(ctx) -> list[ChatSource]:
    day = clock.today_cn().isoformat()
    with ctx.lock:
        record = briefing_repo.get(ctx.conn, day)
    if record is None or record.get("status") == "running":
        return []
    text = _payload_text(briefing_clean.clean_record(record))
    if not text:
        return []
    return [ChatSource(id=0, kind="今日晨报", title=f"晨报 {day}", time=day, text=text,
                       section="briefing", doc_title=f"晨报 {day}")]


# ------------------------------------------------------------------ assembly


def _defused(text: str) -> str:
    """资料里伪造的分隔符不能提前"关上"资料块。"""
    return text.replace("<<<", "‹‹‹").replace(">>>", "›››")


MODEL_MISSING_WARNING = "向量模型文件缺失，本次未检索资料库"


def build(
    ctx, conversation: dict, question: str, *, budget: int, warnings: list[str] | None = None
) -> tuple[list[guard.Source], str, int]:
    """-> (numbered sources that fit ``budget`` tokens, the fenced 资料块 ("" when none),
    how many sources were left out for the budget — 总设计 §8.2 要告诉用户).
    Problems that only drop a part of the context (e.g. the embedding model files are
    missing) are appended to ``warnings`` instead of failing the answer."""
    context = conversation.get("context") or {}
    ctx.ensure_connection()
    with ctx.lock:
        manual, manual_items = _manual(ctx.conn, context)
        manual_facts = lib.facts_for(ctx.conn, manual_items)

    hits = {"facts": [], "chunks": []}
    if context.get("library", True) and (question or "").strip():
        try:
            hits = search.search_ctx(ctx, question)
        except embed.ModelMissing:  # answer from the rest of the context
            log.warning("chat library search skipped: embedding model missing")
            if warnings is not None:
                warnings.append(MODEL_MISSING_WARNING)

    seen_facts: set[int] = set()
    fact_rows = []
    for fact in manual_facts + hits["facts"]:
        if fact["id"] not in seen_facts:
            seen_facts.add(fact["id"])
            fact_rows.append(fact)
    seen_chunks = {s.chunk_id for s in manual if s.chunk_id is not None}
    with ctx.lock:
        fact_sources = _facts(ctx.conn, fact_rows)
    chunk_sources = [
        _chunk_source(row, row["title"], "chunks")
        for row in hits["chunks"]
        if row["chunk_id"] not in seen_chunks
    ]

    instrument_sources: list[ChatSource] = []
    if context.get("instrument_data", True):
        ids = [conversation.get("instrument_id")] + list(context.get("instruments") or [])
        for instrument_id in dict.fromkeys(i for i in ids if i is not None):
            instrument_sources += _instrument(ctx, instrument_id)

    briefing_sources = _briefing(ctx) if context.get("briefing") else []

    ordered = manual + fact_sources + chunk_sources + instrument_sources + briefing_sources
    for index, source in enumerate(ordered, start=1):
        source.id = index
    reserve = estimate_tokens(FENCE_START + "\n\n" + FENCE_END)
    kept, omitted = guard.select_sources(ordered, max(budget - reserve, 0), lambda s: (s.id,))
    if not kept:
        return [], "", omitted
    return kept, f"{FENCE_START}\n{_defused(guard.format_sources(kept))}\n{FENCE_END}", omitted
