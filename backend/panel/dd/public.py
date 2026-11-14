"""Public-fund facts for the due-diligence checkpoints (design 5.2, Q128/Q129/Q141).

Every number is computed here (never by the model) and handed over as a numbered
`guard.Source` whose `fields` carry plain numeric strings (percentages x100, 2 decimals).
Source ids stay 0; Task 5 numbers them. All network calls go through `refresh_block`
(called outside `ctx.lock`; the lock is only taken for the snapshot read).
"""

import json
import re
from dataclasses import dataclass, field
from datetime import date

from panel.ai import guard
from panel.archive import datasets
from panel.archive.metrics import _minus_months
from panel.archive.service import refresh_block
from panel.funds import metrics

BENCHMARKS = {"沪深300": "sh000300", "中证500": "sh000905", "中证1000": "sh000852", "中证全指": "sh000985"}
STYLE_INDICES = {"沪深300": "sh000300", "中证1000": "sh000852", "国证成长": "sz399370", "国证价值": "sz399371"}
PUBLIC_BENCHMARK = "沪深300"
PERSONNEL_YEARS = 3
CRASH_LIMIT = 5
NOTICE_LIMIT = 10

N_NAV, N_OVERVIEW, N_HOLD, N_IND = "净值", "基金概况", "持仓", "行业配置"
N_ANN, N_MGR, N_INDEX = "公告", "基金经理", "指数行情"

LEGAL_TEXT = "公募基金净值由基金管理人计算、托管人复核，按规定每个交易日公告"


@dataclass
class Facts:
    by_checkpoint: dict[str, list[guard.Source]] = field(default_factory=dict)
    errors: dict[str, list[str]] = field(default_factory=dict)
    series: list[dict] | None = None


def _pct(x: float) -> str:
    return f"{x * 100:.2f}"


def _num(x: float, nd: int = 2) -> str:
    return f"{x:.{nd}f}"


# ---- loading ------------------------------------------------------------------------


def _load(ctx, inst: dict, name: str, *, allow_empty: bool = False):
    """The block's data, or None when the dataset could not be had."""
    block = refresh_block(ctx, inst, name)
    if block.get("status") != "ok":
        return None
    data = block.get("data")
    if data is None or (not allow_empty and not data):
        return None
    return data


def index_series(ctx, symbol: str) -> tuple[list[dict] | None, str | None]:
    """Index closes as `[{"date","value"}]` via the `style_index` dataset (Q129)."""
    block = refresh_block(ctx, datasets.market_instrument(symbol), "style_index")
    data = block.get("data")
    if block.get("status") != "ok" or not data:
        return None, block.get("error") or "指数行情暂时取不到"
    out = [{"date": r["date"], "value": r["close"]} for r in data
           if isinstance(r, dict) and r.get("close") is not None]
    if not out:
        return None, "指数行情暂时取不到"
    return out, None


def _nav_series(rows: list[dict]) -> list[dict]:
    """One NAV basis for the whole series: accumulated NAV only when every row has a
    usable value, else unit NAV for all rows (mixing bases creates false returns)."""
    def ok(v):
        return v is not None and v == v

    use_acc = bool(rows) and all(ok(r.get("acc")) for r in rows)
    key = "acc" if use_acc else "unit"
    return [{"date": r["date"], "value": float(r[key])} for r in rows if ok(r.get(key))]


_AMOUNT = re.compile(r"([\d,]+(?:\.\d+)?)\s*(万亿|亿|万)?\s*元")
_CUTOFF = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日")


def _parse_net_assets(text) -> tuple[str, float] | None:
    """("YYYY-MM-DD", 亿元) from "12.34亿元（截止至：2026年09月30日）"."""
    if not isinstance(text, str):
        return None
    m, d = _AMOUNT.search(text), _CUTOFF.search(text)
    if not m or not d:
        return None
    try:
        value = float(m.group(1).replace(",", ""))
        day = date(int(d.group(1)), int(d.group(2)), int(d.group(3))).isoformat()
    except ValueError:
        return None
    value *= {"万亿": 10000.0, "亿": 1.0, "万": 0.0001, None: 1e-8}[m.group(2)]
    return day, value


def _overview_dict(data) -> dict:
    if isinstance(data, list):
        data = data[0] if data else {}
    return data if isinstance(data, dict) else {}


def scale_points(ctx, code: str, live_overview=None) -> list[dict]:
    """`[{"date","scale_yi"}]` from the fund's overview snapshots (Q128), deduped by the
    cut-off date in the text (first recorded wins); the live overview adds a point."""
    ctx.ensure_connection()
    with ctx.lock:
        rows = ctx.conn.execute(
            "SELECT payload_json FROM snapshots WHERE kind='fund' AND code=? AND dataset='overview'"
            " ORDER BY day", (code,)).fetchall()
    found: dict[str, float] = {}
    payloads = []
    for r in rows:
        try:
            payloads.append(json.loads(r[0]))
        except (TypeError, ValueError):
            continue
    if live_overview is not None:
        payloads.append(live_overview)
    for p in payloads:
        parsed = _parse_net_assets(_overview_dict(p).get("net_assets"))
        if parsed:
            found.setdefault(parsed[0], parsed[1])
    return [{"date": d, "scale_yi": v} for d, v in sorted(found.items())]


# ---- NAV based facts (shared with private funds) ------------------------------------


def nav_facts(series, bench, style: dict, *, scale_points: list[dict] | None = None,
              label: str = "") -> dict[str, list[guard.Source]]:
    out: dict[str, list[guard.Source]] = {}
    pts = metrics._pts(series)
    if len(pts) < 2:
        return out
    prefix = f"{label}：" if label else ""
    asof = pts[-1][0].isoformat()

    def add(cid, title, text, fields, time=asof):
        out.setdefault(cid, []).append(
            guard.Source(id=0, kind="data", title=prefix + title, time=time, text=text, fields=fields))

    last = pts[-1][0]
    recent = [{"date": d, "value": v} for d, v in pts if d >= _minus_months(last, 60)]
    dd = metrics.drawdown_recovery(recent)
    if dd["max_dd"] is not None:
        fields = {"最大回撤(%)": _pct(dd["max_dd"])}
        if dd["recover_days"] is not None:
            fields["修复天数"] = str(dd["recover_days"])
            tail = f"，{dd['recover_date']}回到高点，自谷底起到回到高点的天数见修复天数"
        elif dd["max_dd"] < 0:
            tail = "，截至最新净值尚未回到高点"
        else:
            tail = ""
        add("3-3", "近5年最大回撤及修复天数",
            f"近 5 年净值最大回撤及修复天数；高点 {dd['peak_date']}，谷底 {dd['trough_date']}{tail}。",
            fields)
    if bench:
        crashes = metrics.crash_periods(bench)
        perf = metrics.period_performance(series, crashes, bench)
        for c, p in list(zip(crashes, perf))[-CRASH_LIMIT:]:
            fields = {}
            if p["fund_ret"] is not None:
                fields["产品区间收益(%)"] = _pct(p["fund_ret"])
            if p["bench_ret"] is not None:
                fields["基准区间收益(%)"] = _pct(p["bench_ret"])
            end = f"，{c['end']}回到高点" if c["end"] else "，至今未回到高点"
            add("3-3", f"基准大跌区间 {c['start']} 至 {c['trough']}",
                f"基准指数自 {c['start']} 高点跌至 {c['trough']} 谷底{end}；"
                "产品与基准在高点到谷底的区间收益。", fields, c["trough"])
        if not crashes:
            add("3-3", "近5年基准大跌区间",
                "近 5 年基准指数没有出现从高点回落超过 10% 的区间。", {"大跌区间数": "0"})
        yearly = metrics.yearly_excess(series, bench)
        if yearly:
            fields = {}
            for r in yearly:
                fields[f"{r['year']}年产品收益(%)"] = _pct(r["fund"])
                fields[f"{r['year']}年基准收益(%)"] = _pct(r["bench"])
                fields[f"{r['year']}年超额(%)"] = _pct(r["excess"])
            fields["超额为正的年数"] = str(sum(r["excess"] > 0 for r in yearly))
            fields["统计年数"] = str(len(yearly))
            add("4-3", "分年度收益与超额",
                "产品与基准的自然年度收益及超额；首个年度从首个净值起算。", fields)
        if scale_points:
            seg = metrics.excess_by_scale(series, bench, scale_points)
            if seg:
                add("2-3", "按规模分段的年化超额",
                    "按基金规模三等分（小、中、大）统计的相对基准日度超额，年化。",
                    {f"{s['segment']}年化超额(%)": _pct(s["excess_ann"]) for s in seg})
    if style:
        reg = metrics.style_exposure(series, style)
        if reg:
            betas = {f"对{n}的暴露(β)": _num(b) for n, b in reg["betas"].items()}
            names = "、".join(reg["betas"])
            add("2-2", "风格暴露回归",
                f"近 3 年周度收益对 {names} 周度收益的回归结果。",
                {**betas, "年化截距(%)": _pct(reg["alpha_ann"]),
                 "拟合优度R²": _num(reg["r2"]), "样本周数": str(reg["weeks"])})
            add("4-2", "收益来源拆分（指数与风格回归）",
                f"产品周度收益中可由 {names} 解释的部分与无法解释的残差。",
                {"可由指数与风格解释的占比(%)": _pct(reg["r2"]),
                 "无法解释的残差占比(%)": _pct(1 - reg["r2"]),
                 "年化截距(%)": _pct(reg["alpha_ann"]), **betas, "样本周数": str(reg["weeks"])})
    return out


# ---- other checkpoint facts ---------------------------------------------------------


def _manager_sources(rows: list[dict], code: str):
    """Current managers of the fund with every fund each runs (Q141, as api/archive._managers)."""
    funds: dict[tuple, list[dict]] = {}
    for r in rows:
        funds.setdefault((r.get("name"), r.get("company")), []).append(r)
    out, seen = [], set()
    for r in rows:
        who = (r.get("name"), r.get("company"))
        if str(r.get("fund_code")) != code or who in seen:
            continue
        seen.add(who)
        out.append((r, funds[who]))
    return out


def _fund_names(group: list[dict]) -> str:
    return "、".join(f"{g.get('fund_name')}（{g.get('fund_code')}）" for g in group[:20])


def _amount_yi(text) -> float | None:
    """亿元 value of an amount string such as "100亿元" / "5000万元"."""
    m = _AMOUNT.search(text) if isinstance(text, str) else None
    if not m:
        return None
    try:
        value = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    return value * {"万亿": 10000.0, "亿": 1.0, "万": 0.0001, None: 1e-8}[m.group(2)]


def _manager_facts(rows, code: str, overview=None) -> tuple[list[guard.Source], list[guard.Source]]:
    s11, s14 = [], []
    fund = _parse_net_assets(_overview_dict(overview).get("net_assets"))
    for r, group in _manager_sources(rows, code):
        n = len(group)
        who = f"{r.get('name')}（{r.get('company')}）"
        s11.append(guard.Source(
            id=0, kind="data", title=f"现任基金经理 {r.get('name')}", time=None,
            text=(f"{who}，累计从业时间 {r.get('tenure')}，现任基金总规模 {r.get('aum')}，"
                  f"现任基金最佳回报 {r.get('best_return')}；现任基金：{_fund_names(group)}。"),
            fields={"现任管理产品数": str(n)}))
        fields = {"同时管理产品数": str(n)}
        text = f"{who}同时管理的产品数量，现任基金总规模 {r.get('aum')}。"
        total = _amount_yi(r.get("aum"))
        if fund and total and total > 0:
            fields["本基金占其管理总规模(%)"] = _num(fund[1] / total * 100)
            text += (f"本基金净资产规模 {fund[1]:.2f} 亿元（截止 {fund[0]}），"
                     f"经理现任基金总规模 {total:.2f} 亿元（经理表当前值，无截止日期）。")
        s14.append(guard.Source(
            id=0, kind="data", title=f"基金经理 {r.get('name')} 的管理产品数与规模占比", time=None,
            text=text, fields=fields))
    return s11, s14


def _personnel_sources(rows: list[dict], today: date) -> list[guard.Source]:
    cutoff = _minus_months(today, PERSONNEL_YEARS * 12)
    picked = []
    for r in rows:
        if "人事" not in str(r.get("category") or "") or not r.get("date"):
            continue
        d = metrics._d(r["date"])
        if cutoff <= d <= today:
            picked.append((d, str(r.get("title") or "")))
    picked.sort(reverse=True)
    out = [guard.Source(
        id=0, kind="data", title="近3年基金人事公告数量", time=today.isoformat(),
        text=f"近 3 年（{cutoff.isoformat()} 起）基金人事公告数量。",
        fields={"近3年人事公告数": str(len(picked))})]
    for d, title in picked[:NOTICE_LIMIT]:
        out.append(guard.Source(id=0, kind="data", title=title, time=d.isoformat(), text=title))
    return out


def _holdings_source(rows: list[dict]) -> guard.Source | None:
    rows = [r for r in rows if r.get("weight_pct") is not None]
    if not rows:
        return None
    quarter = max(str(r.get("quarter") or "") for r in rows)
    cur = sorted((r for r in rows if str(r.get("quarter") or "") == quarter),
                 key=lambda r: -float(r["weight_pct"]))
    top10 = cur[:10]
    names = "、".join(f"{r.get('stock_name')} {float(r['weight_pct']):.2f}%" for r in top10[:5])
    return guard.Source(
        id=0, kind="data", title="前十大持仓集中度", time=quarter or None,
        text=f"{quarter} 报告期前十大持仓的合计占净值比例；前五大：{names}。",
        fields={"前十大持仓合计占比(%)": _num(sum(float(r["weight_pct"]) for r in top10)),
                "第一大持仓占比(%)": _num(float(cur[0]["weight_pct"])),
                "报告期披露持仓数": str(len(cur))})


def _industry_source(rows: list[dict]) -> guard.Source | None:
    rows = [r for r in rows if r.get("weight_pct") is not None]
    if not rows:
        return None
    rows = sorted(rows, key=lambda r: -float(r["weight_pct"]))
    asof = max(str(r.get("as_of") or "") for r in rows) or None
    names = "、".join(f"{r.get('industry')} {float(r['weight_pct']):.2f}%" for r in rows[:3])
    return guard.Source(
        id=0, kind="data", title="行业配置集中度", time=asof,
        text=f"最近一期行业配置占净值比例；前三大行业：{names}。",
        fields={"前三大行业合计占比(%)": _num(sum(float(r["weight_pct"]) for r in rows[:3])),
                "第一大行业占比(%)": _num(float(rows[0]["weight_pct"])),
                "披露行业数": str(len(rows))})


# ---- entry --------------------------------------------------------------------------


def gather_public(ctx, instrument: dict, template: dict, *, today: date) -> Facts:
    code = instrument["code"]
    inc_notices = template.get("include_personnel_notices", True)
    inc_holdings = template.get("include_holdings", True)
    facts = Facts()
    by = facts.by_checkpoint
    failed: set[str] = set()

    nav = _load(ctx, instrument, "nav")
    overview = _load(ctx, instrument, "overview")
    managers = _load(ctx, datasets.market_instrument(""), "managers")
    holdings = industry = notices = None
    if inc_holdings:
        holdings = _load(ctx, instrument, "holdings", allow_empty=True)
        industry = _load(ctx, instrument, "industry", allow_empty=True)
    if inc_notices:
        notices = _load(ctx, instrument, "announcements", allow_empty=True)

    index: dict[str, list[dict] | None] = {}
    for name, symbol in STYLE_INDICES.items():
        index[name] = index_series(ctx, symbol)[0]
    bench = index.get(PUBLIC_BENCHMARK)
    style = {n: s for n, s in index.items() if s}
    style_ok = len(style) == len(STYLE_INDICES)

    for ok, name in ((nav, N_NAV), (overview, N_OVERVIEW), (managers, N_MGR)):
        if ok is None:
            failed.add(name)
    if inc_holdings:
        if holdings is None:
            failed.add(N_HOLD)
        if industry is None:
            failed.add(N_IND)
    if inc_notices and notices is None:
        failed.add(N_ANN)

    def need(cid: str, *names: str) -> None:
        bad = [n for n in names if n in failed]
        if bad:
            facts.errors[cid] = bad

    series = _nav_series(nav) if nav else None
    facts.series = series or None

    # 1-1 / 1-4
    need("1-1", N_MGR)
    need("1-4", N_MGR)
    if managers is not None:
        s11, s14 = _manager_facts(managers, code, overview)
        if s11:
            by["1-1"], by["1-4"] = s11, s14
    # 1-2
    if inc_notices:
        need("1-2", N_ANN)
        if notices is not None:
            by["1-2"] = _personnel_sources(notices, today)
    # 2-1
    if inc_holdings:
        need("2-1", N_HOLD, N_IND)
        found = [s for s in (_holdings_source(holdings) if holdings is not None else None,
                             _industry_source(industry) if industry is not None else None) if s]
        if found:
            by["2-1"] = found
    # NAV based checkpoints
    bench_name = [N_INDEX] if bench is None else []
    style_name = [N_INDEX] if not style_ok else []
    nav_name = [N_NAV] if series is None else []
    for cid, extra in (("2-2", style_name), ("4-2", style_name),
                       ("2-3", bench_name), ("3-3", bench_name), ("4-3", bench_name)):
        bad = nav_name + extra
        if bad:
            facts.errors[cid] = bad
    if series:
        sp = scale_points(ctx, code, overview) if overview is not None else scale_points(ctx, code)
        computed = nav_facts(series, bench, style if style_ok else {}, scale_points=sp)
        for cid, srcs in computed.items():
            if cid not in facts.errors:
                by[cid] = srcs
            elif cid == "3-3" and N_NAV not in facts.errors[cid]:
                # benchmark missing: the drawdown only needs NAV, keep it
                dd_only = [x for x in srcs if "最大回撤(%)" in (x.fields or {})]
                if dd_only:
                    by[cid] = dd_only
    # 5-1
    need("5-1", N_OVERVIEW)
    if overview is not None:
        custodian = _overview_dict(overview).get("custodian")
        if custodian:
            by["5-1"] = [guard.Source(id=0, kind="data", title="基金托管人", time=None,
                                      text=f"基金托管人：{custodian}。")]
    # fixed statutory-disclosure sources
    for cid in ("4-1", "5-3"):
        by.setdefault(cid, []).append(guard.Source(
            id=0, kind="data", title="公募基金法定披露", time=None, text=LEGAL_TEXT))
    return facts
