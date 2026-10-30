"""Intraday quote / minute chart / fund estimate refresh.

Same discipline as `panel.archive.service`: settings and the instrument list are read
under `ctx.lock`, network runs outside it (`fetch_frame`, no DB), and every write goes
through the workspace guard.
"""

import logging
from datetime import date, datetime

import pandas as pd

from panel import net, settings_store
from panel.archive.service import guarded_error, guarded_put, status_key, to_records
from panel.data import akshare_fund, http_quotes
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
            "volume": raw["volume"].astype(float).values,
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
    if not net.akshare_allowed(settings):
        return 0
    by_symbol = {s: i for i in insts if (s := _symbol(i))}
    if not by_symbol:
        return 0
    today = today or beijing_today()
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
            return 0
        refreshed: list[dict] = []
        for rec in to_records(df):
            inst = by_symbol.get(rec["symbol"])
            if inst is None:
                continue
            rec["trade_date"] = _trade_date(rec.get("time"))
            if guarded_put(ctx, ws, inst["kind"], inst["code"], "quote", rec, "tencent_quote"):
                refreshed.append(inst)
        _ok(ctx, ws, "tencent_quote")
        for inst in refreshed:
            _refresh_intraday(ctx, ws, settings, client, inst, today)
        return len(refreshed)
    finally:
        client.close()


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
    except DataUnavailable as e:
        guarded_error(ctx, ws, key, e.reason)
        return
    except Exception as e:  # noqa: BLE001 - malformed frame
        log.exception("intraday %s failed", symbol)
        guarded_error(ctx, ws, key, f"{type(e).__name__}: {e}")
        return
    trade_date = df.attrs.get("date") or today.isoformat()
    guarded_put(
        ctx, ws, inst["kind"], inst["code"], "intraday",
        {"trade_date": trade_date, "rows": to_records(df)}, source,
    )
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
