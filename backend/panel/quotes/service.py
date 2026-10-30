"""Intraday quote / minute chart / fund estimate refresh.

Same discipline as `panel.archive.service`: settings and the instrument list are read
under `ctx.lock`, network runs outside it (`fetch_frame`, no DB), and every write goes
through the workspace guard.
"""

import logging
import threading
from datetime import date, datetime, timedelta

import pandas as pd

from panel import net, settings_store
from panel.archive import service as archive_service
from panel.archive.service import guarded_error, guarded_put, status_key, to_records
from panel.data import akshare_fund, http_quotes, store
from panel.data import source as data_source
from panel.data.source import DataUnavailable
from panel.instruments import repo as instruments_repo
from panel.ledger import repo as ledger_repo
from panel.market.calendar import CN_TZ

log = logging.getLogger("panel.quotes")

RETRIES = 1
BACKOFF_S = 1.0
THROTTLE_KEY = "tencent"


def beijing_today() -> date:
    return datetime.now(CN_TZ).date()


def _symbol(inst: dict) -> str | None:
    ex = (inst.get("exchange") or "").upper()
    if ex not in ("SH", "SZ"):
        return None
    return ex.lower() + inst["code"]


def tracked(conn, kinds: tuple[str, ...]) -> list[dict]:
    """Held (quantity > 0 in any account) and watched instruments of the given kinds."""
    found: dict[int, dict] = {}
    for pr in ledger_repo.positions(conn):
        if pr.position.quantity > 0 and pr.instrument["kind"] in kinds:
            found[pr.instrument["id"]] = pr.instrument
    for w in instruments_repo.list_watch(conn):
        if w["kind"] in kinds:
            found.setdefault(w["id"], {k: w[k] for k in ("id", "kind", "code", "name", "exchange")})
    return list(found.values())


def _snapshot(ctx, kinds):
    with ctx.lock:
        if ctx.conn is None:
            return None
        return ctx.workspace_id, settings_store.get_all(ctx.conn), tracked(ctx.conn, kinds)


def _ok(ctx, ws: str, key: str) -> None:
    with ctx.lock:
        if ctx.workspace_id == ws and ctx.conn is not None:
            data_source.mark_success(ctx.conn, key)


def _trade_date(t) -> str | None:
    t = str(t or "")
    return f"{t[:4]}-{t[4:6]}-{t[6:8]}" if len(t) >= 8 and t[:8].isdigit() else None


def _fallback_minutes(symbol: str, today: date) -> pd.DataFrame:
    import akshare as ak

    raw = ak.stock_zh_a_minute(symbol=symbol, period="1")
    iso = today.isoformat()
    raw = raw[raw["day"].astype(str).str.startswith(iso)]
    if raw.empty:
        raise ValueError("当日暂无分时数据")
    amount = raw["amount"].astype(float).values if "amount" in raw else [None] * len(raw)
    df = pd.DataFrame(
        {
            "time": raw["day"].astype(str).str.slice(11, 16).values,
            "price": raw["close"].astype(float).values,
            # AKShare reports shares; Tencent (and our rows) use lots (手)
            "volume": raw["volume"].astype(float).values / 100,
            "amount": amount,
        }
    )
    df.attrs["date"] = iso
    return df


def refresh_quotes(ctx, today: date | None = None) -> int:
    snap = _snapshot(ctx, ("stock", "etf"))
    if snap is None:
        return 0
    ws, settings, insts = snap
    return _refresh_insts(ctx, ws, settings, insts, today or beijing_today())


def _refresh_insts(ctx, ws, settings, insts, today) -> int:
    if not net.akshare_allowed(settings):
        return 0
    by_symbol = {s: i for i in insts if (s := _symbol(i))}
    if not by_symbol:
        return 0
    client = net.httpx_client(settings)
    try:
        try:
            df = data_source.fetch_frame(
                "tencent_quote",
                lambda: http_quotes.fetch_quotes(list(by_symbol), client),
                settings=settings, retries=RETRIES, backoff_s=BACKOFF_S,
                throttle_key=THROTTLE_KEY,
            )
        except DataUnavailable as e:
            guarded_error(ctx, ws, "tencent_quote", e.reason)
            for inst in by_symbol.values():
                guarded_error(ctx, ws, status_key(inst["kind"], inst["code"], "quote"), e.reason)
                guarded_error(ctx, ws, status_key(inst["kind"], inst["code"], "intraday"), e.reason)
            return 0
        refreshed: list[dict] = []
        try:
            records = to_records(df)
        except Exception as e:  # noqa: BLE001 - malformed frame
            guarded_error(ctx, ws, "tencent_quote", f"{type(e).__name__}: {e}")
            return 0
        for rec in records:
            inst = by_symbol.get(rec.get("symbol"))
            if inst is None:
                continue
            try:
                rec["trade_date"] = _trade_date(rec.get("time"))
                if guarded_put(ctx, ws, inst["kind"], inst["code"], "quote", rec, "tencent_quote"):
                    refreshed.append(inst)
            except Exception as e:  # noqa: BLE001
                log.exception("quote %s failed", inst["code"])
                guarded_error(
                    ctx, ws, status_key(inst["kind"], inst["code"], "quote"),
                    f"{type(e).__name__}: {e}",
                )
        _ok(ctx, ws, "tencent_quote")
        for inst in refreshed:
            _refresh_intraday(ctx, ws, settings, client, inst, today)
        return len(refreshed)
    finally:
        client.close()


# ---- single-instrument background refresh (cache miss on the read endpoints) ----

_flight_lock = threading.Lock()
_inflight: set[tuple[str, int]] = set()
_threads: set[threading.Thread] = set()


def refresh_in_background(ctx, inst: dict, today: date | None = None) -> bool:
    """Refresh quote + intraday of one instrument on a daemon thread (single flight).
    Skipped (False) when networking is off, the instrument has no SH/SZ symbol, or a
    refresh for it is already running."""
    if _symbol(inst) is None:
        return False
    with ctx.lock:
        if ctx.conn is None:
            return False
        ws = ctx.workspace_id
        settings = settings_store.get_all(ctx.conn)
    if not net.akshare_allowed(settings):
        return False
    key = (ws, inst["id"])

    def run():
        try:
            _refresh_insts(ctx, ws, settings, [inst], today or beijing_today())
        except Exception:  # noqa: BLE001
            log.exception("quote refresh %s failed", inst["code"])
        finally:
            with _flight_lock:
                _inflight.discard(key)
                _threads.discard(threading.current_thread())

    with _flight_lock:
        if key in _inflight:
            return False
        _inflight.add(key)
        t = threading.Thread(target=run, name=f"quote-{inst['code']}", daemon=True)
        _threads.add(t)
    t.start()
    return True


def join_all(timeout: float = 10.0) -> None:
    """Test hook."""
    with _flight_lock:
        threads = list(_threads)
    for t in threads:
        t.join(timeout)


def in_flight(ctx, inst: dict) -> bool:
    with ctx.lock:
        ws = ctx.workspace_id
    with _flight_lock:
        return (ws, inst["id"]) in _inflight


STALE_AFTER = timedelta(minutes=2)


def read_block(ctx, inst: dict, name: str) -> dict:
    """Envelope like `archive.service.read_block` for the `quote` / `intraday` blocks.
    A cache miss starts a background refresh and answers "loading"; a miss with a
    recorded failure answers "error" (retried after the archive cooldown)."""
    kind, code = inst["kind"], inst["code"]
    with ctx.lock:
        block = store.get_block(ctx.conn, kind, code, name)
        st = archive_service._status(ctx.conn, status_key(kind, code, name))
        online = net.akshare_allowed(settings_store.get_all(ctx.conn))
    error = st["last_error"]
    if block is not None:
        stale = archive_service._older_than(block.fetched_at, STALE_AFTER)
        return archive_service._result("ok", block, st, stale=stale, error=error)
    if not online:
        return archive_service._result("error", st=st, error="联网取数已在设置中关闭")
    may_retry = error is None or archive_service._older_than(
        st["last_error_at"], archive_service.RETRY_COOLDOWN
    )
    if may_retry:
        refresh_in_background(ctx, inst)
        return archive_service._result("loading", st=st)
    if in_flight(ctx, inst):
        return archive_service._result("loading", st=st)
    return archive_service._result("error", st=st, error=error)


def _refresh_intraday(ctx, ws, settings, client, inst, today) -> None:
    symbol = _symbol(inst)
    key = status_key(inst["kind"], inst["code"], "intraday")
    try:
        try:
            df = data_source.fetch_frame(
                "tencent_minute",
                lambda: http_quotes.fetch_minutes(symbol, client),
                settings=settings, retries=RETRIES, backoff_s=BACKOFF_S,
                throttle_key=THROTTLE_KEY,
            )
            source = "tencent_minute"
        except DataUnavailable as primary:
            guarded_error(ctx, ws, "tencent_minute", primary.reason)
            df = data_source.fetch_frame(
                "akshare_minute",
                lambda: _fallback_minutes(symbol, today),
                settings=settings, retries=0, throttle_key="akshare",
            )
            source = "akshare"
        trade_date = df.attrs.get("date") or today.isoformat()
        guarded_put(
            ctx, ws, inst["kind"], inst["code"], "intraday",
            {"trade_date": trade_date, "rows": to_records(df)}, source,
        )
    except DataUnavailable as e:
        guarded_error(ctx, ws, key, e.reason)
        return
    except Exception as e:  # noqa: BLE001 - malformed frame
        log.exception("intraday %s failed", symbol)
        guarded_error(ctx, ws, key, f"{type(e).__name__}: {e}")
        return
    if source == "tencent_minute":
        _ok(ctx, ws, "tencent_minute")


def refresh_estimates(ctx) -> int:
    snap = _snapshot(ctx, ("fund",))
    if snap is None:
        return 0
    ws, settings, insts = snap
    if not insts or not net.akshare_allowed(settings):
        return 0
    key = "fund_estimates"
    try:
        df = data_source.fetch_frame(
            key, lambda: akshare_fund.fetch_estimates(),
            settings=settings, retries=RETRIES, backoff_s=BACKOFF_S,
        )
    except DataUnavailable as e:
        guarded_error(ctx, ws, key, e.reason)
        return 0
    rows = {r["code"]: r for r in to_records(df)}
    n = 0
    for inst in insts:
        r = rows.get(inst["code"])
        if r is None or r.get("estimate") is None:
            continue
        data = {"estimate": r["estimate"], "estimate_pct": r.get("estimate_pct"), "as_of": r.get("as_of")}
        if guarded_put(ctx, ws, "fund", inst["code"], "estimate", data, "akshare"):
            n += 1
    _ok(ctx, ws, key)
    return n
