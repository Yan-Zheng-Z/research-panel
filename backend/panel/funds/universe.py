"""Market-wide fund statistics (``fund_stats``) and incremental candidate details.

``refresh_universe`` merges the four universe sources into the screening fields;
``refresh_details`` computes max drawdown / Sharpe / 3-year annualised return for a capped
list of candidates, skipping those computed within ``DETAIL_FRESH_DAYS`` (Q65).
Network calls never run under ``ctx.lock``; every write re-checks the workspace.
"""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import date, timedelta

import pandas as pd

from panel import clock, settings_store
from panel.archive import metrics as archive_metrics
from panel.data import akshare_fund
from panel.data import fund_universe_sources as src
from panel.data.source import fetch_frame
from panel.funds import metrics
from panel.monitor import repo

log = logging.getLogger("panel.funds")

MAX_CANDIDATES = 200
DETAIL_FRESH_DAYS = 7
DETAIL_YEARS = 3
RETRIES = 1
DETAIL_TIMEOUT = 30.0  # seconds per fund NAV fetch in the detail run

_nav_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="fund-detail")

_state: dict[str, dict] = {}
_failed: dict[str, dict[str, str]] = {}  # workspace -> code -> failure stamp
_state_lock = threading.Lock()


def _settings(ctx) -> dict:
    with ctx.lock:
        return settings_store.get_all(ctx.conn)


def _num(v):
    return None if v is None or pd.isna(v) else float(v)


def _text(v):
    if v is None or (not isinstance(v, str) and pd.isna(v)) or v == "":
        return None
    return str(v)


def refresh_universe(ctx) -> dict:
    """Pull the four sources (no lock), merge, upsert (lock). A failed source only
    leaves its own fields empty; ``sources`` reports ``ok`` or the error per source."""
    ctx.ensure_connection()
    with ctx.lock:
        expected_ws = ctx.workspace_id
    settings = _settings(ctx)
    fetchers = {
        "open_rank": src.fetch_open_rank,
        "exchange_rank": src.fetch_exchange_rank,
        "scale": src.fetch_scale,
        "tenure": src.fetch_manager_tenure,
    }
    frames: dict[str, pd.DataFrame] = {}
    status: dict[str, str] = {}
    for name, fn in fetchers.items():
        try:
            frames[name] = fetch_frame(f"fund.universe.{name}", fn, settings=settings, retries=RETRIES)
            status[name] = "ok"
        except Exception as e:  # noqa: BLE001 - one source failing must not stop the others
            status[name] = f"{type(e).__name__}: {getattr(e, 'reason', e)}"[:200]

    rows: dict[str, dict] = {}
    ret_cols = ("ret_1w", "ret_1m", "ret_3m", "ret_6m", "ret_1y", "ret_3y")

    def merge(name: str, df: pd.DataFrame) -> None:
        staged: dict[str, dict] = {}
        if name in ("open_rank", "exchange_rank"):
            for r in df.to_dict("records"):
                code = r["code"]
                staged[code] = {"code": code, "name": _text(r.get("name")),
                                **{c: _num(r.get(c)) for c in ret_cols}}
                if name == "exchange_rank":
                    staged[code]["is_exchange"] = 1
        elif name == "scale":
            for r in df.to_dict("records"):
                staged[r["code"]] = {"code": r["code"], "name": _text(r.get("name")),
                                     "scale_yi": _num(r.get("scale_yi")),
                                     "inception": _text(r.get("inception")),
                                     "managers": _text(r.get("managers"))}
        else:
            longest: dict[str, float] = {}
            for r in df.to_dict("records"):
                days = _num(r.get("tenure_days"))
                if days is not None:
                    longest[r["fund_code"]] = max(days, longest.get(r["fund_code"], 0.0))
            staged = {c: {"code": c, "tenure_years": d / 365} for c, d in longest.items()}
        for code, part in staged.items():  # only after the whole frame parsed
            if name == "tenure" and code not in rows:
                continue  # tenure alone must not create fund rows
            row = rows.setdefault(code, {"code": code})
            for key, value in part.items():
                if row.get(key) is None:
                    row[key] = value

    for name in ("open_rank", "exchange_rank", "scale", "tenure"):
        if name in frames:
            try:
                merge(name, frames[name])
            except Exception as e:  # noqa: BLE001 - a malformed frame fails only its own source
                status[name] = f"{type(e).__name__}: {e}"[:200]

    with ctx.lock:
        if ctx.workspace_id != expected_ws or ctx.conn is None:
            log.info("fund universe write discarded: workspace changed")
            return {"count": 0, "sources": status, "discarded": True}
        types = dict(ctx.conn.execute("SELECT code, fund_type FROM fund_types").fetchall())
        for code, row in rows.items():
            row["fund_type"] = types.get(code)
        if status.get("exchange_rank") == "ok":
            # the latest successful exchange ranking decides the flag; a failed one keeps it
            ctx.conn.execute("UPDATE fund_stats SET is_exchange=0 WHERE is_exchange=1")
            for row in rows.values():
                row.setdefault("is_exchange", 0)
        repo.upsert_fund_stats(ctx.conn, list(rows.values()))
    return {"count": len(rows), "sources": status}


def _series(df: pd.DataFrame) -> list[dict]:
    """Accumulated NAV (dividends included) with unit NAV as the per-day fallback."""
    out = []
    for r in df.to_dict("records"):
        value = _num(r.get("acc"))
        if value is None:
            value = _num(r.get("unit"))
        if value is not None and r.get("date") is not None:
            out.append({"date": str(r["date"])[:10], "value": value})
    return out


def compute_detail(series: list[dict]) -> tuple[float | None, float | None, float | None]:
    """(max_dd % positive, sharpe, ann_ret_3y %) over the last three years of the series."""
    if len(series) < 2:
        return None, None, None
    series = sorted(series, key=lambda p: p["date"])
    end = date.fromisoformat(series[-1]["date"])
    start = archive_metrics._minus_months(end, DETAIL_YEARS * 12).isoformat()
    window = [p["value"] for p in series if p["date"] >= start]
    dd = archive_metrics.max_drawdown(window)
    ann = metrics.annualized(series, DETAIL_YEARS)
    return (
        None if dd is None else -dd * 100,
        archive_metrics.sharpe(window),
        None if ann is None else ann * 100,
    )


def _fetch_nav(code: str, settings: dict, etf: bool) -> pd.DataFrame:
    fn = akshare_fund.fetch_etf_nav if etf else akshare_fund.fetch_fund_nav
    return fetch_frame(
        f"fund.universe.nav.{'etf' if etf else 'open'}", lambda: fn(code), settings=settings, retries=0
    )


def _bounded_nav(code: str, settings: dict, etf: bool) -> pd.DataFrame:
    """_fetch_nav with a per-fund time limit, so one hung source can't stall the run."""
    future = _nav_pool.submit(_fetch_nav, code, settings, etf)
    try:
        return future.result(timeout=DETAIL_TIMEOUT)
    except FutureTimeout:
        future.cancel()
        raise TimeoutError("净值数据源超时") from None


def refresh_details(ctx, codes: list[str], *, max_count: int = MAX_CANDIDATES, progress=None, on_failed=None) -> dict:
    ctx.ensure_connection()
    codes = list(dict.fromkeys(codes))[:max_count]
    total = len(codes)
    with ctx.lock:
        expected_ws = ctx.workspace_id
    settings = _settings(ctx)
    cutoff = (clock.now_cn() - timedelta(days=DETAIL_FRESH_DAYS)).isoformat(timespec="seconds")
    with ctx.lock:
        if ctx.workspace_id != expected_ws or ctx.conn is None:
            return {"total": total, "done": 0, "failed": 0, "skipped": 0, "stopped": True}
        fresh = {
            c
            for (c, at) in ctx.conn.execute("SELECT code, detail_at FROM fund_stats").fetchall()
            if at and at >= cutoff
        }
        etfs = {c for (c,) in ctx.conn.execute("SELECT code FROM fund_stats WHERE is_exchange=1").fetchall()}
    done = failed = skipped = 0
    stopped = False
    for code in codes:
        if code in fresh:
            skipped += 1
        else:
            try:
                detail = compute_detail(_series(_bounded_nav(code, settings, code in etfs)))
                if all(v is None for v in detail):
                    raise ValueError("净值数据不足")
                with ctx.lock:
                    if ctx.workspace_id != expected_ws or ctx.conn is None:
                        stopped = True
                    else:
                        repo.update_fund_detail(ctx.conn, code, *detail)
                        with _state_lock:
                            _failed.get(expected_ws, {}).pop(code, None)
            except Exception as e:  # noqa: BLE001 - one fund failing must not stop the batch
                failed += 1
                with _state_lock:
                    _failed.setdefault(expected_ws, {})[code] = clock.stamp()
                if on_failed:
                    on_failed(failed)
                log.info("fund detail failed code=%s error=%s", code, type(e).__name__)
        if stopped:
            break
        done += 1
        if progress:
            progress(done, total)
        with ctx.lock:
            if ctx.workspace_id != expected_ws or ctx.conn is None:
                stopped = True
        if stopped:
            break
    return {"total": total, "done": done, "failed": failed, "skipped": skipped, "stopped": stopped}


def recent_failures(ctx) -> set[str]:
    """Codes whose detail fetch failed within DETAIL_FRESH_DAYS (in memory, per workspace)."""
    with ctx.lock:
        ws = ctx.workspace_id
    cutoff = (clock.now_cn() - timedelta(days=DETAIL_FRESH_DAYS)).isoformat(timespec="seconds")
    with _state_lock:
        return {c for c, at in _failed.get(ws, {}).items() if at >= cutoff}


def _idle() -> dict:
    return {"state": "idle", "done": 0, "total": 0, "failed": 0, "started_at": None}


def refresh_status(ctx) -> dict:
    with ctx.lock:
        ws = ctx.workspace_id
    with _state_lock:
        record = _state.get(ws)
        return {k: v for k, v in record.items() if k != "thread"} if record else _idle()


def start_refresh(ctx, codes: list[str]) -> bool:
    """Start the background detail run; False when one is already running."""
    ctx.ensure_connection()
    with ctx.lock:
        ws = ctx.workspace_id
    codes = list(dict.fromkeys(codes))[:MAX_CANDIDATES]
    with _state_lock:
        current = _state.get(ws)
        if current and current["state"] == "running":
            return False
        record = {"state": "running", "done": 0, "total": len(codes), "failed": 0, "started_at": clock.stamp()}
        _state[ws] = record

    def on_progress(done, total):
        with _state_lock:
            record["done"] = done

    def on_failed(failed):
        with _state_lock:
            record["failed"] = failed

    def run():
        try:
            result = refresh_details(ctx, codes, progress=on_progress, on_failed=on_failed)
            with _state_lock:
                record.update(
                    failed=result["failed"], done=result["done"],
                    state="idle" if result["stopped"] else "done",
                )
        except Exception as e:  # noqa: BLE001
            log.warning("fund refresh failed: %s", type(e).__name__)
            with _state_lock:
                record["state"] = "error"

    try:
        thread = threading.Thread(target=run, daemon=True, name="fund-universe")
        with _state_lock:
            record["thread"] = thread
        thread.start()
    except Exception as e:  # noqa: BLE001 - never leave the record "running"
        log.warning("fund refresh thread failed to start: %s", type(e).__name__)
        with _state_lock:
            record.pop("thread", None)
            record["state"] = "error"
        return False
    return True
