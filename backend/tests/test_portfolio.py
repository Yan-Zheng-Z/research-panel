from datetime import date
from decimal import Decimal

import pytest

from panel.data import store
from panel.ledger import repo as ledger
from panel.ledger.positions import Tx
from panel.monitor import portfolio

TODAY = date(2026, 11, 5)


def _inst(conn, kind, code, name):
    cur = conn.execute(
        "INSERT INTO instruments (kind, code, name, exchange) VALUES (?,?,?,NULL)", (kind, code, name)
    )
    conn.commit()
    return cur.lastrowid


def _kline(conn, kind, code, closes):
    rows = [{"date": d, "close": c} for d, c in closes.items()]
    store.put_block(conn, kind, code, "kline", rows, "test")


def _nav(conn, code, unit, pct=None):
    rows = [{"date": d, "unit": u, "acc": u, "daily_pct": (pct or {}).get(d)} for d, u in unit.items()]
    store.put_block(conn, "fund", code, "nav", rows, "test")


def _buy(conn, inst, acc, day, qty, price):
    ledger.add_tx(
        conn, inst, acc,
        Tx(type="BUY", trade_date=date.fromisoformat(day) if day else None,
           quantity=Decimal(qty), price=Decimal(price)),
    )


@pytest.fixture
def stock(conn):
    i = _inst(conn, "stock", "600000", "浦发")
    _kline(conn, "stock", "600000", {
        "2026-11-02": 10.0, "2026-11-03": 11.0, "2026-11-04": 12.0, "2026-11-05": 9.0,
    })
    return i


def test_series_from_buy_date(conn, stock):
    _buy(conn, stock, 1, "2026-11-03", "100", "10")
    s = portfolio.daily_series(conn, TODAY)
    assert s["start"] == date(2026, 11, 3)
    assert [p["date"] for p in s["points"]] == ["2026-11-03", "2026-11-04", "2026-11-05"]
    assert [p["value"] for p in s["points"]] == [1100.0, 1200.0, 900.0]
    assert s["points"][0]["cost"] == 1000.0 and s["points"][0]["pnl"] == 100.0
    assert s["missing"] == []


def test_series_without_trade_date_uses_entry_date(conn, stock):
    conn.execute("INSERT INTO transactions (instrument_id, account_id, type, trade_date, quantity,"
                 " price, created_at) VALUES (?,1,'INITIAL',NULL,'100','10','2026-11-04 10:00:00')", (stock,))
    conn.commit()
    s = portfolio.daily_series(conn, TODAY)
    assert s["start"] == date(2026, 11, 4)
    assert [p["value"] for p in s["points"]] == [1200.0, 900.0]


def test_sell_reduces_holding(conn, stock):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    ledger.add_tx(conn, stock, 1, Tx(type="SELL", trade_date=date(2026, 11, 4),
                                     quantity=Decimal("40"), price=Decimal("12")))
    s = portfolio.daily_series(conn, TODAY)
    assert [p["value"] for p in s["points"]] == [1000.0, 1100.0, 720.0, 540.0]
    assert s["points"][2]["cost"] == 600.0


def test_missing_price_history_uses_cost_and_flags(conn, stock):
    _buy(conn, stock, 1, "2026-11-03", "100", "10")
    nodata = _inst(conn, "fund", "009999", "无数据基金")
    ledger.add_tx(conn, nodata, 2, Tx(type="INITIAL", trade_date=date(2026, 11, 3),
                                      quantity=Decimal("500"), price=Decimal("2")))
    s = portfolio.daily_series(conn, TODAY)
    assert s["missing"] == ["无数据基金"]
    assert [p["value"] for p in s["points"]] == [2100.0, 2200.0, 1900.0]


def test_benchmark_normalized_to_start_value(conn, stock):
    _buy(conn, stock, 1, "2026-11-03", "100", "10")
    store.put_block(conn, "market", "000300", "index_kline", [
        {"date": "2026-11-02", "close": 3900.0}, {"date": "2026-11-03", "close": 4000.0},
        {"date": "2026-11-04", "close": 4400.0}, {"date": "2026-11-05", "close": 3800.0},
    ], "test")
    b = portfolio.daily_series(conn, TODAY)["benchmark"]
    assert [x["date"] for x in b] == ["2026-11-03", "2026-11-04", "2026-11-05"]
    assert [x["value"] for x in b] == [1.0, 1.1, 0.95]


def _setup_two(conn, stock):
    _buy(conn, stock, 1, "2026-11-03", "100", "10")
    fund = _inst(conn, "fund", "000001", "某基金")
    _nav(conn, "000001", {"2026-11-03": 1.0, "2026-11-04": 1.1, "2026-11-05": 1.2},
         {"2026-11-05": 9.0909})
    ledger.add_tx(conn, fund, 2, Tx(type="BUY", trade_date=date(2026, 11, 3),
                                    quantity=Decimal("1000"), price=Decimal("1")))
    store.put_block(conn, "stock", "600000", "quote", {
        "price": 9.0, "prev_close": 12.0, "change": -3.0, "pct": -25.0, "time": "2026-11-05 10:00:00",
    }, "test")


def test_summary_values(conn, stock):
    _setup_two(conn, stock)
    s = portfolio.summary(conn, TODAY)
    # 股票 100*9 + 基金 1000*1.2 = 2100；成本 1000+1000
    assert s["total_value"] == 2100.0
    assert s["total_pnl"] == 100.0 and s["total_pct"] == 0.05
    # 股票 -300；基金净值日涨 1.2-1.1=0.1 → +100
    assert s["today_pnl"] == -200.0
    assert s["today_pct"] == round(-200 / 2300, 4)
    # 曲线 2100, 2300, 2100 → 回撤 2100/2300-1
    assert s["max_drawdown"] == pytest.approx(2100 / 2300 - 1)
    assert s["as_of"] == "2026-11-05"


def test_allocation_by_kind_and_account(conn, stock):
    _setup_two(conn, stock)
    a = portfolio.allocation(conn, TODAY)
    assert a["by_kind"] == [
        {"name": "基金", "value": 1200.0, "pct": 0.5714},
        {"name": "股票", "value": 900.0, "pct": 0.4286},
    ]
    assert [(x["name"], x["value"]) for x in a["by_account"]] == [("支付宝", 1200.0), ("东兴证券", 900.0)]
    cv = portfolio.current_values(conn, TODAY)
    assert {c["price_kind"] for c in cv} == {"quote", "nav"}


def test_partial_sell_is_not_a_drawdown_in_index(conn, stock):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    ledger.add_tx(conn, stock, 1, Tx(type="SELL", trade_date=date(2026, 11, 4),
                                     quantity=Decimal("50"), price=Decimal("12")))
    pts = portfolio.daily_series(conn, date(2026, 11, 4))["points"]
    assert [p["value"] for p in pts] == [1000.0, 1100.0, 600.0]
    assert [p["index"] for p in pts] == [1.0, 1.1, pytest.approx(1.2, abs=1e-6)]
    assert portfolio.summary(conn, date(2026, 11, 4))["max_drawdown"] == 0.0


def test_buy_is_not_a_gain_in_index(conn, stock):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    _buy(conn, stock, 1, "2026-11-03", "100", "11")
    pts = portfolio.daily_series(conn, date(2026, 11, 3))["points"]
    assert [p["value"] for p in pts] == [1000.0, 2200.0]
    assert pts[1]["index"] == pytest.approx(1.1)


def test_benchmark_anchored_on_common_first_date(conn, stock):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    store.put_block(conn, "market", "000300", "index_kline", [
        {"date": "2026-11-04", "close": 4000.0}, {"date": "2026-11-05", "close": 4200.0},
    ], "test")
    s = portfolio.daily_series(conn, TODAY)
    idx = {p["date"]: p["index"] for p in s["points"]}
    assert [b["date"] for b in s["benchmark"]] == ["2026-11-04", "2026-11-05"]
    assert s["benchmark"][0]["value"] == idx["2026-11-04"]
    assert s["benchmark"][1]["value"] == pytest.approx(idx["2026-11-04"] * 1.05, abs=1e-5)


def test_full_sell_then_rebuy_restarts_cost(conn, stock):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    ledger.add_tx(conn, stock, 1, Tx(type="SELL", trade_date=date(2026, 11, 3),
                                     quantity=Decimal("100"), price=Decimal("11")))
    _buy(conn, stock, 1, "2026-11-04", "50", "12")
    pts = portfolio.daily_series(conn, TODAY)["points"]
    assert [p["value"] for p in pts] == [1000.0, 0.0, 600.0, 450.0]
    assert [p["cost"] for p in pts] == [1000.0, 0.0, 600.0, 600.0]
    assert [p["index"] for p in pts] == [1.0, 1.1, 1.1, pytest.approx(0.825, abs=1e-6)]


def _quote_time(conn, stock, t):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    store.put_block(conn, "stock", "600000", "quote", {
        "price": 9.0, "prev_close": 12.0, "change": -3.0, "pct": -25.0, "time": t,
    }, "test")
    return portfolio.summary(conn, TODAY)


def test_compact_quote_time_counts_today(conn, stock):
    assert _quote_time(conn, stock, "20261105100000")["today_pnl"] == -300.0


def test_compact_quote_time_prior_day_is_zero(conn, stock):
    assert _quote_time(conn, stock, "20261104150000")["today_pnl"] == 0.0


def test_cash_dividend_on_nav_fund_is_not_a_loss(conn):
    f = _inst(conn, "fund", "000001", "某基金")
    # ex-dividend on 11-04: unit NAV drops by the 0.1 paid out per unit
    _nav(conn, "000001", {"2026-11-02": 1.0, "2026-11-03": 1.0, "2026-11-04": 0.9, "2026-11-05": 0.9})
    _buy(conn, f, 1, "2026-11-02", "100", "1")
    ledger.add_tx(conn, f, 1, Tx(type="DIVIDEND_CASH", trade_date=date(2026, 11, 4), amount=Decimal("10")))
    pts = portfolio.daily_series(conn, TODAY)["points"]
    assert [p["value"] for p in pts] == [100.0, 100.0, 90.0, 90.0]
    assert [p["index"] for p in pts] == [1.0, 1.0, pytest.approx(1.0), pytest.approx(1.0)]
    assert portfolio.summary(conn, TODAY)["max_drawdown"] == pytest.approx(0.0)


def test_split_on_kline_stock_keeps_index_continuous(conn):
    i = _inst(conn, "stock", "600519", "某股")
    # forward-adjusted (qfq) closes: prices before the 2-for-1 split on 11-04 are already halved
    _kline(conn, "stock", "600519", {"2026-11-02": 5.0, "2026-11-03": 5.5, "2026-11-04": 6.0, "2026-11-05": 6.5})
    _buy(conn, i, 1, "2026-11-02", "100", "10")
    ledger.add_tx(conn, i, 1, Tx(type="SPLIT", trade_date=date(2026, 11, 4), ratio=Decimal("2")))
    pts = portfolio.daily_series(conn, TODAY)["points"]
    assert [p["value"] for p in pts] == [1000.0, 1100.0, 1200.0, 1300.0]
    assert [p["index"] for p in pts] == [1.0, pytest.approx(1.1), pytest.approx(1.2), pytest.approx(1.3)]


def test_daily_series_builds_date_lists_once_per_instrument(conn, stock, monkeypatch):
    other = _inst(conn, "stock", "600001", "另一只")
    _kline(conn, "stock", "600001", {"2026-11-02": 1.0, "2026-11-03": 1.0, "2026-11-04": 1.0, "2026-11-05": 1.0})
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    _buy(conn, other, 1, "2026-11-02", "100", "1")
    store.put_block(conn, "market", "000300", "index_kline", [
        {"date": d, "close": 4000.0} for d in ("2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05")
    ], "test")
    seen = []
    real = portfolio.bisect_right

    def spy(a, x, *args, **kw):
        seen.append(a)  # keep references so ids stay distinct
        return real(a, x, *args, **kw)

    monkeypatch.setattr(portfolio, "bisect_right", spy)
    portfolio.daily_series(conn, TODAY)
    # two instruments (steps + prices each) and the benchmark: not one list per day
    assert len({id(a) for a in seen}) <= 5


def test_rebuy_from_zero_counts_first_day_return(conn, stock):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    ledger.add_tx(conn, stock, 1, Tx(type="SELL", trade_date=date(2026, 11, 3),
                                     quantity=Decimal("100"), price=Decimal("11")))
    _buy(conn, stock, 1, "2026-11-04", "50", "11")  # bought at 11, closed at 12 the same day
    pts = portfolio.daily_series(conn, TODAY)["points"]
    assert [p["index"] for p in pts] == [1.0, 1.1, pytest.approx(1.2, abs=1e-6), pytest.approx(0.9, abs=1e-6)]


def test_live_point_appended_after_last_cached_day(conn, stock):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    store.put_block(conn, "stock", "600000", "quote", {
        "price": 9.9, "prev_close": 9.0, "change": 0.9, "time": "2026-11-06 10:00:00",
    }, "test")
    day = date(2026, 11, 6)
    pts = portfolio.daily_series(conn, day, include_live=True)["points"]
    assert pts[-1]["date"] == "2026-11-06" and pts[-1]["value"] == 990.0
    assert pts[-1]["index"] == pytest.approx(0.99, abs=1e-6)
    assert portfolio.summary(conn, day)["total_value"] == pts[-1]["value"]


def test_no_live_point_without_todays_quote(conn, stock):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    store.put_block(conn, "stock", "600000", "quote", {"price": 9.0, "change": -3.0, "time": "2026-11-05 15:00:00"}, "test")
    pts = portfolio.daily_series(conn, date(2026, 11, 7), include_live=True)["points"]  # weekend: no quote today
    assert pts[-1]["date"] == "2026-11-05"


def test_etf_without_kline_falls_back_to_nav(conn):
    e = _inst(conn, "etf", "510300", "沪深300ETF")
    store.put_block(conn, "etf", "510300", "nav", [
        {"date": "2026-11-04", "unit": 4.0, "acc": 4.0}, {"date": "2026-11-05", "unit": 4.4, "acc": 4.4},
    ], "test")
    _buy(conn, e, 1, "2026-11-04", "100", "4")
    pts = portfolio.daily_series(conn, TODAY)["points"]
    assert [p["value"] for p in pts] == [400.0, 440.0]
    assert portfolio.summary(conn, TODAY)["total_value"] == 440.0


def test_holding_without_history_reaches_summary_and_allocation(conn):
    f = _inst(conn, "fund", "009999", "无数据基金")
    _buy(conn, f, 1, "2026-11-03", "100", "2")
    s = portfolio.summary(conn, TODAY)
    assert s["total_value"] == 200.0 and s["total_pnl"] == 0.0
    a = portfolio.allocation(conn, TODAY)
    assert a["by_kind"] == [{"name": "基金", "value": 200.0, "pct": 1.0}]
    assert portfolio.daily_series(conn, TODAY)["missing"] == ["无数据基金"]


def test_empty_ledger(conn):
    s = portfolio.summary(conn, TODAY)
    assert s["total_value"] == 0 and s["today_pct"] is None and s["total_pct"] is None
    assert s["max_drawdown"] is None
    assert portfolio.allocation(conn, TODAY) == {"by_kind": [], "by_account": []}
    assert portfolio.daily_series(conn, TODAY)["points"] == []


def _live_quote(conn, code, price, day="2026-11-06", kind="stock"):
    store.put_block(conn, kind, code, "quote", {"price": price, "change": 0.1, "time": f"{day} 10:00:00"}, "test")


def test_live_point_only_when_asked(conn, stock):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    _live_quote(conn, "600000", 9.9)
    day = date(2026, 11, 6)
    assert portfolio.daily_series(conn, day)["points"][-1]["date"] == "2026-11-05"  # alerts / reports
    assert portfolio.daily_series(conn, day, include_live=True)["points"][-1]["date"] == "2026-11-06"


def test_live_point_values_holdings_like_the_curve(conn, stock):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    _live_quote(conn, "600000", 9.9)
    nokline = _inst(conn, "stock", "600009", "无K线")
    _buy(conn, nokline, 1, "2026-11-02", "100", "5")
    _live_quote(conn, "600009", 50.0)  # quote only: the curve values it at cost, so must the live point
    pts = portfolio.daily_series(conn, date(2026, 11, 6), include_live=True)["points"]
    assert pts[-2]["value"] == 900.0 + 500.0
    assert pts[-1]["date"] == "2026-11-06" and pts[-1]["value"] == 990.0 + 500.0


def test_no_live_point_when_etf_curve_uses_nav(conn):
    e = _inst(conn, "etf", "510300", "沪深300ETF")
    store.put_block(conn, "etf", "510300", "nav", [
        {"date": "2026-11-04", "unit": 4.0, "acc": 4.0}, {"date": "2026-11-05", "unit": 4.4, "acc": 4.4},
    ], "test")
    _buy(conn, e, 1, "2026-11-04", "100", "4")
    _live_quote(conn, "510300", 5.0, kind="etf")  # market price vs NAV: different pricing, no fake jump
    pts = portfolio.daily_series(conn, date(2026, 11, 6), include_live=True)["points"]
    assert pts[-1]["date"] == "2026-11-05"


def test_no_live_point_on_non_trading_day(conn, stock):
    _buy(conn, stock, 1, "2026-11-02", "100", "10")
    _live_quote(conn, "600000", 9.9)
    store.put_block(conn, "market", "", "trade_calendar",
                    ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-09"], "test")  # 11-06 closed
    pts = portfolio.daily_series(conn, date(2026, 11, 6), include_live=True)["points"]
    assert pts[-1]["date"] == "2026-11-05"
