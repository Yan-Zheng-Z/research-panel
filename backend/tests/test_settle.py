"""Trading-rule tags (T+0 / T+1 / 场外确认日), user-approved rules 2026-11-03."""

import pytest

from panel.instruments import repo
from panel.instruments.settle import settle, settle_for


def label(kind, name, fund_type):
    return settle(kind, name, fund_type)["label"]


def test_stock_is_t1():
    s = settle("stock", "贵州茅台", None)
    assert s == {"label": "T+1", "t0": False, "hint": "A 股：当天买入，下一交易日才能卖出"}


@pytest.mark.parametrize(
    "name,fund_type",
    [
        ("纳指ETF", "QDII-普通股票"),
        ("中概互联网ETF", "指数型-海外股票"),
        ("国债ETF", "指数型-固收"),
        ("黄金ETF", "商品（不含QDII）"),
        ("银华日利", "货币型-普通货币"),
        ("可转债ETF", "债券型-可转债"),
    ],
)
def test_cross_border_bond_commodity_money_etf_is_t0(name, fund_type):
    s = settle("etf", name, fund_type)
    assert s["label"] == "T+0" and s["t0"] is True
    assert "当天买入当天可卖" in s["hint"]


@pytest.mark.parametrize("name", ["恒生科技ETF", "港股通互联网ETF", "标普500ETF", "日经225ETF"])
def test_etf_name_keywords_catch_mislabelled_cross_border(name):
    # 东方财富可能把港股 ETF 标成"指数型-股票"
    assert label("etf", name, "指数型-股票") == "T+0"


def test_stock_etf_is_t1():
    s = settle("etf", "华泰柏瑞沪深300ETF", "指数型-股票")
    assert s["label"] == "T+1" and s["t0"] is False


def test_etf_unknown_type_without_keyword():
    s = settle("etf", "某某ETF", None)
    assert s["label"] == "T+?" and s["t0"] is False
    assert "未取到基金类型" in s["hint"]


def test_otc_fund_confirm_days():
    assert label("fund", "易方达消费行业股票", "股票型") == "场外·T+1 确认"
    assert label("fund", "广发纳斯达克100指数(QDII)A", "QDII-普通股票") == "场外·T+2 确认"
    assert label("fund", "某QDII基金", None) == "场外·T+2 确认"  # 名称里写了 QDII
    s = settle("fund", "某基金", None)
    assert s["label"] == "场外" and "确认日未知" in s["hint"]
    assert settle("fund", "x", "股票型")["t0"] is False


def test_settle_for_reads_fund_types_then_overview(conn, fixture_frames):
    repo.replace_universe(
        conn, repo.build_rows(*fixture_frames), fund_types=repo.build_fund_types(fixture_frames[1])
    )
    etf = {"kind": "etf", "code": "510300", "name": "华泰柏瑞沪深300ETF"}
    assert settle_for(conn, etf)["label"] == "T+1"
    # 代码表里没有的基金，退回到档案缓存里的基金概况
    from panel.data.store import put_block

    put_block(conn, "fund", "999999", "overview", [{"fund_type": "QDII-普通股票"}], "em")
    otc = {"kind": "fund", "code": "999999", "name": "某基金"}
    assert settle_for(conn, otc)["label"] == "场外·T+2 确认"


def test_positions_watchlist_and_archive_carry_settle(client, conn, fixture_frames):
    from panel.instruments import repo as irepo

    irepo.replace_universe(
        conn, irepo.build_rows(*fixture_frames), fund_types=irepo.build_fund_types(fixture_frames[1])
    )
    etf = irepo.add_instrument(conn, "etf", "510300", "华泰柏瑞沪深300ETF", "SH")
    gold = irepo.add_instrument(conn, "etf", "518880", "黄金ETF", "SH")
    acc = client.get("/api/accounts").json()[0]["id"]
    body = {"instrument_id": etf, "account_id": acc, "type": "BUY",
            "trade_date": "2026-01-02", "quantity": "100", "price": "4"}
    assert client.post("/api/transactions", json=body).status_code == 200
    assert client.post("/api/watchlist", json={"instrument_id": gold}).status_code == 200

    (pos,) = client.get("/api/positions").json()
    assert pos["settle"]["label"] == "T+1"
    (w,) = client.get("/api/watchlist").json()
    assert w["settle"] == {"label": "T+0", "t0": True, "hint": w["settle"]["hint"]}
    assert client.get(f"/api/archive/{gold}").json()["settle"]["label"] == "T+0"
