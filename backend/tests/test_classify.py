from panel.instruments.classify import fund_exchange, fund_kind, stock_exchange


def test_classify():
    assert stock_exchange("600519") == "SH" and stock_exchange("300750") == "SZ"
    assert stock_exchange("000001") == "SZ"
    assert stock_exchange("830799") is None and stock_exchange("430047") is None
    assert stock_exchange("920001") is None
    assert fund_kind("510300") == "etf" and fund_kind("159915") == "etf"
    assert fund_kind("560050") == "etf" and fund_kind("588000") == "etf"
    assert fund_kind("000001") == "fund"


def test_fund_exchange():
    assert fund_exchange("510300") == "SH" and fund_exchange("588000") == "SH"
    assert fund_exchange("159915") == "SZ"
    assert fund_exchange("000001") is None
