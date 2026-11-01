import pytest

from panel.instruments import repo as irepo


@pytest.fixture
def stock_id(conn):
    return irepo.add_instrument(conn, "stock", "600519", "贵州茅台", "SH")


@pytest.fixture
def account_id(client):
    return client.get("/api/accounts").json()[0]["id"]


def post(client, stock_id, account_id, type, **kw):
    body = {"instrument_id": stock_id, "account_id": account_id, "type": type}
    body.update(kw)
    return client.post("/api/transactions", json=body)


def buy(client, s, a, q="10", d="2026-01-01", price="1"):
    return post(client, s, a, "BUY", trade_date=d, quantity=q, price=price)


def sell(client, s, a, q, d="2026-01-02"):
    return post(client, s, a, "SELL", trade_date=d, quantity=q, price="1")


def test_accounts_seeded_and_duplicate_409(client):
    names = [a["name"] for a in client.get("/api/accounts").json()]
    assert names == ["东兴证券", "支付宝"]
    r = client.post("/api/accounts", json={"name": "东兴证券"})
    assert r.status_code == 409 and r.json()["message"] == "账户已存在"
    r = client.post("/api/accounts", json={"name": "银行"})
    assert r.status_code == 200 and r.json()["name"] == "银行"


def test_api_rejects_oversell_with_422(client, stock_id, account_id):
    assert buy(client, stock_id, account_id).status_code == 200
    r = sell(client, stock_id, account_id, "11")
    assert r.status_code == 422 and r.json()["message"] == "卖出数量超过持有数量"
    assert len(client.get("/api/transactions").json()) == 1


def test_delete_that_breaks_ledger_rejected(client, stock_id, account_id):
    b = buy(client, stock_id, account_id).json()
    s = sell(client, stock_id, account_id, "10").json()
    r = client.delete(f"/api/transactions/{b['id']}")
    assert r.status_code == 422
    assert client.delete(f"/api/transactions/{s['id']}").status_code == 200
    assert client.delete(f"/api/transactions/{b['id']}").status_code == 200
    assert client.delete(f"/api/transactions/{b['id']}").status_code == 404


def test_numbers_accepted_as_numbers_and_positions_are_strings(
    client, stock_id, account_id
):
    r = post(client, stock_id, account_id, "INITIAL", quantity=1000, price=12.5)
    assert r.status_code == 200 and r.json()["trade_date"] is None
    post(client, stock_id, account_id, "BUY", trade_date="2026-01-05",
         quantity="500", price="10", fee="5", is_dca=True)
    (pos,) = client.get("/api/positions").json()
    assert pos["quantity"] == "1500.0000" and pos["diluted_total"] == "17505.0000"
    assert pos["diluted_unit"] == "11.6700" and pos["account"]["name"] == "东兴证券"
    assert pos["instrument"]["code"] == "600519" and pos["closed"] is False
    txs = client.get("/api/transactions").json()
    assert [t["type"] for t in txs] == ["INITIAL", "BUY"] and txs[1]["is_dca"] is True


def test_closed_position_still_listed(client, stock_id, account_id):
    buy(client, stock_id, account_id)
    sell(client, stock_id, account_id, "10")
    (pos,) = client.get("/api/positions").json()
    assert pos["closed"] is True and pos["diluted_unit"] is None


@pytest.mark.parametrize(
    "type,kw,field",
    [
        ("BUY", {"quantity": "1", "price": "1"}, "trade_date"),
        ("BUY", {"trade_date": "2026-01-01", "price": "1"}, "quantity"),
        ("BUY", {"trade_date": "2026-01-01", "quantity": "0", "price": "1"}, "quantity"),
        ("BUY", {"trade_date": "2026-01-01", "quantity": "1", "price": "-1"}, "price"),
        ("BUY", {"trade_date": "2026-01-01", "quantity": "1", "price": "1", "fee": "-1"}, "fee"),
        ("BUY", {"trade_date": "2026-01-01", "quantity": "x", "price": "1"}, "quantity"),
        ("BUY", {"trade_date": "2026-13-01", "quantity": "1", "price": "1"}, "trade_date"),
        ("INITIAL", {"price": "1"}, "quantity"),
        ("DIVIDEND_CASH", {"trade_date": "2026-01-01"}, "amount"),
        ("DIVIDEND_CASH", {"amount": "5"}, "trade_date"),
        ("DIVIDEND_REINVEST", {"trade_date": "2026-01-01", "quantity": "1"}, "price"),
        ("SPLIT", {"trade_date": "2026-01-01"}, "ratio"),
        ("SPLIT", {"trade_date": "2026-01-01", "ratio": "0"}, "ratio"),
        ("NOPE", {}, "type"),
    ],
)
def test_validation_422(client, stock_id, account_id, type, kw, field):
    r = post(client, stock_id, account_id, type, **kw)
    assert r.status_code == 422 and r.json()["field"] == field and r.json()["message"]


def test_unknown_instrument_or_account_404(client, stock_id, account_id):
    r = buy(client, 9999, account_id)
    assert r.status_code == 404 and r.json()["field"] == "instrument_id"
    r = buy(client, stock_id, 9999)
    assert r.status_code == 404 and r.json()["field"] == "account_id"


def test_dividend_and_split_flow(client, stock_id, account_id):
    buy(client, stock_id, account_id, q="100", price="13")
    post(client, stock_id, account_id, "DIVIDEND_CASH", trade_date="2026-03-01", amount="20")
    post(client, stock_id, account_id, "SPLIT", trade_date="2026-05-01", ratio="1.3")
    (pos,) = client.get("/api/positions").json()
    assert pos["quantity"] == "130.0000" and pos["realized_pnl"] == "20.0000"
    assert pos["diluted_total"] == "1280.0000"


def test_remove_position_deletes_only_that_account(client, stock_id, account_id):
    other = client.get("/api/accounts").json()[1]["id"]
    buy(client, stock_id, account_id, q="10")
    sell(client, stock_id, account_id, "4")
    buy(client, stock_id, other, q="5")
    r = client.delete(f"/api/positions/{stock_id}?account_id={account_id}")
    assert r.status_code == 200 and r.json() == {"ok": True, "deleted": 2}
    left = client.get("/api/transactions").json()
    assert [t["account_id"] for t in left] == [other]
    pos = client.get("/api/positions").json()
    assert [(p["account"]["id"], p["quantity"]) for p in pos] == [(other, "5.0000")]


def test_remove_position_missing_404(client, stock_id, account_id):
    r = client.delete(f"/api/positions/{stock_id}?account_id={account_id}")
    assert r.status_code == 404 and r.json()["message"] == "该账户下没有这个标的的流水"


@pytest.fixture
def fund_id(conn):
    return irepo.add_instrument(conn, "fund", "020553", "南方半导体产业股票发起A", None)


def fund_tx(client, f, a, type, d, amount, shares, fee=None):
    kw = {"trade_date": d, "amount": amount, "quantity": shares}
    if fee is not None:
        kw["fee"] = fee
    return post(client, f, a, type, **kw)


def test_fund_buy_by_amount_and_shares(client, fund_id, account_id):
    r = fund_tx(client, fund_id, account_id, "BUY", "2026-02-03", "2000", "878.77")
    assert r.status_code == 200
    (pos,) = client.get("/api/positions").json()
    assert pos["quantity"] == "878.7700" and pos["diluted_total"] == "2000.0000"


def test_fund_buy_fee_included_in_amount(client, fund_id, account_id):
    fund_tx(client, fund_id, account_id, "BUY", "2026-02-03", "2000", "877.45", fee="3")
    (pos,) = client.get("/api/positions").json()
    assert pos["diluted_total"] == "2000.0000" and pos["avg_total"] == "2000.0000"


def test_fund_several_buys_and_a_sell_at_different_prices(client, fund_id, account_id):
    fund_tx(client, fund_id, account_id, "BUY", "2026-02-03", "2000", "878.77")
    fund_tx(client, fund_id, account_id, "BUY", "2026-03-10", "1000", "400")
    r = fund_tx(client, fund_id, account_id, "SELL", "2026-04-01", "1200", "500", fee="2")
    assert r.status_code == 200
    (pos,) = client.get("/api/positions").json()
    assert pos["quantity"] == "778.7700"
    assert pos["diluted_total"] == "1800.0000"  # 3000 投入 − 1200 到账


def test_fund_buy_amount_must_exceed_fee(client, fund_id, account_id):
    r = fund_tx(client, fund_id, account_id, "BUY", "2026-02-03", "3", "1", fee="3")
    assert r.status_code == 422 and r.json()["field"] == "amount"
    assert r.json()["message"] == "金额必须大于手续费"
