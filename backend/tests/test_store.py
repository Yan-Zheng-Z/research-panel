from panel.data import store


def test_put_and_get_block_roundtrip(ctx):
    ctx.ensure_connection()
    at = store.put_block(ctx.conn, "stock", "000001", "kline", [{"date": "2026-10-30", "close": 1.0}], "sina")
    b = store.get_block(ctx.conn, "stock", "000001", "kline")
    assert b.data[0]["close"] == 1.0 and b.fetched_at == at and b.source == "sina"
    assert store.get_block(ctx.conn, "fund", "000001", "kline") is None  # (kind, code) 区分
    store.put_block(ctx.conn, "stock", "000001", "kline", {"x": "中文"}, "tx")
    assert store.get_block(ctx.conn, "stock", "000001", "kline").data == {"x": "中文"}
