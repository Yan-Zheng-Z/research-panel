"""组合估值：由流水和本地缓存的价格历史反算每日市值曲线、汇总指标和配置占比。

纯计算，不联网；调用方负责持有 ctx.lock（函数只收 conn）。
"""

from bisect import bisect_right
from datetime import date

from panel.archive import datasets, metrics
from panel.data import store
from panel.market import calendar as cal
from panel.ledger import repo as ledger_repo
from panel.ledger.positions import Tx, compute_position

_KIND_LABELS = {"stock": "股票", "etf": "ETF", "fund": "基金"}


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _day(v) -> str:
    return str(v)[:10]


def _priced(conn, inst: dict) -> tuple[list[tuple[str, float]], str | None]:
    """(升序的 (日期, 收盘价或单位净值), 数据集)；缺缓存返回 ([], None)。
    kline 是前复权价；nav 用单位净值（分红除权会让它下跌）。"""
    kind, code = inst["kind"], inst["code"]
    datasets_for = ("nav",) if kind == "fund" else ("kline", "nav")
    for ds, col in (("kline", "close"), ("nav", "unit")):
        if ds not in datasets_for:
            continue
        block = store.get_block(conn, kind, code, ds)
        rows = block.data if block and isinstance(block.data, list) else []
        out = {}
        for r in rows:
            if not isinstance(r, dict) or not r.get("date"):
                continue
            p = _num(r.get(col))
            if p is not None:
                out[_day(r["date"])] = p
        if out:
            return sorted(out.items()), ds
    return [], None


def _history(conn, inst: dict) -> list[tuple[str, float]]:
    """升序的 (日期, 收盘价或单位净值)；缺缓存返回空。"""
    return _priced(conn, inst)[0]


def _eff_date(row: dict) -> date | None:
    d = row.get("trade_date") or (row.get("created_at") or "")[:10]
    try:
        return date.fromisoformat(d[:10])
    except ValueError:
        return None


def _pair_steps(conn, instrument_id: int, account_id: int, today: date, adjusted: bool = False):
    """[(生效日期, 持仓数量, 剩余成本)]：每个流水日期之后的状态。
    adjusted=True（前复权价估值）时，数量换算成最新拆分之后的份数：乘以之后各次 SPLIT 的比例，
    这样拆分前的日子用前复权价估值也不会跳变。"""
    rows = ledger_repo.list_tx(conn, instrument_id, account_id)
    txs = []
    for r in rows:
        d = _eff_date(r)
        if d is None or d > today:
            continue
        t = ledger_repo._row_to_tx(r)
        txs.append(Tx(**{**t.__dict__, "trade_date": d}))
    splits = [(t.trade_date, float(t.ratio)) for t in txs if t.type == "SPLIT" and t.ratio]
    steps = []
    for d in sorted({t.trade_date for t in txs}):
        pos = compute_position([t for t in txs if t.trade_date <= d])
        qty = float(pos.quantity)
        if adjusted:
            for sd, ratio in splits:
                if sd > d:
                    qty *= ratio
        steps.append((d.isoformat(), qty, float(pos.avg_total)))
    return steps


def _today_move(conn, inst: dict, today: date):
    """(现价, 今日每份涨跌额, 价格类别)；无今日数据时涨跌额为 None。"""
    kind, code = inst["kind"], inst["code"]
    iso = today.isoformat()
    if kind != "fund":
        blk = store.get_block(conn, kind, code, "quote")
        d = blk.data if blk and isinstance(blk.data, dict) else None
        price = _num(d.get("price")) if d else None
        if price is not None:
            change = _num(d.get("change"))
            if change is None and _num(d.get("prev_close")) is not None:
                change = price - _num(d.get("prev_close"))
            t = str(d.get("time") or "")
            if t[:8].isdigit():  # 腾讯行情的紧凑格式 20261030112925
                if t[:8] != iso.replace("-", ""):
                    change = None  # 旧行情不算今日盈亏
            elif t[:4].isdigit() and t[:10] != iso:
                change = None
            return price, change, "quote"
        return None, None, None
    est = store.get_block(conn, kind, code, "estimate")
    ed = est.data if est and isinstance(est.data, dict) else None
    if ed and _num(ed.get("estimate")) is not None and _day(ed.get("as_of") or "") == iso:
        e, pct = _num(ed["estimate"]), _num(ed.get("estimate_pct"))
        change = e - e / (1 + pct / 100) if pct is not None else None
        return e, change, "estimate"
    nav = _history(conn, inst)
    if nav:
        d, unit = nav[-1]
        change = None
        if d == iso:
            nb = store.get_block(conn, kind, code, "nav")
            for r in nb.data if nb and isinstance(nb.data, list) else []:
                if isinstance(r, dict) and _day(r.get("date") or "") == d:
                    pct = _num(r.get("daily_pct"))
                    if pct is not None:
                        change = unit - unit / (1 + pct / 100)
        return unit, change, "nav"
    return None, None, None


def current_values(conn, today: date) -> list[dict]:
    """每个持仓（数量>0）的当前市值。today_change 为今日每份涨跌额（无今日数据为 None），
    cost 为剩余持仓成本，price_kind 为 quote / nav / estimate / cost。"""
    out = []
    for row in ledger_repo.positions(conn):
        qty = float(row.position.quantity)
        if qty <= 0:
            continue
        price, change, kind = _today_move(conn, row.instrument, today)
        if price is None:
            hist = _history(conn, row.instrument)
            if hist:
                price, kind = hist[-1][1], "nav" if row.instrument["kind"] == "fund" else "quote"
        if price is None:
            value, kind = float(row.position.avg_total), "cost"
        else:
            value = qty * price
        out.append(
            {
                "instrument": row.instrument,
                "account": row.account,
                "quantity": qty,
                "value": value,
                "price_kind": kind,
                "today_change": change,
                "cost": float(row.position.avg_total),
            }
        )
    return out


def _flows(conn, today: date, nav_priced: frozenset[int] = frozenset()) -> dict[str, float]:
    """按生效日期汇总的外部资金进出：买入（含费用）为正，卖出（扣费用）为负。
    按单位净值估值的品种，现金分红也算流出（钱离开了持仓，单位净值同时除权下跌）；
    前复权价已经把分红并进价格，所以 kline 估值的品种不算。"""
    out: dict[str, float] = {}
    for r in ledger_repo.list_tx(conn):
        d = _eff_date(r)
        if d is None or d > today:
            continue
        t = ledger_repo._row_to_tx(r)
        if t.type in ("INITIAL", "BUY"):
            f = t.quantity * t.price + (t.fee if t.type == "BUY" else 0)
        elif t.type == "SELL":
            f = -(t.quantity * t.price - t.fee)
        elif t.type == "DIVIDEND_CASH" and r["instrument_id"] in nav_priced:
            f = -t.amount
        else:
            continue
        out[d.isoformat()] = out.get(d.isoformat(), 0.0) + float(f)
    return out


def _step(index: float, prev_value: float | None, value: float, flow: float) -> float:
    """时间加权指数走一天：剔除当天资金进出；清仓后重新买入的那天按买入金额算收益。"""
    if prev_value is not None and prev_value > 0:
        return index * (value - flow) / prev_value
    if flow > 0 and value > 0:
        return index * value / flow
    return index


def _live_value(conn, today: date, cur: list[dict] | None, curve_ds: dict) -> tuple[float, float] | None:
    """(市值, 成本) of today's live point, each holding priced the way the curve prices it:
    no price history → cost; kline → quote; fund NAV → estimate / NAV. None when nothing is
    live today, or a holding's live price would not match its curve pricing (ETF on NAV)."""
    if cur is None:
        cur = current_values(conn, today)
    value = cost = 0.0
    live = False
    for c in cur:
        inst = c["instrument"]
        ds = curve_ds.get(inst["id"])
        cost += c["cost"]
        if ds is None:
            value += c["cost"]  # the curve has no prices for it: valued at cost
            continue
        if ds == "nav" and inst["kind"] != "fund" and c["price_kind"] == "quote" and c["today_change"] is not None:
            return None  # market quote vs NAV curve: a fake jump, so no live point
        value += c["value"]
        if c["today_change"] is not None and c["price_kind"] in ("quote", "estimate"):
            live = True
    return (value, cost) if live else None


def daily_series(conn, today: date, cur: list[dict] | None = None, include_live: bool = False) -> dict:
    """points 的 value/cost/pnl 是市值口径；index 是剔除资金进出的时间加权指数（起点 1.0）。
    start 是 date；benchmark 的 value 与 index 同口径。只用真实收盘 / 净值数据。
    include_live=True（只给界面显示）时，今天是交易日、缓存之后已有实时价，末尾追加今天的点
    （live=True）；提醒和周报 / 月报不用它。cur 可传入已算好的 current_values。"""
    pairs = []  # (instrument, steps, step dates, history, history dates)
    nav_priced: set[int] = set()
    curve_ds: dict[int, str | None] = {}  # how the curve prices each instrument
    for row in ledger_repo.positions(conn):
        hist, ds = _priced(conn, row.instrument)
        curve_ds[row.instrument["id"]] = ds
        steps = _pair_steps(conn, row.instrument["id"], row.account["id"], today, adjusted=ds == "kline")
        if steps:
            if ds == "nav":
                nav_priced.add(row.instrument["id"])
            pairs.append((row.instrument, steps, [s[0] for s in steps], hist, [h[0] for h in hist]))
    if not pairs:
        return {"points": [], "benchmark": [], "missing": [], "start": None}
    start = min(p[1][0][0] for p in pairs)
    days = sorted({d for p in pairs for d in p[4] if start <= d <= today.isoformat()})
    if not days:
        days = [start]
    missing: list[str] = []
    points = []
    flows = _flows(conn, today, frozenset(nav_priced))
    flow_items = sorted(flows.items())
    fi = 0
    while fi < len(flow_items) and flow_items[fi][0] <= days[0]:
        fi += 1  # flows up to the first day are part of the starting value
    prev_value = None
    index = 1.0
    for day in days:
        value = cost = 0.0
        for inst, steps, step_dates, hist, hist_dates in pairs:
            i = bisect_right(step_dates, day)
            if not i:
                continue
            _, qty, remaining = steps[i - 1]
            if qty <= 0:
                continue
            j = bisect_right(hist_dates, day)
            if not j:
                if inst["name"] not in missing:
                    missing.append(inst["name"])
                value += remaining
            else:
                value += qty * hist[j - 1][1]
            cost += remaining
        if prev_value is not None:
            f = 0.0
            while fi < len(flow_items) and flow_items[fi][0] <= day:
                f += flow_items[fi][1]
                fi += 1
            index = _step(index, prev_value, value, f)
        prev_value = value
        points.append(
            {
                "date": day,
                "value": round(value, 2),
                "cost": round(cost, 2),
                "pnl": round(value - cost, 2),
                "index": index,
            }
        )
    # 只供界面显示：缓存只到上一个交易日、今天（交易日）已有实时行情 / 估值时，补一个今天的点
    iso = today.isoformat()
    if include_live and points and iso > points[-1]["date"] and cal.load_calendar(conn).is_trading_day(today):
        live = _live_value(conn, today, cur, curve_ds)
        if live is not None:
            value, cost = live
            f = sum(v for d, v in flow_items[fi:] if d <= iso)
            index = _step(index, prev_value, value, f)
            points.append(
                {"date": iso, "value": round(value, 2), "cost": round(cost, 2),
                 "pnl": round(value - cost, 2), "index": index, "live": True}
            )
    for p in points:
        p["index"] = round(p["index"], 6)
    return {
        "points": points,
        "benchmark": _benchmark(conn, points),
        "missing": missing,
        "start": date.fromisoformat(start),
    }


def _benchmark(conn, points: list[dict]) -> list[dict]:
    blk = store.get_block(conn, "market", datasets.INDEX_CODE, "index_kline")
    rows = blk.data if blk and isinstance(blk.data, list) else []
    hist = sorted(
        {_day(r["date"]): _num(r.get("close")) for r in rows if isinstance(r, dict) and r.get("date")}.items()
    )
    hist = [(d, c) for d, c in hist if c]
    if not hist or not points:
        return []
    hist_dates = [h[0] for h in hist]
    aligned = []
    for p in points:
        i = bisect_right(hist_dates, p["date"])
        aligned.append((p["date"], hist[i - 1][1] if i else None))
    aligned = [(d, c) for d, c in aligned if c is not None]
    if not aligned:
        return []
    by_date = {p["date"]: p["index"] for p in points}
    scale = by_date[aligned[0][0]] / aligned[0][1]
    return [{"date": d, "value": round(c * scale, 6)} for d, c in aligned]


def summary(conn, today: date, cur: list[dict] | None = None, series: dict | None = None) -> dict:
    """pct 类字段（today_pct / total_pct / max_drawdown）都是小数（0.05 = 5%）。
    max_drawdown 基于剔除资金进出的时间加权指数。cur / series 可传入已算好的结果。"""
    if cur is None:
        cur = current_values(conn, today)
    total = sum(c["value"] for c in cur)
    cost = sum(c["cost"] for c in cur)
    today_pnl = base = 0.0
    for c in cur:
        if c["today_change"] is None or c["price_kind"] == "cost":
            continue
        today_pnl += c["quantity"] * c["today_change"]
        base += c["value"] - c["quantity"] * c["today_change"]
    points = (series if series is not None else daily_series(conn, today, cur, include_live=True))["points"]
    return {
        "total_value": round(total, 2),
        "today_pnl": round(today_pnl, 2),
        "today_pct": round(today_pnl / base, 4) if base else None,
        "total_pnl": round(total - cost, 2),
        "total_pct": round((total - cost) / cost, 4) if cost else None,
        "max_drawdown": metrics.max_drawdown([p["index"] for p in points]),
        "as_of": today.isoformat(),
    }


def _group(items: list[tuple[str, float]], total: float) -> list[dict]:
    agg: dict[str, float] = {}
    for name, v in items:
        agg[name] = agg.get(name, 0.0) + v
    rows = [
        {"name": n, "value": round(v, 2), "pct": round(v / total, 4) if total else 0.0}
        for n, v in agg.items()
    ]
    return sorted(rows, key=lambda r: -r["value"])


def allocation(conn, today: date, cur: list[dict] | None = None) -> dict:
    if cur is None:
        cur = current_values(conn, today)
    total = sum(c["value"] for c in cur)
    return {
        "by_kind": _group([(_KIND_LABELS.get(c["instrument"]["kind"], c["instrument"]["kind"]), c["value"]) for c in cur], total),
        "by_account": _group([(c["account"]["name"], c["value"]) for c in cur], total),
    }
