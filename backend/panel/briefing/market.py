"""Market-wide data for the midday/close reports, as numbered-source candidates.

History (previous snapshots) is read under ``ctx.lock``; every network call runs outside
it through ``fetch_frame``. A failing block only records a Chinese reason in ``errors``.
Snapshots are written by the report service, not here. Sources get ``id=0``; the caller
numbers them.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

from panel import clock, net
from panel.ai.guard import Source
from panel.briefing import reports_repo, signal
from panel.briefing.collect import _records
from panel.data import market_sources
from panel.data.source import DataUnavailable, fetch_frame
from panel.settings_store import get_all

TOP_N = 5
HISTORY_DAYS = 10
TURNOVER_SYMBOLS = ("sh000001", "sz399001")  # 沪 + 深 = 两市

_BIG3 = ("道琼斯", "纳斯达克", "标普 500")


@dataclass
class MarketData:
    sources: list[Source] = field(default_factory=list)
    by_key: dict[str, Source] = field(default_factory=dict)
    signal: dict = field(default_factory=lambda: {"label": None, "basis": None})
    industries: list[dict] = field(default_factory=list)
    concepts: list[dict] = field(default_factory=list)
    flows: list[dict] = field(default_factory=list)
    sector_names: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    snapshot: dict = field(default_factory=dict)


def _fnum(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _pct(value) -> str | None:
    number = _fnum(value)
    return None if number is None else f"{number:+.2f}%"


def _yi(value) -> str | None:
    number = _fnum(value)
    return None if number is None else f"{number:.2f}"


def _signed_yi(value) -> str | None:
    number = _fnum(value)
    return None if number is None else f"{number:+.2f}"


def _fields_text(fields: dict) -> str:
    return "\n".join(f"{key}: {value}" for key, value in fields.items() if value is not None)


def _source(title: str, time, fields: dict) -> Source:
    fields = {k: v for k, v in fields.items() if v is not None}
    return Source(
        id=0, kind="market", title=title, time=str(time), text=_fields_text(fields), fields=fields
    )


def snapshot_in_window(slot: str, moment: datetime) -> bool:
    """Whether a snapshot taken at ``moment`` is a genuine midday (11:30-13:00) / close (15:00+) value."""
    minutes = moment.hour * 60 + moment.minute
    if slot == "midday":
        return 11 * 60 + 30 <= minutes < 13 * 60
    return minutes >= 15 * 60


def _comparable(slot: str, payload: dict) -> bool:
    try:
        return snapshot_in_window(slot, datetime.fromisoformat(str(payload.get("captured_at"))))
    except ValueError:
        return False


def _history(ctx, now: datetime, slot: str):
    """Previous same-slot snapshot and recent close snapshots (newest first), read under the lock."""
    ctx.ensure_connection()
    today = now.date().isoformat()
    since = (now.date() - timedelta(days=HISTORY_DAYS)).isoformat()
    with ctx.lock:
        conn = ctx.conn
        settings = get_all(conn)
        previous = reports_repo.latest_snapshot(conn, slot, today)
        closes = reports_repo.snapshots_since(conn, "close", since) if slot == "close" else []
    return settings, previous, [
        payload for day, payload in closes if day < today and _comparable("close", payload)
    ]


def gather_market(ctx, now: datetime, slot: Literal["midday", "close"]) -> MarketData:
    settings, previous, closes = _history(ctx, now, slot)
    stamp = clock.stamp()
    data = MarketData()
    prev_payload = previous[1] if previous else {}
    if not _comparable(slot, prev_payload):
        prev_payload = {}

    def add(key: str, source: Source) -> None:
        data.by_key[key] = source
        data.sources.append(source)

    def run(key: str, label: str, fn):
        """Run one block; return its result or None after recording the Chinese reason."""
        try:
            return fn()
        except DataUnavailable as exc:
            data.errors[key] = f"{label}取数失败：{exc.reason}"
        except Exception as exc:  # noqa: BLE001 - one block must never stop the rest
            data.errors[key] = f"{label}处理失败：{type(exc).__name__}"
        return None

    def fetch(name: str, fn, **kw):
        return fetch_frame(f"report.{name}", fn, settings=settings, **kw)

    # -- indices + turnover (one HTTP client, created and closed outside the lock)
    def load_indices():
        client = net.httpx_client(settings)
        try:
            return _records(fetch("indices", lambda: market_sources.fetch_index_quotes(client)))
        finally:
            close = getattr(client, "close", None)
            if close is not None:
                close()

    index_rows = run("indices", "指数行情", load_indices) or []
    pct_by_name: dict[str, float] = {}
    for row in index_rows:
        pct = _fnum(row.get("pct"))
        if pct is not None:
            pct_by_name[str(row["name"])] = pct
        add(
            f"index:{row['symbol']}",
            _source(
                str(row["name"]),
                row.get("time") or stamp,
                {
                    "最新价": _yi(row.get("price")),
                    "涨跌": _signed_yi(row.get("change")),
                    "涨跌幅": _pct(row.get("pct")),
                    "成交额(亿元)": _yi(row.get("amount_yi")),
                },
            ),
        )

    turnover_yi = None
    if index_rows:
        parts = [
            _fnum(r.get("amount_yi")) for r in index_rows if r.get("symbol") in TURNOVER_SYMBOLS
        ]
        if parts and all(p is not None for p in parts) and len(parts) == len(TURNOVER_SYMBOLS):
            turnover_yi = round(sum(parts), 2)
        else:
            data.errors["turnover"] = "两市成交额缺少沪深指数数据"
        if turnover_yi is not None:
            change = signal.turnover_change(turnover_yi, _fnum(prev_payload.get("turnover_yi")))
            add(
                "turnover",
                _source(
                    "两市成交额",
                    index_rows[0].get("time") or stamp,
                    {
                        "成交额(亿元)": _yi(turnover_yi),
                        "比上一交易日同时段": None if change is None else f"{change:+.1f}%",
                    },
                ),
            )
    else:
        data.errors.setdefault("turnover", "两市成交额缺少指数行情")

    # -- breadth
    def load_breadth():
        row = _records(fetch("breadth", market_sources.fetch_breadth))[0]
        counts = {k: _fnum(row.get(k)) for k in ("up", "down", "flat", "limit_up", "limit_down")}
        if counts["up"] is None or counts["down"] is None:
            raise ValueError("涨跌家数不完整")
        return row, counts

    breadth = run("breadth", "涨跌家数", load_breadth)
    if breadth:
        row, c = breadth
        up, down = int(c["up"]), int(c["down"])
        limit_up = int(c["limit_up"] or 0)
        limit_down = int(c["limit_down"] or 0)

        def count(key):
            number = _fnum(row.get(key))
            return None if number is None else int(number)

        add(
            "breadth",
            _source(
                "涨跌家数",
                row.get("as_of") or stamp,
                {
                    "上涨家数": up,
                    "下跌家数": down,
                    "平盘家数": count("flat"),
                    "涨停": limit_up,
                    "跌停": limit_down,
                    "真实涨停": count("real_limit_up"),
                    "真实跌停": count("real_limit_down"),
                    "停牌": count("suspended"),
                    "活跃度": None if _fnum(row.get("activity_pct")) is None else f"{_fnum(row['activity_pct']):.2f}%",
                },
            ),
        )
        data.signal = {
            "label": signal.market_signal(up, down),
            "basis": f"上涨 {up} · 下跌 {down} · 涨停 {limit_up} / 跌停 {limit_down}",
        }

    # -- THS industries
    industry_top5: list[str] = []

    def load_industry():
        rows = [
            r for r in _records(fetch("industry", market_sources.fetch_ths_industries))
            if _fnum(r.get("pct")) is not None
        ]
        if not rows:
            raise ValueError("行业板块没有有效涨跌幅")
        return rows

    industry_rows = run("industry_top", "行业板块", load_industry)
    if industry_rows:
        data.sector_names = [str(r["name"]) for r in industry_rows]
        ranked = sorted(industry_rows, key=lambda r: -_fnum(r["pct"]))
        top, bottom = ranked[:TOP_N], ranked[::-1][:TOP_N]
        industry_top5 = [str(r["name"]) for r in top]
        fields = {f"领涨{i}": f"{r['name']} {_pct(r['pct'])}" for i, r in enumerate(top, 1)}
        fields.update({f"领跌{i}": f"{r['name']} {_pct(r['pct'])}" for i, r in enumerate(bottom, 1)})
        add("industry_top", _source("行业板块涨跌幅排名", stamp, fields))
        for side, rows in (("涨幅前", top), ("跌幅前", bottom)):
            for r in rows:
                data.industries.append(
                    {
                        "side": side,
                        "name": str(r["name"]),
                        "pct": _fnum(r["pct"]),
                        "amount_yi": _fnum(r.get("amount_yi")),
                        "net_inflow_yi": _fnum(r.get("net_inflow_yi")),
                        "leader": r.get("leader"),
                        "leader_pct": _fnum(r.get("leader_pct")),
                    }
                )

    # -- THS fund flow
    def load_flow():
        rows = [
            r for r in _records(fetch("flow", market_sources.fetch_ths_fund_flow))
            if _fnum(r.get("net_yi")) is not None
        ]
        if not rows:
            raise ValueError("行业资金流没有有效净额")
        return rows

    flow_rows = run("flow_top", "行业资金流", load_flow)
    if flow_rows:
        ranked = sorted(flow_rows, key=lambda r: -_fnum(r["net_yi"]))
        inflow, outflow = ranked[:TOP_N], ranked[::-1][:TOP_N]
        fields = {
            f"净流入{i}": f"{r['name']} {_signed_yi(r['net_yi'])}亿元" for i, r in enumerate(inflow, 1)
        }
        fields.update(
            {f"净流出{i}": f"{r['name']} {_signed_yi(r['net_yi'])}亿元" for i, r in enumerate(outflow, 1)}
        )
        add("flow_top", _source("行业资金流向排名", stamp, fields))
        for side, rows in (("净流入", inflow), ("净流出", outflow)):
            for r in rows:
                data.flows.append(
                    {"side": side, "name": str(r["name"]), "net_yi": _fnum(r["net_yi"]),
                     "pct": _fnum(r.get("pct"))}
                )

    # -- style spreads
    spreads = signal.style_spreads(pct_by_name)
    if spreads:
        add(
            "style",
            _source(
                "风格差",
                index_rows[0].get("time") or stamp,
                {name: f"{value:+.2f}个百分点" for name, value in spreads.items()},
            ),
        )
    else:
        data.errors["style"] = "风格差缺少指数数据"

    concept_top5: list[str] = []
    if slot == "close":
        # -- Sina concepts
        def load_concepts():
            rows = [
                r for r in _records(fetch("concepts", market_sources.fetch_sina_concepts))
                if _fnum(r.get("pct")) is not None
            ]
            if not rows:
                raise ValueError("概念板块没有有效涨跌幅")
            return rows

        concept_rows = run("concept_top", "概念板块", load_concepts)
        if concept_rows:
            ranked = sorted(concept_rows, key=lambda r: -_fnum(r["pct"]))[:TOP_N]
            concept_top5 = [str(r["name"]) for r in ranked]
            add(
                "concept_top",
                _source(
                    "概念板块涨幅排名",
                    stamp,
                    {f"领涨{i}": f"{r['name']} {_pct(r['pct'])}" for i, r in enumerate(ranked, 1)},
                ),
            )
            data.concepts = [
                {"name": str(r["name"]), "pct": _fnum(r["pct"]), "count": _fnum(r.get("count"))}
                for r in ranked
            ]

        # -- limit-up pool
        def load_zt():
            return _records(fetch("zt", lambda: market_sources.fetch_zt_pool(now.date())))

        zt_rows = run("limit_up", "涨停池", load_zt)
        if zt_rows:
            boards = [(_fnum(r.get("boards")) or 0, str(r.get("name"))) for r in zt_rows]
            highest = int(max(b for b, _ in boards))
            leaders = [n for b, n in boards if b == highest][:TOP_N]
            add(
                "limit_up",
                _source(
                    "涨停池",
                    stamp,
                    {"涨停数": len(zt_rows), "最高连板": highest, "最高连板个股": "、".join(leaders)},
                ),
            )

        # -- margin (SSE call takes ~12 s; fetch_frame has no per-call timeout to tune)
        def load_margin():
            rows = _records(fetch("margin", lambda: market_sources.fetch_margin_sse(now.date())))
            rows = [r for r in rows if _fnum(r.get("margin_balance_yi")) is not None]
            if not rows:
                raise ValueError("两融没有有效余额")
            return rows

        margin_rows = run("margin", "融资余额", load_margin)
        if margin_rows:
            last = margin_rows[-1]
            delta = None
            if len(margin_rows) > 1:
                delta = _fnum(last["margin_balance_yi"]) - _fnum(margin_rows[-2]["margin_balance_yi"])
            add(
                "margin",
                _source(
                    "上交所融资余额",
                    last.get("date") or stamp,
                    {
                        "日期": last.get("date"),
                        "融资余额(亿元)": _yi(last["margin_balance_yi"]),
                        "较前一日变化(亿元)": _signed_yi(delta),
                    },
                ),
            )

        # -- consecutive days in the industry top 5
        if industry_top5:
            history = [p.get("industry_top5") or [] for p in closes]
            history = [h for h in history if h]
            counts = signal.streaks(industry_top5, history)
            add(
                "streaks",
                _source("行业连续上榜天数", stamp, {n: f"连续{d}天" for n, d in counts.items()}),
            )

    data.snapshot = {
        "indices": [
            {
                "symbol": r["symbol"], "name": r["name"], "price": _fnum(r.get("price")),
                "pct": _fnum(r.get("pct")), "amount_yi": _fnum(r.get("amount_yi")),
            }
            for r in index_rows
        ],
        "captured_at": now.isoformat(sep=" ", timespec="seconds"),
        "turnover_yi": turnover_yi,
        "industry_top5": industry_top5,
        "concept_top5": concept_top5,
    }
    return data


def overnight_signal_of(collected) -> dict:
    """Signal from the three US index moves in the briefing's overnight sources."""
    pcts: list[float] = []
    for source in collected.overnight:
        if source.title not in _BIG3:
            continue
        text = str((source.fields or {}).get("涨跌幅") or "").replace("%", "").strip()
        value = _fnum(text)
        if value is not None:
            pcts.append(value)
    label = signal.overnight_signal(pcts)
    if label is None:
        return {"label": None, "basis": None}
    ups = sum(1 for p in pcts if p > 0)
    downs = sum(1 for p in pcts if p < 0)
    flats = len(pcts) - ups - downs
    name = "美股三大指数" if len(pcts) == len(_BIG3) else f"美股{len(pcts)}个指数"
    basis = f"{name} {ups} 涨 {downs} 跌" + (f" {flats} 平" if flats else "")
    return {"label": label, "basis": basis}


def sector_whitelist(settings: dict) -> tuple[list[str], str | None]:
    """THS industry names for the briefing's sector tagging, or ([], reason)."""
    try:
        df = fetch_frame(
            "report.industry_names", market_sources.fetch_ths_industries, settings=settings
        )
    except DataUnavailable as exc:
        return [], f"同花顺行业名单取数失败：{exc.reason}"
    return [str(r["name"]) for r in _records(df) if r.get("name")], None
