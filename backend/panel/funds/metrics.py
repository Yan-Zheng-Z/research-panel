"""Fund metrics shared by screening and due-diligence reports.

Pure functions over `[{"date": "YYYY-MM-DD" | date, "value": float}]` (any order,
None values skipped). Returns are fractions (0.1 = 10 %), dates ISO strings.
"""

from bisect import bisect_right
from datetime import date, datetime

import numpy as np

from panel.archive.metrics import TRADING_DAYS, _minus_months

STYLE_MIN_WEEKS = 26
STYLE_WEEKS_PER_YEAR = 52
STYLE_YEARS = 3
MAX_WEEK_GAP_DAYS = 10
START_TOLERANCE_DAYS = 7
SCALE_MIN_DAYS = 20
SCALE_NAMES = ("小规模", "中规模", "大规模")


def _d(x) -> date:
    """Plain ``date`` (datetime / pandas Timestamp lose their time part)."""
    if isinstance(x, datetime):
        return x.date()
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


def _pts(series) -> list[tuple[date, float]]:
    out = {}
    for r in series or []:
        v = r.get("value")
        if v is None or r.get("date") is None or v != v:
            continue
        out[_d(r["date"])] = float(v)
    return sorted(out.items())


def _at_or_before(pts, d: date):
    i = bisect_right([p[0] for p in pts], d)
    return pts[i - 1] if i else None


def drawdown_recovery(series) -> dict:
    """Worst peak-to-trough fall and how long recovery to that peak took.

    `recover_days` = calendar days from the trough to the first day back at the
    peak value; both recover fields are None while still under water.
    """
    pts = _pts(series)
    out = {"max_dd": None, "peak_date": None, "trough_date": None,
           "recover_date": None, "recover_days": None}
    if len(pts) < 2:
        return out
    peak_d, peak_v = pts[0]
    worst, w_peak, w_trough = 0.0, pts[0], pts[0]
    for d, v in pts:
        if v > peak_v:
            peak_d, peak_v = d, v
        dd = v / peak_v - 1 if peak_v > 0 else 0.0
        if dd < worst:
            worst, w_peak, w_trough = dd, (peak_d, peak_v), (d, v)
    out["max_dd"] = worst
    out["peak_date"], out["trough_date"] = w_peak[0].isoformat(), w_trough[0].isoformat()
    if worst < 0:
        for d, v in pts:
            if d > w_trough[0] and v >= w_peak[1]:
                out["recover_date"] = d.isoformat()
                out["recover_days"] = (d - w_trough[0]).days
                break
    return out


def annualized(series, years: int = 3) -> float | None:
    """Annualised return over the last `years` years (calendar-day basis).

    None when the series does not reach back to the window start (7 days tolerance).
    """
    pts = _pts(series)
    if len(pts) < 2:
        return None
    end_d, end_v = pts[-1]
    target = _minus_months(end_d, years * 12)
    start = next((p for p in pts if p[0] >= target), None)
    if start is None or (start[0] - target).days > START_TOLERANCE_DAYS:
        return None
    days = (end_d - start[0]).days
    if days <= 0 or start[1] <= 0 or end_v <= 0:
        return None
    return (end_v / start[1]) ** (365 / days) - 1


def _yearly(pts) -> dict[int, float]:
    last: dict[int, tuple[date, float]] = {}
    for d, v in pts:
        last[d.year] = (d, v)
    out = {}
    prev = pts[0] if pts else None  # first year starts at the first observation
    for y in sorted(last):
        if prev and prev[1] and last[y][0] > prev[0]:
            out[y] = last[y][1] / prev[1] - 1
        prev = last[y]
    return out


def yearly_excess(series, benchmark) -> list[dict]:
    """Calendar-year return of fund and benchmark; year-end to year-end, the first
    year from the first observation. Only years present in both."""
    f, b = _yearly(_pts(series)), _yearly(_pts(benchmark))
    return [{"year": y, "fund": f[y], "bench": b[y], "excess": f[y] - b[y]}
            for y in sorted(set(f) & set(b))]


def _weekly(pts) -> dict[tuple[int, int], float]:
    out = {}
    for d, v in pts:  # ascending, so the last write is the week's last close
        iso = d.isocalendar()
        out[(iso[0], iso[1])] = v
    return out


def style_exposure(series, indices: dict) -> dict | None:
    """OLS of weekly fund return on weekly index returns (+ intercept), Q69.

    Uses the last 3 years of aligned weeks; only pairs of consecutive weeks (Mondays at most
    MAX_WEEK_GAP_DAYS apart) count as weekly returns; fewer than 26 of them -> None.
    """
    fpts = _pts(series)
    if not fpts or not indices:
        return None
    weeks = [_weekly(fpts)] + [_weekly(_pts(s)) for s in indices.values()]
    common = sorted(set.intersection(*(set(w) for w in weeks)))
    common = common[-(STYLE_YEARS * STYLE_WEEKS_PER_YEAR + 1):]
    mondays = [date.fromisocalendar(y, w, 1) for y, w in common]
    pairs = [i for i in range(len(common) - 1) if (mondays[i + 1] - mondays[i]).days <= MAX_WEEK_GAP_DAYS]
    if len(pairs) < STYLE_MIN_WEEKS:
        return None
    mat = np.array([[w[k] for k in common] for w in weeks], dtype=float)
    if (mat <= 0).any():
        return None
    idx = np.array(pairs)
    rets = mat[:, idx + 1] / mat[:, idx] - 1
    y, x = rets[0], rets[1:].T
    n = len(y)
    design = np.column_stack([np.ones(n), x])
    coef = np.linalg.lstsq(design, y, rcond=None)[0]
    resid = y - design @ coef
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r2 = 1 - float((resid ** 2).sum()) / ss_tot if ss_tot > 0 else 0.0
    return {
        "betas": {name: float(c) for name, c in zip(indices, coef[1:])},
        "alpha_ann": float(coef[0]) * STYLE_WEEKS_PER_YEAR,
        "r2": r2,
        "weeks": n,
    }


def crash_periods(benchmark, threshold: float = 0.10, years: int = 5) -> list[dict]:
    """Benchmark falls from a running high deeper than `threshold` (Q70).

    start = the high, trough = lowest point before it was regained, end = the day
    the high was regained (None if still under water at the series end).
    """
    pts = _pts(benchmark)
    if not pts:
        return []
    cut = _minus_months(pts[-1][0], years * 12)
    pts = [p for p in pts if p[0] >= cut]
    out: list[dict] = []
    peak, trough = pts[0], pts[0]

    def close(end):
        if peak[1] > 0 and (peak[1] - trough[1]) / peak[1] > threshold:
            out.append({"start": peak[0].isoformat(), "trough": trough[0].isoformat(),
                        "end": end.isoformat() if end else None})

    for p in pts[1:]:
        if p[1] >= peak[1]:
            if trough[1] < peak[1]:
                close(p[0])
            peak = trough = p
        elif p[1] < trough[1]:
            trough = p
    close(None)
    return out


def period_performance(series, periods: list[dict], benchmark=None) -> list[dict]:
    """Fund (and optionally benchmark) return from each period's start to its trough."""
    fpts = _pts(series)
    bpts = _pts(benchmark) if benchmark is not None else None

    def ret(pts, a: date, b: date):
        pa, pb = _at_or_before(pts, a), _at_or_before(pts, b)
        if pa is None or pb is None or pa[1] == 0 or pb[0] <= pa[0]:
            return None
        return pb[1] / pa[1] - 1

    out = []
    for p in periods:
        a, b = _d(p["start"]), _d(p["trough"])
        out.append({"start": p["start"], "trough": p["trough"],
                    "fund_ret": ret(fpts, a, b),
                    "bench_ret": ret(bpts, a, b) if bpts is not None else None})
    return out


def excess_by_scale(series, benchmark, scale_points: list[dict]) -> list[dict] | None:
    """Annualised daily excess (fund - benchmark) split by fund size tertile (Q66).

    Each day uses the latest scale point on or before it. Fewer than three
    segments with data -> None.
    """
    fund, bench = dict(_pts(series)), dict(_pts(benchmark))
    days = sorted(set(fund) & set(bench))
    sc = sorted((_d(p["date"]), float(p["scale_yi"])) for p in scale_points or []
                if p.get("scale_yi") is not None)
    values = sorted({v for _, v in sc})
    n = len(values)
    if n < 3 or len(days) < 2:
        return None
    c1, c2 = values[round(n / 3)], values[round(2 * n / 3)]
    sc_dates = [d for d, _ in sc]
    buckets: list[list[float]] = [[], [], []]
    for prev, cur in zip(days, days[1:]):
        i = bisect_right(sc_dates, cur)
        if not i or fund[prev] == 0 or bench[prev] == 0:
            continue
        s = sc[i - 1][1]
        seg = 0 if s < c1 else 1 if s < c2 else 2
        buckets[seg].append((fund[cur] / fund[prev] - 1) - (bench[cur] / bench[prev] - 1))
    if sum(len(b) >= SCALE_MIN_DAYS for b in buckets) < 3:
        return None
    return [{"segment": SCALE_NAMES[i], "excess_ann": sum(b) / len(b) * TRADING_DAYS}
            for i, b in enumerate(buckets)]


def holding_overlap(a: list[dict], b: list[dict]) -> float:
    """Sum of min(weight) over common codes; weights and result in percent.
    A code listed twice counts once (its first weight)."""

    def weights(rows):
        out: dict[str, float] = {}
        for r in rows:
            if r.get("weight") is not None:
                out.setdefault(r["code"], float(r["weight"]))
        return out

    wa, wb = weights(a), weights(b)
    return sum(min(v, wb[c]) for c, v in wa.items() if c in wb)
