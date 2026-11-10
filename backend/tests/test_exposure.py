from datetime import date
from decimal import Decimal

from panel.data import store
from panel.ledger import repo as ledger
from panel.ledger.positions import Tx
from panel.monitor import exposure

TODAY = date(2026, 11, 5)


def _inst(conn, kind, code, name):
    cur = conn.execute(
        "INSERT INTO instruments (kind, code, name, exchange) VALUES (?,?,?,NULL)", (kind, code, name)
    )
    conn.commit()
    return cur.lastrowid


def _hold(conn, kind, code, name, qty, price, acc=1):
    i = _inst(conn, kind, code, name)
    ledger.add_tx(
        conn, i, acc,
        Tx(type="BUY", trade_date=date(2026, 11, 1), quantity=Decimal(qty), price=Decimal(price)),
    )
    if kind == "fund":
        store.put_block(conn, kind, code, "nav", [{"date": "2026-11-04", "unit": float(price), "acc": float(price)}], "t")
    else:
        store.put_block(conn, kind, code, "kline", [{"date": "2026-11-04", "close": float(price)}], "t")
    return i


def _profile(conn, code, industry):
    store.put_block(conn, "stock", code, "profile", [{"industry": industry}], "t")


def _industry(conn, kind, code, rows):
    store.put_block(conn, kind, code, "industry", rows, "t")


def _by(res):
    return {r["industry"]: r for r in res["rows"]}


def test_stock_counts_own_industry(conn):
    _hold(conn, "stock", "600519", "茅台", "100", "10")
    _profile(conn, "600519", "食品饮料")
    res = exposure.industry_exposure(conn, TODAY)
    assert res["rows"] == [{"industry": "食品饮料", "value": 1000.0, "pct": 1.0}]
    assert res["unknown_value"] == 0 and res["no_data"] == []


def test_fund_split_by_disclosed_weights(conn):
    _hold(conn, "fund", "000001", "基金A", "1000", "1")
    _industry(conn, "fund", "000001", [
        {"industry": "制造业", "weight_pct": 60.0, "as_of": "2026-09-30"},
        {"industry": "金融业", "weight_pct": 40.0, "as_of": "2026-09-30"},
    ])
    res = exposure.industry_exposure(conn, TODAY)
    by = _by(res)
    assert by["制造业"]["value"] == 600.0 and by["制造业"]["pct"] == 0.6
    assert by["金融业"]["value"] == 400.0
    assert [r["industry"] for r in res["rows"]] == ["制造业", "金融业"]
    assert res["as_of"] == "2026-09-30"


def test_undisclosed_remainder_goes_to_other(conn):
    _hold(conn, "fund", "000001", "基金A", "1000", "1")
    _industry(conn, "fund", "000001", [{"industry": "制造业", "weight_pct": 70.0, "as_of": "2026-09-30"}])
    by = _by(exposure.industry_exposure(conn, TODAY))
    assert by["其他/未披露"]["value"] == 300.0 and by["制造业"]["value"] == 700.0


def test_exposure_lists_funds_without_holdings(conn):
    _hold(conn, "fund", "000002", "基金B", "500", "2")
    _hold(conn, "stock", "600519", "茅台", "100", "10")
    _profile(conn, "600519", "食品饮料")
    res = exposure.industry_exposure(conn, TODAY)
    assert res["no_data"] == ["基金B"]
    assert res["unknown_value"] == 1000.0
    assert [r["industry"] for r in res["rows"]] == ["食品饮料"]
    assert res["rows"][0]["pct"] == 0.5


def test_merge_same_industry_from_stock_and_fund(conn):
    _hold(conn, "stock", "600519", "茅台", "100", "10")
    _profile(conn, "600519", "食品饮料")
    _hold(conn, "fund", "000001", "基金A", "1000", "1")
    _industry(conn, "fund", "000001", [
        {"industry": "食品饮料", "weight_pct": 50.0, "as_of": "2026-06-30"},
        {"industry": "食品饮料", "weight_pct": 99.0, "as_of": "2026-03-31"},  # 旧季度不用
    ])
    res = exposure.industry_exposure(conn, TODAY)
    by = _by(res)
    assert by["食品饮料"]["value"] == 1500.0
    assert by["其他/未披露"]["value"] == 500.0
    assert res["as_of"] == "2026-06-30"


def test_weights_over_100_are_scaled_down(conn):
    _hold(conn, "fund", "000001", "基金A", "1000", "1")
    _industry(conn, "fund", "000001", [
        {"industry": "制造业", "weight_pct": 90.0, "as_of": "2026-09-30"},
        {"industry": "金融业", "weight_pct": 30.0, "as_of": "2026-09-30"},
    ])
    res = exposure.industry_exposure(conn, TODAY)
    assert round(sum(r["value"] for r in res["rows"]), 2) == 1000.0
    assert "其他/未披露" not in _by(res)
    assert _by(res)["制造业"]["value"] == 750.0


def test_as_of_is_null_when_only_stocks(conn):
    _hold(conn, "stock", "600519", "茅台", "100", "10")
    _profile(conn, "600519", "食品饮料")
    assert exposure.industry_exposure(conn, TODAY)["as_of"] is None


def test_stock_without_industry_goes_to_no_data(conn):
    _hold(conn, "stock", "600519", "茅台", "100", "10")
    _profile(conn, "600519", "  ")
    res = exposure.industry_exposure(conn, TODAY)
    assert res["rows"] == [] and res["no_data"] == ["茅台"] and res["unknown_value"] == 1000.0


def test_etf_uses_disclosed_weights(conn):
    _hold(conn, "etf", "510300", "沪深300ETF", "1000", "2")
    _industry(conn, "etf", "510300", [{"industry": "金融业", "weight_pct": 100.0, "as_of": "2026-09-30"}])
    res = exposure.industry_exposure(conn, TODAY)
    assert res["rows"] == [{"industry": "金融业", "value": 2000.0, "pct": 1.0}]
    assert res["as_of"] == "2026-09-30"


def test_same_instrument_in_two_accounts_merged(conn):
    i = _hold(conn, "stock", "600519", "茅台", "100", "10")
    ledger.add_tx(conn, i, 2, Tx(type="BUY", trade_date=date(2026, 11, 2), quantity=Decimal("50"), price=Decimal("10")))
    _profile(conn, "600519", "食品饮料")
    res = exposure.industry_exposure(conn, TODAY)
    assert res["rows"] == [{"industry": "食品饮料", "value": 1500.0, "pct": 1.0}]


def test_undated_weight_rows_ignored(conn):
    _hold(conn, "fund", "000001", "基金A", "1000", "1")
    _industry(conn, "fund", "000001", [
        {"industry": "制造业", "weight_pct": 60.0, "as_of": "2026-09-30"},
        {"industry": "金融业", "weight_pct": 40.0},  # 无披露日：不属于最新一期
    ])
    by = _by(exposure.industry_exposure(conn, TODAY))
    assert "金融业" not in by and by["制造业"]["value"] == 600.0
