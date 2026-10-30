from datetime import date
from decimal import Decimal

from panel.archive import holding
from panel.data import store
from panel.instruments import repo as irepo
from panel.ledger import repo as lrepo
from panel.ledger.positions import Tx

TODAY = date(2026, 10, 30)


def _setup(ctx, kind="stock", code="600519", ex="SH", txs=()):
    ctx.ensure_connection()
    with ctx.lock:
        iid = irepo.add_instrument(ctx.conn, kind, code, "测试", ex)
        acc = lrepo.add_account(ctx.conn, "A")["id"]
        for t in txs:
            lrepo.add_tx(ctx.conn, iid, acc, t)
        ctx.conn.commit()
    return iid


def buy(d, q, p):
    return Tx("BUY", date.fromisoformat(d), Decimal(q), Decimal(p))


def put(ctx, kind, code, name, data):
    with ctx.lock:
        store.put_block(ctx.conn, kind, code, name, data, "t")


def test_holding_metrics_with_realtime_price(ctx):
    iid = _setup(ctx, txs=[buy("2026-10-08", "100", "10")])
    put(ctx, "stock", "600519", "quote", {"price": 12.5, "trade_date": "2026-10-30", "time": "20261030101500"})
    r = holding.compute(ctx.conn, iid, TODAY)[0]
    assert r["price_kind"] == "realtime" and r["price"] == "12.5"
    assert r["market_value"] == "1250.00" and r["floating_pnl"] == "250.00"
    assert r["floating_pnl_pct"] == "25.00"


def test_stale_quote_falls_back_to_kline_close(ctx):
    iid = _setup(ctx, txs=[buy("2026-10-08", "100", "10")])
    put(ctx, "stock", "600519", "quote", {"price": 12.5, "trade_date": "2026-10-29"})
    put(ctx, "stock", "600519", "kline", [{"date": "2026-10-28", "close": 11}, {"date": "2026-10-29", "close": 11.5}])
    r = holding.compute(ctx.conn, iid, TODAY)[0]
    assert r["price_kind"] == "close" and r["price"] == "11.5" and r["price_as_of"] == "2026-10-29"


def test_holding_metrics_without_price(ctx):
    iid = _setup(ctx, txs=[buy("2026-10-08", "100", "10")])
    rows = holding.compute(ctx.conn, iid, TODAY)
    assert rows[0]["price"] is None and rows[0]["floating_pnl"] is None
    assert rows[0]["market_value"] is None and rows[0]["price_kind"] is None


def test_holding_uses_estimate_label_for_fund(ctx):
    fid = _setup(ctx, "fund", "000001", None, [buy("2026-10-08", "1000", "1")])
    put(ctx, "fund", "000001", "nav", [{"date": "2026-10-29", "unit": 1.05}])
    put(ctx, "fund", "000001", "estimate", {"estimate": 1.1, "estimate_pct": 1.0, "as_of": "2026-10-30"})
    r = holding.compute(ctx.conn, fid, TODAY)[0]
    assert r["price_kind"] == "estimate" and r["market_value"] == "1100.00"
    put(ctx, "fund", "000001", "estimate", {"estimate": 1.1, "estimate_pct": 1.0, "as_of": "2026-10-29"})
    r = holding.compute(ctx.conn, fid, TODAY)[0]
    assert r["price_kind"] == "nav" and r["price"] == "1.05"


def test_closed_position_no_market_value(ctx):
    iid = _setup(ctx, txs=[buy("2026-10-08", "100", "10"),
                           Tx("SELL", date(2026, 10, 20), Decimal("100"), Decimal("11"))])
    put(ctx, "stock", "600519", "quote", {"price": 12.5, "trade_date": "2026-10-30"})
    r = holding.compute(ctx.conn, iid, TODAY)[0]
    assert Decimal(r["quantity"]) == 0
    assert r["market_value"] is None and r["floating_pnl"] is None


def test_holding_days(ctx):
    iid = _setup(ctx, txs=[buy("2026-10-08", "100", "10")])
    assert holding.compute(ctx.conn, iid, TODAY)[0]["holding_days"] == 22
