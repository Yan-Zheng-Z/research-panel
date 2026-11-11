from datetime import date
from decimal import Decimal

from panel.data import store
from panel.ledger import repo as ledger
from panel.ledger.positions import Tx

BLOCK_KEYS = {"status", "data", "fetched_at", "source", "error", "last_success_at", "stale"}


def _setup(ctx):
    conn = ctx.conn
    cur = conn.execute(
        "INSERT INTO instruments (kind, code, name, exchange) VALUES ('stock','600519','茅台',NULL)"
    )
    conn.commit()
    ledger.add_tx(
        conn, cur.lastrowid, 1,
        Tx(type="BUY", trade_date=date(2026, 11, 1), quantity=Decimal("100"), price=Decimal("10")),
    )
    store.put_block(conn, "stock", "600519", "kline",
                    [{"date": "2026-11-02", "close": 11.0}, {"date": "2026-11-03", "close": 12.0}], "t")
    store.put_block(conn, "stock", "600519", "profile", [{"industry": "食品饮料"}], "t")


def test_portfolio_endpoint_block_format(client, ctx):
    _setup(ctx)
    r = client.get("/api/monitor/portfolio")
    assert r.status_code == 200
    b = r.json()
    assert set(b) == BLOCK_KEYS and b["status"] == "ok" and b["error"] is None
    d = b["data"]
    assert set(d) == {"summary", "series", "allocation"}
    assert d["summary"]["total_value"] == 1200.0
    assert d["series"]["start"] == "2026-11-01"
    assert d["series"]["points"][-1]["value"] == 1200.0
    assert d["allocation"]["by_kind"][0]["name"] == "股票"


def test_portfolio_endpoint_empty(client):
    b = client.get("/api/monitor/portfolio").json()
    assert b["status"] == "ok" and b["data"]["series"]["start"] is None


def test_exposure_endpoint(client, ctx):
    _setup(ctx)
    b = client.get("/api/monitor/exposure").json()
    assert set(b) == BLOCK_KEYS and b["status"] == "ok"
    assert b["data"]["rows"][0]["industry"] == "食品饮料"
    assert b["data"]["rows"][0]["pct"] == 1.0


def test_block_times_come_from_cache(client, ctx):
    _setup(ctx)
    ctx.conn.execute("UPDATE datasets SET fetched_at='2026-01-01T09:00:00' WHERE dataset='kline'")
    ctx.conn.execute("UPDATE datasets SET fetched_at='2026-02-02T09:00:00' WHERE dataset='profile'")
    ctx.conn.commit()
    p = client.get("/api/monitor/portfolio").json()
    assert p["fetched_at"] == "2026-01-01T09:00:00" == p["last_success_at"]
    assert p["stale"] is True
    e = client.get("/api/monitor/exposure").json()
    assert e["fetched_at"] == "2026-02-02T09:00:00" and e["stale"] is False


def test_block_fresh_not_stale(client, ctx):
    _setup(ctx)
    assert client.get("/api/monitor/portfolio").json()["stale"] is False


def _fund(ctx):
    conn = ctx.conn
    cur = conn.execute("INSERT INTO instruments (kind, code, name, exchange) VALUES ('fund','000001','基金A',NULL)")
    conn.commit()
    ledger.add_tx(conn, cur.lastrowid, 1,
                  Tx(type="BUY", trade_date=date(2026, 11, 1), quantity=Decimal("100"), price=Decimal("1")))
    store.put_block(conn, "fund", "000001", "nav", [{"date": "2026-11-02", "unit": 1.1, "acc": 1.1}], "t")
    store.put_block(conn, "fund", "000001", "estimate", {"estimate": 1.2, "estimate_pct": 1.0, "as_of": "2026-11-03 10:00"}, "t")


def test_portfolio_time_ignores_intraday_estimate(client, ctx):
    _fund(ctx)
    ctx.conn.execute("UPDATE datasets SET fetched_at='2026-11-10T21:30:00' WHERE dataset='nav'")
    ctx.conn.execute("UPDATE datasets SET fetched_at='2026-11-03T10:00:00' WHERE dataset='estimate'")
    ctx.conn.commit()
    assert client.get("/api/monitor/portfolio").json()["fetched_at"] == "2026-11-10T21:30:00"


def test_tz_aware_cache_times_do_not_raise(client, ctx):
    _setup(ctx)
    ctx.conn.execute("UPDATE datasets SET fetched_at='2026-01-01T09:00:00+08:00' WHERE dataset='kline'")
    ctx.conn.execute("UPDATE datasets SET fetched_at='2026-01-01T00:30:00+00:00' WHERE dataset='profile'")
    ctx.conn.commit()
    p = client.get("/api/monitor/portfolio")
    assert p.status_code == 200 and p.json()["fetched_at"] == "2026-01-01T09:00:00+08:00"
    assert p.json()["stale"] is True
    e = client.get("/api/monitor/exposure")
    assert e.status_code == 200 and e.json()["fetched_at"] == "2026-01-01T00:30:00+00:00"


def test_portfolio_computes_current_values_once(client, ctx, monkeypatch):
    from panel.monitor import portfolio

    _setup(ctx)
    calls = []
    real = portfolio.current_values
    monkeypatch.setattr(portfolio, "current_values", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert client.get("/api/monitor/portfolio").status_code == 200
    assert len(calls) == 1
