"""Fund screening, saved-scheme rerun diff and multi-fund comparison.

Screening reads ``fund_stats`` only. Criteria needing per-fund detail (max drawdown, Sharpe,
3-year annualised return) trigger the incremental detail run for the top candidates; funds
without a fresh detail simply do not match yet, and the UI re-runs after the refresh.
Network calls never run under ``ctx.lock``; writes re-check the workspace.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timedelta

from panel import clock, settings_store
from panel.archive import metrics as archive_metrics
from panel.data import akshare_fund, store
from panel.data import source as data_source
from panel.data.source import fetch_frame
from panel.errors import ApiError
from panel.funds import metrics, universe
from panel.monitor import repo

log = logging.getLogger("panel.funds")

DETAIL_KEYS = ("max_dd_max", "sharpe_min", "ann_ret_3y_min")
COMPARE_MAX = 6
RESULT_LIMIT = 500
FETCH_TIMEOUT = 20.0  # seconds per uncached fetch in a comparison
COMPARE_BUDGET = 60.0  # seconds for the whole comparison
FULL_LIMIT = 1_000_000
STALE_DAYS = 1  # market-wide stats older than this get a hint in the UI
MARKET_KEY = "job:fund_market"  # source_status row: last ok market-wide refresh of this workspace

_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="fund-compare")
_market: dict[str, dict] = {}

_universe_ok: dict[str, bool] = {}
_ok_lock = threading.Lock()


def needs_detail(criteria: dict) -> bool:
    return any(criteria.get(k) is not None for k in DETAIL_KEYS)


def _ws(ctx, ws: str | None) -> str:
    if ws is not None:
        return ws
    with ctx.lock:
        return ctx.workspace_id


def refresh_market(ctx, ws: str | None = None) -> dict:
    """Pull the market-wide stats for workspace ``ws`` (default: the current one) and remember
    whether the open-fund ranking succeeded. An ok run is also stamped in the workspace's
    ``source_status`` (MARKET_KEY), so the "done today" mark survives a restart."""
    ctx.ensure_connection()
    ws = _ws(ctx, ws)
    result = universe.refresh_universe(ctx)
    sources = result.get("sources") or {}
    ok = sources.get("open_rank") == "ok"
    if not result.get("discarded"):
        with ctx.lock:
            if ctx.workspace_id != ws or ctx.conn is None:
                result = {**result, "discarded": True}
            elif ok:
                data_source.mark_success(ctx.conn, MARKET_KEY)
        if not result.get("discarded"):
            with _ok_lock:
                _universe_ok[ws] = ok
    return result


def refreshed_since(ctx, since: datetime, ws: str | None = None) -> bool:
    """Whether an ok market refresh of ``ws`` was stamped at or after ``since`` (Beijing, naive)."""
    with ctx.lock:
        if ctx.conn is None or (ws is not None and ctx.workspace_id != ws):
            return False
        at = data_source.last_success(ctx.conn, MARKET_KEY)
    return bool(at) and at >= since.isoformat(timespec="seconds")


def market_status(ctx) -> dict:
    with ctx.lock:
        ws = ctx.workspace_id
    with _ok_lock:
        rec = _market.get(ws)
        return {"universe_state": rec["state"] if rec else "idle",
                "universe_result": rec.get("result") if rec else None}


def start_market_refresh(ctx) -> bool:
    """Run refresh_market on a background thread; False when one is already running."""
    ctx.ensure_connection()
    with ctx.lock:
        ws = ctx.workspace_id
    with _ok_lock:
        cur = _market.get(ws)
        if cur and cur["state"] == "running":
            return False
        rec = {"state": "running", "result": None}
        _market[ws] = rec

    def run():
        try:
            result = refresh_market(ctx, ws)
            with _ok_lock:
                if result.get("discarded"):  # the workspace changed: nothing reached it
                    rec.update(state="idle")
                else:
                    rec.update(state="done", finished_at=clock.stamp(),
                               result={"count": result.get("count"), "sources": result.get("sources")})
        except Exception as e:  # noqa: BLE001
            log.warning("market refresh failed: %s", type(e).__name__)
            with _ok_lock:
                rec.update(state="error")
                _universe_ok[ws] = False

    thread = threading.Thread(target=run, daemon=True, name="fund-market")
    with _ok_lock:
        rec["thread"] = thread
    try:
        thread.start()
    except Exception as e:  # noqa: BLE001 - never leave the record "running"
        log.warning("market refresh thread failed to start: %s", type(e).__name__)
        with _ok_lock:
            rec.update(state="error")
        return False
    return True


def market_refreshed(ctx, day, ws: str | None = None) -> bool:
    """Whether a market refresh of ``ws`` (default: current workspace) finished ok on ``day``:
    the in-memory background run, or the persisted mark after a restart."""
    ws = _ws(ctx, ws)
    with _ok_lock:
        rec = _market.get(ws)
        if rec and rec["state"] == "done" and str(rec.get("finished_at") or "")[:10] == day.isoformat():
            return True
    return refreshed_since(ctx, datetime.combine(day, datetime.min.time()), ws)


def universe_failed(ctx, ws: str | None = None) -> bool:
    ws = _ws(ctx, ws)
    with _ok_lock:
        return _universe_ok.get(ws) is False


def screen(ctx, criteria: dict, *, start: bool = True, limit: int = RESULT_LIMIT) -> dict:
    """{"rows", "needs_detail", "pending", "status", "empty", "data_updated_at", "data_stale"}
    (see module docstring); data_updated_at is the newest ``fund_stats.updated_at``."""
    ctx.ensure_connection()
    detail = needs_detail(criteria)
    pending: list[str] = []
    if detail:
        base = {k: v for k, v in criteria.items() if k not in DETAIL_KEYS}
        cutoff = (clock.now_cn() - timedelta(days=universe.DETAIL_FRESH_DAYS)).isoformat(timespec="seconds")
        with ctx.lock:
            top = repo.query_fund_stats(ctx.conn, base, universe.MAX_CANDIDATES)
        failed = universe.recent_failures(ctx)
        pending = [r["code"] for r in top
                   if (not r.get("detail_at") or r["detail_at"] < cutoff) and r["code"] not in failed]
        if pending and start:
            universe.start_refresh(ctx, pending)
    with ctx.lock:
        rows = repo.query_fund_stats(ctx.conn, criteria, limit)
        count, updated_at = ctx.conn.execute("SELECT COUNT(*), MAX(updated_at) FROM fund_stats").fetchone()
    stale_before = (clock.now_cn() - timedelta(days=STALE_DAYS)).isoformat(timespec="seconds")
    return {"rows": rows, "needs_detail": detail, "pending": pending,
            "status": universe.refresh_status(ctx), "empty": count == 0,
            "data_updated_at": updated_at,
            "data_stale": updated_at is not None and updated_at < stale_before}


def run_scheme(ctx, scheme_id: int) -> dict:
    """Rerun a saved scheme and diff against its last result. ``ok=False`` (no diff, nothing
    stored) when the data is missing, the universe refresh failed, or details are pending."""
    ctx.ensure_connection()
    with ctx.lock:
        expected_ws = ctx.workspace_id
        scheme = repo.get_scheme(ctx.conn, scheme_id)
    if scheme is None:
        raise ApiError(404, "方案不存在")
    res = screen(ctx, scheme["criteria"], limit=FULL_LIMIT)
    if res["empty"] or universe_failed(ctx, expected_ws) or res["pending"]:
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


def _bounded(fn, deadline: float):
    """Run fn on the pool; TimeoutError past FETCH_TIMEOUT or the overall deadline."""
    remaining = min(FETCH_TIMEOUT, deadline - time.monotonic())
    if remaining <= 0:
        raise TimeoutError("对比超时")
    try:
        return _pool.submit(fn).result(timeout=remaining)
    except FutureTimeout:
        raise TimeoutError("数据源超时") from None


def _load(ctx, code: str, settings: dict, is_etf: bool, deadline: float):
    with ctx.lock:
        series = _cached_series(ctx.conn, code)
        holdings = _cached_holdings(ctx.conn, code)
    if series is None:
        try:
            series = _bounded(lambda: universe._series(universe._fetch_nav(code, settings, is_etf)), deadline)
        except Exception as e:  # noqa: BLE001 - one fund failing must not fail the comparison
            log.info("compare nav failed code=%s error=%s", code, type(e).__name__)
    if holdings is None:
        try:
            df = _bounded(lambda: fetch_frame("fund.compare.holdings",
                                              lambda: akshare_fund.fetch_holdings(code, clock.today_cn()),
                                              settings=settings, retries=0), deadline)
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
    deadline = time.monotonic() + COMPARE_BUDGET
    loaded = {c: _load(ctx, c, settings, c in etfs, deadline) for c in codes}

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
            if not ha or not hb:  # nothing disclosed (or not loaded): unknown, also on the diagonal
                row.append(None)
            else:
                row.append(100.0 if a == b else metrics.holding_overlap(ha, hb))
        matrix.append(row)
    return {"funds": funds, "curves": curves, "metrics": rows,
            "overlap": {"codes": codes, "matrix": matrix}}
