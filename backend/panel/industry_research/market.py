"""行业研究的行情来源：板块表现、当日行情、研报热度。

每项独立成败：失败只记数据名，不影响其他项。网络请求都在锁外（只在读设置时短暂持锁）。
数值单位写在值里（"3.21%"、"512.30亿元"），不写在字段名里。"""

from datetime import date, datetime, timedelta

from panel import settings_store
from panel.ai import guard
from panel.data import industry_sources
from panel.data.source import fetch_frame
from panel.industry import service
from panel.industry.service import best_matches

PERF_NAME = "板块表现"
DAY_NAME = "当日行情"
HEAT_NAME = "研报热度"
HEAT_DAYS = 30
_WINDOWS = (("近1个月涨跌幅", 30), ("近3个月涨跌幅", 91), ("近1年涨跌幅", 365))


def _pct(v) -> str:
    text = f"{float(v):.2f}%"
    return "0.00%" if text == "-0.00%" else text


def _yi(v) -> str:
    return f"{float(v):.2f}亿元"


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _perf_fields(df, today: date) -> dict:
    rows = []
    for d, c in zip(df["date"], df["close"]):
        c = _num(c)
        if c is None or c <= 0:
            continue
        try:
            rows.append((datetime.strptime(str(d)[:10], "%Y-%m-%d").date(), c))
        except ValueError:
            continue
    rows = sorted(r for r in rows if r[0] <= today)
    if not rows:
        return {}
    last_date, last = rows[-1]
    out = {}
    for label, days in _WINDOWS:
        cutoff = today - timedelta(days=days)
        base = [c for d, c in rows if d <= cutoff]
        if base:
            out[label] = _pct((last / base[-1] - 1) * 100)
    year = [c for d, c in rows if d >= today - timedelta(days=365)]
    if year:
        peak, worst = year[0], 0.0
        for c in year:
            peak = max(peak, c)
            worst = min(worst, (c / peak - 1) * 100)
        out["近1年最大回撤"] = _pct(worst)
    return out


def _perf_source(name, today, settings):
    df = fetch_frame(
        "同花顺行业指数",
        lambda: industry_sources.fetch_industry_index(name, today - timedelta(days=365), today),
        settings=settings,
        retries=0,
    )
    fields = _perf_fields(df, today)
    if not fields:
        return None
    return guard.Source(
        id=0, kind="data", title=PERF_NAME, time=today.isoformat(),
        text=f"同花顺{name}行业指数的区间涨跌幅与近1年最大回撤", fields=fields,
    )


def _day_source(ctx, name, today):
    row = service.board_row(ctx, name)
    if not row:
        return None
    fields = {}
    for label, key, fmt in (
        ("涨跌幅", "pct", _pct), ("成交额", "amount_yi", _yi), ("净流入", "net_inflow_yi", _yi),
        ("上涨家数", "up", lambda v: str(int(float(v)))), ("下跌家数", "down", lambda v: str(int(float(v)))),
    ):
        v = _num(row.get(key))
        if v is not None:
            fields[label] = fmt(v)
    leader = str(row.get("leader") or "").strip()
    lp = _num(row.get("leader_pct"))
    if leader and lp is not None:
        fields["领涨股"] = f"{leader} {lp:+.2f}%"
    if not fields:
        return None
    return guard.Source(
        id=0, kind="data", title=DAY_NAME, time=today.isoformat(),
        text=f"同花顺行业板块表中{name}行业的当日行情", fields=fields,
    )


def _heat_source(name, today, settings):
    rows = service.recent_reports(settings)
    names = best_matches(name, {str(r.get("industry") or "") for r in rows})
    since = (today - timedelta(days=HEAT_DAYS)).isoformat()
    hit = [r for r in rows if str(r.get("industry") or "") in names and str(r.get("date") or "")[:10] >= since]
    orgs = {str(r.get("org") or "").strip() for r in hit} - {""}
    return guard.Source(
        id=0, kind="data", title=HEAT_NAME, time=today.isoformat(),
        text=f"近{HEAT_DAYS}天{name}行业研报的篇数与发布机构数",
        fields={"研报篇数": str(len(hit)), "发布机构数": str(len(orgs))},
    )


def market_sources(ctx, name: str, params: dict, *, today: date) -> tuple[list[guard.Source], list[str]]:
    sources: list[guard.Source] = []
    errors: list[str] = []
    include_market = bool(params.get("include_market"))
    include_heat = bool(params.get("include_report_heat"))
    if not (include_market or include_heat):
        return sources, errors
    with ctx.lock:
        settings = settings_store.get_all(ctx.conn)
    jobs = []
    if include_market:
        jobs.append((PERF_NAME, lambda: _perf_source(name, today, settings)))
        jobs.append((DAY_NAME, lambda: _day_source(ctx, name, today)))
    if include_heat:
        jobs.append((HEAT_NAME, lambda: _heat_source(name, today, settings)))
    for label, job in jobs:
        try:
            src = job()
        except Exception:  # noqa: BLE001
            # 只记数据名，不记异常内容（logsafe）；第 6 步展示「数据暂时取不到：<名>」
            src = None
        if src is None:
            errors.append(label)
        else:
            sources.append(src)
    return sources, errors
