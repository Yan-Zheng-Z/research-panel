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
