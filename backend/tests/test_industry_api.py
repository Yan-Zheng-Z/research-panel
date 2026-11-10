import pandas as pd
import pytest

from panel.data import industry_sources, market_sources
from panel.data.source import DataUnavailable

BLOCK_KEYS = {"status", "data", "fetched_at", "source", "error", "last_success_at", "stale"}


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr("panel.data.source.time.sleep", lambda s: None)


def _industries():
    return pd.DataFrame(
        [
            {"name": "半导体", "pct": 10.5, "amount_yi": 2672.3, "net_inflow_yi": 260.7,
             "up": 188, "down": 2, "leader": "京仪装备", "leader_pct": 20.0},
        ]
    )


def _flow():
    return pd.DataFrame(
        [
            {"name": "半导体", "pct": 10.5, "inflow_yi": 900.0, "outflow_yi": 640.0, "net_yi": 260.0},
            {"name": "银行", "pct": 0.1, "inflow_yi": 1.0, "outflow_yi": 2.0, "net_yi": -1.0},
        ]
    )


def _index():
    return pd.DataFrame(
        {"date": ["2026-11-06", "2026-11-09"], "open": [1.0, 2.0], "high": [1.0, 2.0],
         "low": [1.0, 2.0], "close": [1.5, 2.5], "volume": [10.0, 20.0], "amount": [100.0, 200.0]}
    )


def _reports(industries):
    return pd.DataFrame(
        [
            {"date": "2026-11-10", "title": f"报告{i}", "industry": ind, "org": "某证券", "rating": "买入",
             "info_code": f"AP{i}", "pdf_url": f"https://pdf.dfcfw.com/pdf/H3_AP{i}_1.pdf"}
            for i, ind in enumerate(industries)
        ]
    )


def test_industry_list_block_format(client, monkeypatch):
    calls = []

    def fake():
        calls.append(1)
        return _industries()

    monkeypatch.setattr(market_sources, "fetch_ths_industries", fake)
    b = client.get("/api/industry").json()
    assert set(b) == BLOCK_KEYS and b["status"] == "ok" and b["error"] is None
    assert b["fetched_at"] and b["data"][0]["name"] == "半导体"
    assert set(b["data"][0]) >= {"pct", "amount_yi", "net_inflow_yi", "up", "down", "leader", "leader_pct"}
    client.get("/api/industry")
    assert len(calls) == 1  # 60 秒内走缓存


def test_industry_detail_reports_matched_by_name(client, monkeypatch):
    monkeypatch.setattr(industry_sources, "fetch_industry_index", lambda n, s, e: _index())
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", lambda: _flow())
    monkeypatch.setattr(
        industry_sources, "fetch_industry_reports",
        lambda begin, end, page_size=50, page_no=1, client=None: _reports(["半导体", "数字芯片设计", "半导体Ⅱ", "银行", "电力"]),
    )
    r = client.get("/api/industry/半导体").json()
    assert set(r) == {"index", "flow", "reports"}
    for b in r.values():
        assert set(b) == BLOCK_KEYS and b["status"] == "ok"
    assert [x["industry"] for x in r["reports"]["data"]] == ["半导体", "半导体Ⅱ"]
    assert r["reports"]["data"][0]["pdf_url"].startswith("https://pdf.dfcfw.com/")
    assert r["flow"]["data"]["net_yi"] == 260.0
    assert [p["close"] for p in r["index"]["data"]] == [1.5, 2.5]


def test_industry_detail_one_block_failing(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("同花顺挂了")

    monkeypatch.setattr(industry_sources, "fetch_industry_index", boom)
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", lambda: _flow())
    monkeypatch.setattr(
        industry_sources, "fetch_industry_reports",
        lambda begin, end, page_size=50, page_no=1, client=None: _reports(["半导体"]),
    )
    r = client.get("/api/industry/半导体").json()
    assert r["index"]["status"] == "error" and r["index"]["data"] is None and r["index"]["error"]
    assert r["flow"]["status"] == "ok" and r["reports"]["status"] == "ok"
    assert len(r["reports"]["data"]) == 1
