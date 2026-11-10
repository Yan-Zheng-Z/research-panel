"""Fund screening, saved-scheme rerun diff and multi-fund comparison.

Screening reads ``fund_stats`` only. Criteria needing per-fund detail (max drawdown, Sharpe,
3-year annualised return) trigger the incremental detail run for the top candidates; funds
without a fresh detail simply do not match yet, and the UI re-runs after the refresh.
Network calls never run under ``ctx.lock``; writes re-check the workspace.
"""

import logging
import threading
from datetime import timedelta

from panel import clock, settings_store
from panel.archive import metrics as archive_metrics
from panel.data import akshare_fund, store
from panel.data.source import fetch_frame
from panel.errors import ApiError
from panel.funds import metrics, universe
from panel.monitor import repo

log = logging.getLogger("panel.funds")

DETAIL_KEYS = ("max_dd_max", "sharpe_min", "ann_ret_3y_min")
COMPARE_MAX = 6
RESULT_LIMIT = 500

_universe_ok: dict[str, bool] = {}
_ok_lock = threading.Lock()


def needs_detail(criteria: dict) -> bool:
    return any(criteria.get(k) is not None for k in DETAIL_KEYS)


def refresh_market(ctx) -> dict:
    """Pull the market-wide stats and remember whether every source failed."""
    result = universe.refresh_universe(ctx)
    sources = result.get("sources") or {}
    ok = any(v == "ok" for v in sources.values())
    if not result.get("discarded"):
        with ctx.lock:
            ws = ctx.workspace_id
        with _ok_lock:
            _universe_ok[ws] = ok
    return result


def universe_failed(ctx) -> bool:
    with ctx.lock:
        ws = ctx.workspace_id
    with _ok_lock:
        return _universe_ok.get(ws) is False


def screen(ctx, criteria: dict, *, start: bool = True) -> dict:
    """{"rows", "needs_detail", "pending", "status", "empty"} (see module docstring)."""
    ctx.ensure_connection()
    detail = needs_detail(criteria)
    pending: list[str] = []
    if detail:
        base = {k: v for k, v in criteria.items() if k not in DETAIL_KEYS}
        cutoff = (clock.now_cn() - timedelta(days=universe.DETAIL_FRESH_DAYS)).isoformat(timespec="seconds")
        with ctx.lock:
            top = repo.query_fund_stats(ctx.conn, base, universe.MAX_CANDIDATES)
        pending = [r["code"] for r in top if not r.get("detail_at") or r["detail_at"] < cutoff]
        if pending and start:
            universe.start_refresh(ctx, pending)
    with ctx.lock:
        rows = repo.query_fund_stats(ctx.conn, criteria, RESULT_LIMIT)
        empty = ctx.conn.execute("SELECT COUNT(*) FROM fund_stats").fetchone()[0] == 0
    return {"rows": rows, "needs_detail": detail, "pending": pending,
            "status": universe.refresh_status(ctx), "empty": empty}


def run_scheme(ctx, scheme_id: int) -> dict:
    """Rerun a saved scheme and diff against its last result. ``ok=False`` (no diff, nothing
    stored) when the data is missing, the universe refresh failed, or details are pending."""
    ctx.ensure_connection()
    with ctx.lock:
        expected_ws = ctx.workspace_id
        scheme = repo.get_scheme(ctx.conn, scheme_id)
    if scheme is None:
        raise ApiError(404, "方案不存在")
    res = screen(ctx, scheme["criteria"])
    if res["empty"] or universe_failed(ctx) or res["pending"]:
        return {"codes": [], "added": [], "removed": [], "ok": False}
    codes = [r["code"] for r in res["rows"]]
    previous = scheme["last_codes"]
    added = [c for c in codes if previous is not None and c not in set(previous)]
    removed = [c for c in (previous or []) if c not in set(codes)]
    with ctx.lock:
        if ctx.workspace_id != expected_ws or ctx.conn is None:
            return {"codes": [], "added": [], "removed": [], "ok": False}
        repo.set_scheme_result(ctx.conn, scheme_id, codes, clock.stamp())
    return {"codes": codes, "added": added, "removed": removed, "ok": True}


# ---- comparison ----

def _cached_series(conn, code: str) -> list[dict] | None:
    blk = store.get_block(conn, "fund", code, "nav")
    if not blk or not blk.data:
        return None
    out = []
    for r in blk.data:
        v = r.get("acc") if r.get("acc") is not None else r.get("unit")
        if v is not None and r.get("date"):
            out.append({"date": str(r["date"])[:10], "value": float(v)})
    return out or None


def _holdings_rows(records) -> list[dict]:
    return [{"code": r["stock_code"], "weight": r["weight_pct"]}
            for r in records if r.get("stock_code") and r.get("weight_pct") is not None]


def _cached_holdings(conn, code: str) -> list[dict] | None:
    blk = store.get_block(conn, "fund", code, "holdings")
    if not blk or not blk.data:
        return None
    return _holdings_rows(blk.data)


def _load(ctx, code: str, settings: dict, is_etf: bool):
    with ctx.lock:
        series = _cached_series(ctx.conn, code)
        holdings = _cached_holdings(ctx.conn, code)
    if series is None:
        try:
            series = universe._series(universe._fetch_nav(code, settings, is_etf))
        except Exception as e:  # noqa: BLE001 - one fund failing must not fail the comparison
            log.info("compare nav failed code=%s error=%s", code, type(e).__name__)
    if holdings is None:
        try:
            df = fetch_frame("fund.compare.holdings",
                             lambda: akshare_fund.fetch_holdings(code, clock.today_cn()),
                             settings=settings, retries=0)
            holdings = _holdings_rows(df.to_dict("records"))
        except Exception as e:  # noqa: BLE001
            log.info("compare holdings failed code=%s error=%s", code, type(e).__name__)
    return series, holdings


def compare(ctx, codes: list[str]) -> dict:
    codes = list(dict.fromkeys(str(c) for c in codes))
    if not codes:
        raise ApiError(422, "请选择要对比的基金")
    if len(codes) > COMPARE_MAX:
        raise ApiError(422, "最多对比 6 只")
    ctx.ensure_connection()
    names: dict[str, str | None] = {}
    etfs: set[str] = set()
    with ctx.lock:
        settings = settings_store.get_all(ctx.conn)
        marks = ",".join("?" * len(codes))
        for code, name, is_exchange in ctx.conn.execute(
            f"SELECT code, name, is_exchange FROM fund_stats WHERE code IN ({marks})", codes
        ).fetchall():
            names[code] = name
            if is_exchange:
                etfs.add(code)
    loaded = {c: _load(ctx, c, settings, c in etfs) for c in codes}

    funds, rows, usable = [], [], {}
    for c in codes:
        series = loaded[c][0]
        funds.append({"code": c, "name": names.get(c)})
        if not series or len(series) < 2:
            rows.append({"code": c, "error": "净值暂缺", "max_dd": None, "recover_days": None,
                         "ann_1y": None, "ann_3y": None, "sharpe": None})
            continue
        series = sorted(series, key=lambda p: p["date"])
        usable[c] = series
        dd = metrics.drawdown_recovery(series)
        a1, a3 = metrics.annualized(series, 1), metrics.annualized(series, 3)
        rows.append({
            "code": c, "error": None,
            "max_dd": None if dd["max_dd"] is None else -dd["max_dd"] * 100,
            "recover_days": dd["recover_days"],
            "ann_1y": None if a1 is None else a1 * 100,
            "ann_3y": None if a3 is None else a3 * 100,
            "sharpe": archive_metrics.sharpe([p["value"] for p in series]),
        })

    curves: dict[str, list[dict]] = {}
    if usable:
        common = set.intersection(*(set(p["date"] for p in s) for s in usable.values()))
        for c, s in usable.items():
            pts = [p for p in s if p["date"] in common]
            base = pts[0]["value"] if pts else 0
            curves[c] = [{"date": p["date"], "value": p["value"] / base} for p in pts] if base else []

    matrix = []
    for a in codes:
        row = []
        for b in codes:
            ha, hb = loaded[a][1], loaded[b][1]
            if ha is None or hb is None:
                row.append(None)
            else:
                row.append(100.0 if a == b else metrics.holding_overlap(ha, hb))
        matrix.append(row)
    return {"funds": funds, "curves": curves, "metrics": rows,
            "overlap": {"codes": codes, "matrix": matrix}}
