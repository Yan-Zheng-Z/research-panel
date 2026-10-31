"""Derived metrics. Pure functions over JSON-ish rows (list[dict]); None = missing.

Conventions (shown to the user by the frontend): daily series, 250 trading days per
year, risk-free rate 1.5 %.
"""

import math
from datetime import date, timedelta
from typing import Any

TRADING_DAYS = 250
RISK_FREE = 0.015
SHARPE_MIN_POINTS = 20
START_TOLERANCE = timedelta(days=7)  # ruling P6

Row = dict[str, Any]


def _clean(values) -> list[float]:
    return [float(v) for v in values if v is not None and not _isnan(v)]


def _isnan(v) -> bool:
    return isinstance(v, float) and math.isnan(v)


def _minus_months(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    m += 1
    # clamp the day to the end of the target month
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    last = (nxt - timedelta(days=1)).day
    return date(y, m, min(d.day, last))


_LOOKBACK_MONTHS = {"1m": 1, "3m": 3, "1y": 12, "3y": 36}


def returns(series: list[Row], as_of: date) -> dict[str, float | None]:
    """`series`: [{"date": "YYYY-MM-DD", "value": float}] ascending or not.

    End = last observation on or before `as_of`. Start for each window = first
    observation on/after `as_of` minus the window, accepted only within 7 calendar days
    of that target (P6). `since_inception` starts at the first observation.
    """
    out: dict[str, float | None] = {k: None for k in (*_LOOKBACK_MONTHS, "since_inception")}
    pts = sorted(
        (date.fromisoformat(r["date"]), float(r["value"]))
        for r in series
        if r.get("value") is not None and not _isnan(r["value"]) and r.get("date")
    )
    pts = [p for p in pts if p[0] <= as_of]
    if len(pts) < 2:
        return out
    end_d, end_v = pts[-1]

    def ret(start: tuple[date, float]) -> float | None:
        if start[0] >= end_d or start[1] == 0:
            return None
        return end_v / start[1] - 1

    for key, months in _LOOKBACK_MONTHS.items():
        target = _minus_months(as_of, months)
        start = next((p for p in pts if p[0] >= target), None)
        if start is not None and start[0] - target <= START_TOLERANCE:
            out[key] = ret(start)
    out["since_inception"] = ret(pts[0])
    return out


def max_drawdown(values) -> float | None:
    """Most negative peak-to-trough change, e.g. -0.25; None if fewer than 2 points."""
    vals = _clean(values)
    if len(vals) < 2:
        return None
    peak, worst = vals[0], 0.0
    for v in vals:
        peak = max(peak, v)
        if peak > 0:
            worst = min(worst, v / peak - 1)
    return worst


def _daily_returns(vals: list[float]) -> list[float]:
    return [b / a - 1 for a, b in zip(vals, vals[1:]) if a != 0]


def _stdev(xs: list[float]) -> float:
    mean = sum(xs) / len(xs)
    return math.sqrt(sum((x - mean) ** 2 for x in xs) / (len(xs) - 1))


def annual_volatility(values) -> float | None:
    """Sample std of daily returns x sqrt(250); None with fewer than 3 points."""
    rets = _daily_returns(_clean(values))
    if len(rets) < 2:
        return None
    return _stdev(rets) * math.sqrt(TRADING_DAYS)


def sharpe(values) -> float | None:
    """(annualised mean daily return - 1.5 %) / annualised volatility.

    None with fewer than 20 points or zero volatility.
    """
    vals = _clean(values)
    if len(vals) < SHARPE_MIN_POINTS:
        return None
    rets = _daily_returns(vals)
    vol = annual_volatility(vals)
    if not rets or not vol:
        return None
    return (sum(rets) / len(rets) * TRADING_DAYS - RISK_FREE) / vol


def _sum(values) -> float | None:
    vals = _clean(values)
    return sum(vals) if vals else None


def _ext(fn, values):
    vals = _clean(values)
    return fn(vals) if vals else None


def _period_key(d: str, period: str) -> tuple[int, int]:
    dt = date.fromisoformat(d)
    if period == "week":
        iso = dt.isocalendar()
        return iso[0], iso[1]
    return dt.year, dt.month


def macd(
    rows: list[Row], fast: int = 12, slow: int = 26, signal: int = 9
) -> list[Row]:
    """Append `dif`, `dea`, `macd` (4 decimals) computed on the whole series.

    The first EMA is the first close, `DIF = EMA_fast - EMA_slow`, the first DEA is
    the first DIF, and the bar is `2 * (DIF - DEA)` (Chinese charting convention).
    Rows with a blank close get None and are skipped by the EMA recursion.
    """
    out = [dict(r) for r in rows]
    a_fast, a_slow, a_signal = 2 / (fast + 1), 2 / (slow + 1), 2 / (signal + 1)
    ema_fast = ema_slow = dea = None
    for row in out:
        raw = row.get("close")
        try:
            close = None if raw is None or _isnan(raw) else float(raw)
        except (TypeError, ValueError):
            close = None
        if close is None:
            row.update(dif=None, dea=None, macd=None)
            continue
        if ema_fast is None:
            ema_fast = ema_slow = close
        else:
            ema_fast += a_fast * (close - ema_fast)
            ema_slow += a_slow * (close - ema_slow)
        dif = ema_fast - ema_slow
        dea = dif if dea is None else dea + a_signal * (dif - dea)
        row.update(
            dif=round(dif, 4), dea=round(dea, 4), macd=round(2 * (dif - dea), 4)
        )
    return out


def resample(kline: list[Row], period: str) -> list[Row]:
    """Daily kline -> "week" | "month" bars ("day" returns the input).

    open = first open, close = last close, high/low = extremes, volume/amount summed
    (None treated as missing; all missing -> None), date = last trading day in the period.
    """
    if period == "day":
        return kline
    if period not in ("week", "month"):
        raise ValueError(f"unknown period: {period}")
    groups: dict[tuple[int, int], list[Row]] = {}
    for row in sorted(kline, key=lambda r: r["date"]):
        groups.setdefault(_period_key(row["date"], period), []).append(row)
    out = []
    for rows in groups.values():
        out.append(
            {
                "date": rows[-1]["date"],
                "open": rows[0].get("open"),
                "high": _ext(max, (r.get("high") for r in rows)),
                "low": _ext(min, (r.get("low") for r in rows)),
                "close": rows[-1].get("close"),
                "volume": _sum(r.get("volume") for r in rows),
                "amount": _sum(r.get("amount") for r in rows),
            }
        )
    return out


def etf_premium(kline: list[Row], nav: list[Row]) -> Row | None:
    """Premium of close over unit NAV on the latest date both exist.

    `premium_pct` is a percentage number (ruling P7): 0.2439 means +0.2439 %.
    """
    closes = {r["date"]: r.get("close") for r in kline if r.get("close") is not None}
    units = {r["date"]: r.get("unit") for r in nav if r.get("unit")}
    common = sorted(set(closes) & set(units))
    if not common:
        return None
    d = common[-1]
    close, unit = float(closes[d]), float(units[d])
    return {"date": d, "close": close, "nav": unit, "premium_pct": (close / unit - 1) * 100}


_COMMON = "常用指标"
_REVENUE, _NET_PROFIT = "营业总收入", "归母净利润"
_LATEST = {"roe": "净资产收益率(ROE)", "gross_margin": "毛利率", "debt_ratio": "资产负债率"}


def financial_summary(rows: list[Row], years: int = 5) -> Row:
    """Annual revenue / net profit for the last `years` year-ends (ascending) and the
    latest period's ROE, gross margin and debt ratio. Only `category == "常用指标"`."""
    table: dict[str, dict[str, float]] = {}
    for r in rows:
        if r.get("category") != _COMMON or r.get("value") is None:
            continue
        table.setdefault(r["period"], {})[r["indicator"]] = r["value"]
    if not table:
        return {"annual": [], "latest": None}
    year_ends = sorted(p for p in table if p.endswith("-12-31"))[-years:]
    annual = [
        {
            "year": int(p[:4]),
            "revenue": table[p].get(_REVENUE),
            "net_profit": table[p].get(_NET_PROFIT),
        }
        for p in year_ends
    ]
    period = max(table)
    latest = {"period": period, **{k: table[period].get(v) for k, v in _LATEST.items()}}
    return {"annual": annual, "latest": latest}
