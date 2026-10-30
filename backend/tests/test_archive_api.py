import pytest

from archive_fakes import FAKES
from panel.archive import service
from panel.data import akshare_stock, source
from panel.instruments import repo


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(source, "MIN_INTERVAL_S", 0)
    monkeypatch.setattr(service, "BACKOFF_S", 0)
    monkeypatch.setattr(service, "RETRIES", 0)
    yield
    service.join_all(10)


@pytest.fixture
def fake_fetch(monkeypatch):
    for (mod, name), fn in FAKES.items():
        monkeypatch.setattr(mod, name, fn)


def _add(ctx, kind, code, name, exchange=None):
    with ctx.lock:
        return repo.add_instrument(ctx.conn, kind, code, name, exchange)


@pytest.fixture
def stock_id(client, ctx):
    return _add(ctx, "stock", "600519", "贵州茅台", "SH")


@pytest.fixture
def etf_id(client, ctx):
    return _add(ctx, "etf", "510300", "沪深300ETF", "SH")


@pytest.fixture
def fund_id(client, ctx):
    return _add(ctx, "fund", "000001", "某混合")


def test_one_dataset_error_does_not_break_archive(ctx, client, stock_id, fake_fetch, monkeypatch):
    def boom(code):
        raise ConnectionError("news down")

    monkeypatch.setattr(akshare_stock, "fetch_news", boom)
    r = client.get(f"/api/archive/{stock_id}").json()
    assert r["instrument"]["code"] == "600519"
    assert set(r["blocks"]) == {"profile", "kline", "valuation", "financials", "news", "notices", "research"}
    assert all(b["status"] == "loading" for b in r["blocks"].values())
    service.join_all(10)
    r = client.get(f"/api/archive/{stock_id}").json()
    assert r["blocks"]["kline"]["status"] == "ok" and r["blocks"]["news"]["status"] == "error"
    assert "news down" in r["blocks"]["news"]["error"]
    assert set(r["blocks"]["kline"]) == {"status", "fetched_at", "stale", "error"}


def test_unknown_instrument_404(client):
    r = client.get("/api/archive/999")
    assert r.status_code == 404 and r.json()["message"] == "标的不存在"
    assert client.get("/api/archive/999/blocks/kline").status_code == 404


def test_kind_without_dataset_404(client, fund_id):
    r = client.get(f"/api/archive/{fund_id}/blocks/research")
    assert r.status_code == 404 and r.json()["message"] == "该标的没有此数据"
    assert client.get(f"/api/archive/{fund_id}/blocks/premium").status_code == 404
    assert client.post(f"/api/archive/{fund_id}/blocks/kline/refresh").status_code == 404


def test_block_refresh_and_kline_resample(client, stock_id, fake_fetch):
    r = client.post(f"/api/archive/{stock_id}/blocks/kline/refresh").json()
    assert r["status"] == "ok" and len(r["data"]) == 30
    day = client.get(f"/api/archive/{stock_id}/blocks/kline").json()
    assert day["data"] == r["data"]
    week = client.get(f"/api/archive/{stock_id}/blocks/kline?period=week").json()
    assert week["status"] == "ok" and len(week["data"]) == 7
    assert week["data"][0]["volume"] is None and week["data"][0]["amount"] == 4000.0
    month = client.get(f"/api/archive/{stock_id}/blocks/kline?period=month").json()
    assert [m["date"][:7] for m in month["data"]] == ["2026-09", "2026-10"]
    assert client.get(f"/api/archive/{stock_id}/blocks/kline?period=year").status_code == 422


def test_stock_metrics_based_on_close(client, stock_id, fake_fetch):
    client.post(f"/api/archive/{stock_id}/blocks/kline/refresh")
    m = client.get(f"/api/archive/{stock_id}/blocks/metrics").json()
    assert m["status"] == "ok" and m["data"]["based_on"] == "kline.close"
    assert set(m["data"]) == {"returns", "max_drawdown", "volatility", "sharpe", "based_on"}
    assert m["data"]["max_drawdown"] == 0 and m["data"]["sharpe"] is not None
    assert set(m["data"]["returns"]) == {"1m", "3m", "1y", "3y", "since_inception"}


def test_derived_block_loading_until_source_ready(client, fund_id, fake_fetch):
    m = client.get(f"/api/archive/{fund_id}/blocks/metrics").json()
    assert m["status"] == "loading" and m["data"] is None
    service.join_all(10)
    m = client.get(f"/api/archive/{fund_id}/blocks/metrics").json()
    assert m["status"] == "ok" and m["data"]["based_on"] == "nav.acc"


def test_derived_refresh_refreshes_dependencies(client, etf_id, fake_fetch):
    p = client.post(f"/api/archive/{etf_id}/blocks/premium/refresh").json()
    assert p["status"] == "ok"
    assert p["data"]["date"] == "2026-10-12"
    assert set(p["data"]) == {"date", "close", "nav", "premium_pct"}


def test_fin_summary_stock_only(client, stock_id, etf_id, fake_fetch):
    s = client.post(f"/api/archive/{stock_id}/blocks/fin_summary/refresh").json()
    assert s["status"] == "ok" and s["data"]["annual"] == [
        {"year": 2025, "revenue": 1.0, "net_profit": None}
    ]
    assert client.get(f"/api/archive/{etf_id}/blocks/fin_summary").status_code == 404


def test_managers_filtered_with_all_current_funds(client, etf_id, stock_id, fake_fetch):
    r = client.post(f"/api/archive/{etf_id}/blocks/managers/refresh").json()
    assert r["status"] == "ok"
    names = [m["name"] for m in r["data"]]
    assert names == ["张三", "李四"]
    zhang = r["data"][0]
    assert zhang["company"] == "甲基金" and zhang["aum"] == 100.0
    assert [f["fund_code"] for f in zhang["funds"]] == ["510300", "000001"]
    assert client.get(f"/api/archive/{stock_id}/blocks/managers").status_code == 404


def test_index_block_is_market_level(ctx, client, stock_id, fund_id, fake_fetch):
    r = client.post(f"/api/archive/{stock_id}/blocks/index/refresh").json()
    assert r["status"] == "ok" and set(r["data"][0]) == {"date", "close"}
    with ctx.lock:
        row = ctx.conn.execute(
            "SELECT kind, code FROM datasets WHERE dataset='index_kline'"
        ).fetchone()
    assert tuple(row) == ("market", "000300")
    assert client.get(f"/api/archive/{fund_id}/blocks/index").json()["status"] == "ok"


def test_refresh_all_is_background(ctx, client, fund_id, fake_fetch):
    assert client.post(f"/api/archive/{fund_id}/refresh").json() == {"ok": True}
    service.join_all(10)
    with ctx.lock:
        got = {r[0] for r in ctx.conn.execute("SELECT dataset FROM datasets")}
    assert {"nav", "overview", "ranking", "holdings", "industry", "announcements"} <= got
    assert {"managers", "index_kline"} <= got


def test_akshare_disabled_api(client, stock_id, fake_fetch):
    client.post(f"/api/archive/{stock_id}/blocks/news/refresh")
    assert client.patch("/api/settings", json={"network.akshare_enabled": False}).status_code == 200
    r = client.post(f"/api/archive/{stock_id}/blocks/news/refresh").json()
    # cached data is still served, with the reason the refresh failed
    assert r["status"] == "ok" and r["data"] and r["error"] == "联网取数已在设置中关闭"
    assert r["last_success_at"] is not None


def test_derived_transform_failure_is_block_error_not_500(client, stock_id, fake_fetch, monkeypatch):
    from panel.archive import metrics

    def boom(rows):
        raise KeyError("营业总收入")  # e.g. upstream renamed a column

    monkeypatch.setattr(metrics, "financial_summary", boom)
    r = client.post(f"/api/archive/{stock_id}/blocks/fin_summary/refresh")
    assert r.status_code == 200
    b = r.json()
    assert b["status"] == "error" and b["data"] is None and "数据处理失败" in b["error"]
    # other blocks are unaffected
    assert client.get(f"/api/archive/{stock_id}/blocks/financials").json()["status"] == "ok"
