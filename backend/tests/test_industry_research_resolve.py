import threading
from datetime import date

import pandas as pd
import pytest

from panel.data.source import DataUnavailable
from panel.industry_research import repo, resolve

NAMES = ["半导体", "白酒", "银行", "电力", "煤炭"]


class _Ctx:
    workspace_id = "w1"

    def __init__(self, conn):
        self.conn = conn
        self.lock = threading.RLock()


@pytest.fixture
def ctx(conn, monkeypatch):
    monkeypatch.setattr(resolve.settings_store, "get_all", lambda c: {})
    monkeypatch.setattr(resolve, "fetch_frame",
                        lambda source, fn, settings=None, retries=0, allow_empty=False: fn())
    return _Ctx(conn)


def _research(*inds):
    return pd.DataFrame({"industry": list(inds)})


def _patch(monkeypatch, research=None, profile=None):
    def fr(code):
        if isinstance(research, Exception):
            raise research
        return research if research is not None else pd.DataFrame({"industry": []})

    def fp(code):
        if isinstance(profile, Exception):
            raise profile
        return profile if profile is not None else pd.DataFrame({"industry": []})

    monkeypatch.setattr(resolve.akshare_stock, "fetch_research", fr)
    monkeypatch.setattr(resolve.akshare_stock, "fetch_profile", fp)


def test_stock_matched_from_report_industry(ctx, monkeypatch):
    _patch(monkeypatch, research=_research("", "半导体Ⅱ"))
    out = resolve.stock_industry(ctx, "600000", names=NAMES)
    assert out == {"industry": "半导体", "origin": "report", "source_name": "半导体Ⅱ", "candidates": []}
    assert repo.get_stock_industry(ctx.conn, "600000")["origin"] == "report"


def test_stock_falls_back_to_profile(ctx, monkeypatch):
    _patch(monkeypatch, research=RuntimeError("boom"), profile=pd.DataFrame({"industry": ["白酒"]}))
    out = resolve.stock_industry(ctx, "600001", names=NAMES)
    assert out["industry"] == "白酒" and out["origin"] == "profile"
    assert repo.get_stock_industry(ctx.conn, "600001")["source_name"] == "白酒"


def test_stock_unmatched_returns_none(ctx, monkeypatch):
    _patch(monkeypatch, research=_research("纺织"), profile=pd.DataFrame({"industry": ["服装"]}))
    out = resolve.stock_industry(ctx, "600002", names=NAMES)
    assert out == {"industry": None, "origin": None, "source_name": None, "candidates": NAMES}
    assert repo.get_stock_industry(ctx.conn, "600002") is None


def test_user_choice_not_overwritten(ctx, monkeypatch):
    resolve.choose(ctx, "600003", "银行", names=NAMES)

    def boom(code):
        raise AssertionError("network called")

    monkeypatch.setattr(resolve.akshare_stock, "fetch_research", boom)
    monkeypatch.setattr(resolve.akshare_stock, "fetch_profile", boom)
    out = resolve.stock_industry(ctx, "600003", names=NAMES)
    assert out["industry"] == "银行" and out["origin"] == "user"


def test_choose_rejects_unknown_name(ctx):
    with pytest.raises(ValueError, match="没有这个同花顺行业"):
        resolve.choose(ctx, "600004", "不存在", names=NAMES)


def test_workspace_change_skips_write(ctx, monkeypatch):
    def research(code):
        ctx.workspace_id = "w2"
        return _research("白酒")

    monkeypatch.setattr(resolve.akshare_stock, "fetch_research", research)
    out = resolve.stock_industry(ctx, "600005", names=NAMES)
    assert out["industry"] == "白酒"
    assert repo.get_stock_industry(ctx.conn, "600005") is None


def _holdings(rows):
    return pd.DataFrame([{"stock_code": c, "stock_name": n, "weight_pct": w, "shares": 1,
                          "market_value": 1, "quarter": "2026年3季度股票投资明细"} for c, n, w in rows])


def test_fund_industries_groups_and_unmatched(ctx, monkeypatch):
    rows = [("000001", "甲", 9.1), ("000002", "乙", 8.2), ("000003", "丙", 7.3),
            ("000004", "丁", 6.4), ("000005", "戊", 5.5), ("000006", "己", float("nan"))]
    monkeypatch.setattr(resolve.akshare_fund, "fetch_holdings", lambda c, t: _holdings(rows))
    mapping = {"000001": "半导体", "000002": "半导体", "000003": "白酒", "000004": "银行"}
    monkeypatch.setattr(resolve, "stock_industry",
                        lambda ctx, code, names: {"industry": mapping.get(code)})
    out = resolve.fund_industries(ctx, "110011", names=NAMES, today=date(2026, 11, 15))
    assert out["as_of"] == "2026年3季度股票投资明细"
    assert [i["name"] for i in out["industries"]] == ["半导体", "白酒", "银行"]
    assert out["industries"][0]["weight_pct"] == 17.3
    assert [s["code"] for s in out["industries"][0]["stocks"]] == ["000001", "000002"]
    assert out["unmatched"] == [{"code": "000005", "name": "戊", "weight_pct": 5.5},
                                {"code": "000006", "name": "己", "weight_pct": 0.0}]


def test_fund_stock_timeout_counts_as_unmatched(ctx, monkeypatch):
    rows = [("000001", "甲", 9.0), ("000002", "乙", 8.0)]
    monkeypatch.setattr(resolve.akshare_fund, "fetch_holdings", lambda c, t: _holdings(rows))
    monkeypatch.setattr(resolve, "STOCK_TIMEOUT_S", 0.2)
    release = threading.Event()

    def slow(ctx, code, names):
        if code == "000002":
            release.wait(5)
            return {"industry": "银行"}
        return {"industry": "白酒"}

    monkeypatch.setattr(resolve, "stock_industry", slow)
    try:
        out = resolve.fund_industries(ctx, "110011", names=NAMES, today=date(2026, 11, 15))
    finally:
        release.set()
    assert [i["name"] for i in out["industries"]] == ["白酒"]
    assert [s["code"] for s in out["unmatched"]] == ["000002"]


def test_fund_many_hanging_stocks_bounded(ctx, monkeypatch):
    import time

    rows = [(f"00000{i}", f"股{i}", 9.0 - i) for i in range(1, 7)]
    monkeypatch.setattr(resolve.akshare_fund, "fetch_holdings", lambda c, t: _holdings(rows))
    monkeypatch.setattr(resolve, "STOCK_TIMEOUT_S", 0.3)
    release = threading.Event()

    def hang(ctx, code, names):
        if code == "000001":
            return {"industry": "白酒"}
        release.wait(10)
        return {"industry": "银行"}

    monkeypatch.setattr(resolve, "stock_industry", hang)
    start = time.monotonic()
    try:
        out = resolve.fund_industries(ctx, "110011", names=NAMES, today=date(2026, 11, 15))
    finally:
        release.set()
    assert time.monotonic() - start < 0.3 * 2 + 0.5  # ceil(6/4) = 2 rounds
    assert [i["name"] for i in out["industries"]] == ["白酒"]
    assert len(out["unmatched"]) == 5


def test_fund_holdings_failure_raises(ctx, monkeypatch):
    def bad(source, fn, **k):
        raise DataUnavailable(source, "x")

    monkeypatch.setattr(resolve, "fetch_frame", bad)
    with pytest.raises(DataUnavailable):
        resolve.fund_industries(ctx, "110011", names=NAMES, today=date(2026, 11, 15))
