from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from panel import settings_store
from panel.data import akshare_fund, http_quotes, source, store
from panel.instruments import repo as irepo
from panel.ledger import repo as lrepo
from panel.ledger.positions import Tx
from panel.quotes import service

TODAY = date(2026, 10, 30)


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(source, "MIN_INTERVAL_S", 0)
    monkeypatch.setattr(service, "BACKOFF_S", 0)
    monkeypatch.setattr(service, "RETRIES", 0)


def quote_df(symbols):
    rows = []
    for s in symbols:
        rows.append(
            {c: None for c in http_quotes.QUOTE_COLS}
            | {
                "symbol": s, "name": s, "price": 10.0, "pct": 1.0, "change": 0.1,
                "time": "20261030101500", "bids": [[9.9, 1]] * 5, "asks": [[10.1, 1]] * 5,
            }
        )
    return pd.DataFrame(rows, columns=http_quotes.QUOTE_COLS)


def minute_df():
    df = pd.DataFrame(
        {"time": ["09:30", "09:31"], "price": [10.0, 10.1], "volume": [5.0, 6.0], "amount": [50.0, 60.0]}
    )
    df.attrs["date"] = "2026-10-30"
    return df


@pytest.fixture
def fake_quotes(monkeypatch):
    calls = []

    def fq(symbols, client):
        calls.append(list(symbols))
        return quote_df(symbols)

    monkeypatch.setattr(http_quotes, "fetch_quotes", fq)
    monkeypatch.setattr(http_quotes, "fetch_minutes", lambda s, c: minute_df())
    return calls


def _hold(ctx, kind, code, ex, closed=False):
    ctx.ensure_connection()
    with ctx.lock:
        iid = irepo.add_instrument(ctx.conn, kind, code, code, ex)
        accs = lrepo.list_accounts(ctx.conn) or [lrepo.add_account(ctx.conn, "A")]
        acc = accs[0]["id"]
        lrepo.add_tx(ctx.conn, iid, acc, Tx("BUY", date(2026, 10, 1), Decimal("100"), Decimal("10")))
        if closed:
            lrepo.add_tx(ctx.conn, iid, acc, Tx("SELL", date(2026, 10, 2), Decimal("100"), Decimal("10")))
        ctx.conn.commit()
    return iid


def test_refresh_quotes_only_held_and_watched(ctx, fake_quotes):
    _hold(ctx, "stock", "600519", "SH")
    _hold(ctx, "stock", "000001", "SZ", closed=True)  # cleared, not watched
    with ctx.lock:
        irepo.add_watch(ctx.conn, irepo.add_instrument(ctx.conn, "etf", "510300", "e", "SH"))
        irepo.add_watch(ctx.conn, irepo.add_instrument(ctx.conn, "stock", "300750", "n", None))
        ctx.conn.commit()
    assert service.refresh_quotes(ctx, TODAY) == 2
    assert sorted(fake_quotes[0]) == ["sh510300", "sh600519"]
    with ctx.lock:
        q = store.get_block(ctx.conn, "stock", "600519", "quote").data
        i = store.get_block(ctx.conn, "stock", "600519", "intraday").data
        assert store.get_block(ctx.conn, "stock", "000001", "quote") is None
    assert q["trade_date"] == "2026-10-30" and len(q["bids"]) == 5
    assert i["trade_date"] == "2026-10-30" and len(i["rows"]) == 2


def test_minute_failure_uses_akshare_fallback(ctx, fake_quotes, monkeypatch):
    _hold(ctx, "stock", "600519", "SH")

    def boom(s, c):
        raise ConnectionError("down")

    monkeypatch.setattr(http_quotes, "fetch_minutes", boom)
    monkeypatch.setattr(service, "_fallback_minutes", lambda s, t: minute_df())
    assert service.refresh_quotes(ctx, TODAY) == 1
    with ctx.lock:
        b = store.get_block(ctx.conn, "stock", "600519", "intraday")
    assert b.source == "akshare"


def test_quotes_skipped_when_network_disabled(ctx, fake_quotes):
    _hold(ctx, "stock", "600519", "SH")
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"network.akshare_enabled": False})
    assert service.refresh_quotes(ctx, TODAY) == 0 and fake_quotes == []


def test_workspace_switch_discards_writes(ctx, monkeypatch):
    _hold(ctx, "stock", "600519", "SH")

    def fq(symbols, client):
        ctx.workspace_id = "other"
        return quote_df(symbols)

    monkeypatch.setattr(http_quotes, "fetch_quotes", fq)
    monkeypatch.setattr(http_quotes, "fetch_minutes", lambda s, c: minute_df())
    assert service.refresh_quotes(ctx, TODAY) == 0
    with ctx.lock:
        assert store.get_block(ctx.conn, "stock", "600519", "quote") is None


def test_refresh_estimates(ctx, monkeypatch):
    _hold(ctx, "fund", "000001", None)
    monkeypatch.setattr(
        akshare_fund, "fetch_estimates",
        lambda: pd.DataFrame(
            {"code": ["000001", "999999"], "estimate": [1.1, 2.0],
             "estimate_pct": [0.5, 1.0], "as_of": ["2026-10-30"] * 2}
        ),
    )
    assert service.refresh_estimates(ctx) == 1
    with ctx.lock:
        d = store.get_block(ctx.conn, "fund", "000001", "estimate").data
    assert d == {"estimate": 1.1, "estimate_pct": 0.5, "as_of": "2026-10-30"}


def test_quotes_api(ctx, client, fake_quotes):
    iid = _hold(ctx, "stock", "600519", "SH")
    assert client.post("/api/quotes/refresh").json()["quotes"] == 1
    lst = client.get("/api/quotes").json()
    assert lst[0]["instrument_id"] == iid and lst[0]["price_kind"] == "realtime" and lst[0]["price"] == 10.0
    q = client.get(f"/api/quotes/{iid}").json()
    assert q["status"] == "ok" and len(q["data"]["bids"]) == 5 and q["fetched_at"]
    i = client.get(f"/api/quotes/{iid}/intraday").json()
    assert i["status"] == "ok" and len(i["data"]["rows"]) == 2
    h = client.get(f"/api/archive/{iid}/holding").json()
    assert Decimal(h[0]["quantity"]) == 100 and client.get("/api/quotes/9999").status_code == 404


def test_quote_api_loading_then_ok(ctx, client, fake_quotes):
    iid = _hold(ctx, "stock", "600519", "SH")
    first = client.get(f"/api/quotes/{iid}").json()
    assert first["status"] == "loading" and first["data"] is None
    service.join_all(10)
    assert fake_quotes == [["sh600519"]]
    again = client.get(f"/api/quotes/{iid}").json()
    assert again["status"] == "ok" and again["data"]["price"] == 10.0
    assert client.get(f"/api/quotes/{iid}/intraday").json()["status"] == "ok"


def test_quote_api_error_state(ctx, client, monkeypatch):
    iid = _hold(ctx, "stock", "600519", "SH")

    def boom(symbols, c):
        raise ConnectionError("tencent down")

    monkeypatch.setattr(http_quotes, "fetch_quotes", boom)
    assert client.get(f"/api/quotes/{iid}").json()["status"] == "loading"
    service.join_all(10)
    r = client.get(f"/api/quotes/{iid}").json()
    assert r["status"] == "error" and "tencent down" in r["error"] and r["data"] is None


def test_quote_api_no_refresh_when_network_off(ctx, client, fake_quotes):
    iid = _hold(ctx, "stock", "600519", "SH")
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"network.akshare_enabled": False})
    r = client.get(f"/api/quotes/{iid}").json()
    assert r["status"] == "error" and r["error"] == "联网取数已在设置中关闭"
    service.join_all(10)
    assert fake_quotes == []


def test_batch_failure_marks_intraday_error(ctx, client, monkeypatch):
    iid = _hold(ctx, "stock", "600519", "SH")

    def boom(symbols, c):
        raise ConnectionError("tencent down")

    monkeypatch.setattr(http_quotes, "fetch_quotes", boom)
    client.get(f"/api/quotes/{iid}")
    service.join_all(10)
    r = client.get(f"/api/quotes/{iid}/intraday").json()
    assert r["status"] == "error" and "tencent down" in r["error"]


def test_quote_api_unknown_and_fund(ctx, client):
    fid = _hold(ctx, "fund", "000001", None)
    assert client.get("/api/quotes/9999").status_code == 404
    assert client.get(f"/api/quotes/{fid}").status_code == 404
    assert client.get(f"/api/quotes/{fid}/intraday").status_code == 404


def test_fallback_minutes_real_mapping_in_lots(monkeypatch):
    import sys
    import types

    raw = pd.DataFrame(
        {
            "day": ["2026-10-29 15:00:00", "2026-10-30 09:31:00", "2026-10-30 09:32:00"],
            "open": [1, 2, 3], "high": [1, 2, 3], "low": [1, 2, 3],
            "close": ["1", "2.5", "2.6"], "volume": ["900", "20000", "30000"],
            "amount": ["1", "50000", "78000"],
        }
    )
    fake = types.SimpleNamespace(stock_zh_a_minute=lambda symbol, period: raw)
    monkeypatch.setitem(sys.modules, "akshare", fake)
    df = service._fallback_minutes("sh600519", TODAY)
    assert list(df["time"]) == ["09:31", "09:32"]
    assert list(df["volume"]) == [200.0, 300.0]  # shares -> lots
    assert list(df["price"]) == [2.5, 2.6] and df.attrs["date"] == "2026-10-30"


def test_malformed_intraday_does_not_abort_others(ctx, fake_quotes, monkeypatch):
    _hold(ctx, "stock", "600519", "SH")
    _hold(ctx, "stock", "000001", "SZ")
    n = {"i": 0}

    def fm(s, c):
        n["i"] += 1
        if n["i"] == 1:
            return pd.DataFrame({"time": ["09:30"]})  # fine frame but force failure below
        return minute_df()

    real = service.to_records
    def flaky(df):
        if "price" not in df.columns:
            raise ValueError("bad frame")
        return real(df)

    monkeypatch.setattr(http_quotes, "fetch_minutes", fm)
    monkeypatch.setattr(service, "to_records", flaky)
    assert service.refresh_quotes(ctx, TODAY) == 2
    with ctx.lock:
        got = [store.get_block(ctx.conn, "stock", c, "intraday") for c in ("600519", "000001")]
    assert sum(b is not None for b in got) == 1
