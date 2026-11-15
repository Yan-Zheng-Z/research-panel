import threading
from datetime import date, timedelta

import pandas as pd
import pytest

from panel.industry_research import market


class _Ctx:
    conn = object()
    lock = threading.RLock()


TODAY = date(2026, 11, 15)


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(market.settings_store, "get_all", lambda conn: {})
    monkeypatch.setattr(market, "fetch_frame", lambda source, fn, settings=None, retries=0: fn())


def _index(start=TODAY - timedelta(days=400)):
    days = pd.date_range(start, TODAY)
    close = [100 + i * 0.1 for i in range(len(days))]
    return pd.DataFrame({"date": [d.strftime("%Y-%m-%d") for d in days], "close": close})


def _row():
    return {"name": "半导体", "pct": 1.5, "amount_yi": 512.3, "net_inflow_yi": -3.456,
            "up": 80, "down": 20, "leader": "中芯国际", "leader_pct": 5.2}


def _reports():
    d = TODAY.strftime("%Y-%m-%d")
    return [
        {"date": d, "industry": "半导体", "org": "甲证券", "title": "a"},
        {"date": d, "industry": "半导体", "org": "乙证券", "title": "b"},
        {"date": d, "industry": "半导体", "org": "甲证券", "title": "c"},
        {"date": d, "industry": "银行", "org": "丙证券", "title": "d"},
    ]


def _patch_ok(monkeypatch):
    monkeypatch.setattr(market.industry_sources, "fetch_industry_index", lambda n, s, e: _index())
    monkeypatch.setattr(market.service, "board_row", lambda ctx, n: _row())
    monkeypatch.setattr(market.service, "recent_reports", lambda s: _reports())


def test_market_sources_fields_carry_units(monkeypatch):
    _patch_ok(monkeypatch)
    srcs, errs = market.market_sources(
        _Ctx(), "半导体", {"include_market": True, "include_report_heat": True}, today=TODAY
    )
    assert errs == []
    by = {s.title: s for s in srcs}
    assert set(by) == {"板块表现", "当日行情", "研报热度"}
    assert all(s.kind == "data" and s.id == 0 for s in srcs)
    perf = by["板块表现"].fields
    assert perf["近1个月涨跌幅"].endswith("%")
    assert perf["近1年最大回撤"] == "0.00%" or perf["近1年最大回撤"].endswith("%")
    day = by["当日行情"].fields
    assert day["成交额"] == "512.30亿元"
    assert day["净流入"] == "-3.46亿元"
    assert day["领涨股"] == "中芯国际 +5.20%"
    assert day["涨跌幅"] == "1.50%"
    assert day["上涨家数"] == "80"
    assert by["研报热度"].fields == {"研报篇数": "3", "发布机构数": "2"}
    for s in srcs:
        assert all("(" not in k and "（" not in k for k in s.fields)


def test_failed_market_fetch_reports_error_names(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(market.industry_sources, "fetch_industry_index", boom)
    monkeypatch.setattr(market.service, "board_row", boom)
    monkeypatch.setattr(market.service, "recent_reports", boom)
    srcs, errs = market.market_sources(
        _Ctx(), "半导体", {"include_market": True, "include_report_heat": True}, today=TODAY
    )
    assert srcs == []
    assert errs == ["板块表现", "当日行情", "研报热度"]


def test_switches_skip_sources(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("should not be called")

    monkeypatch.setattr(market.industry_sources, "fetch_industry_index", boom)
    monkeypatch.setattr(market.service, "board_row", boom)
    monkeypatch.setattr(market.service, "recent_reports", boom)
    srcs, errs = market.market_sources(
        _Ctx(), "半导体", {"include_market": False, "include_report_heat": False}, today=TODAY
    )
    assert (srcs, errs) == ([], [])


def test_short_series_omits_long_windows(monkeypatch):
    _patch_ok(monkeypatch)
    monkeypatch.setattr(
        market.industry_sources, "fetch_industry_index", lambda n, s, e: _index(TODAY - timedelta(days=45))
    )
    srcs, _ = market.market_sources(_Ctx(), "半导体", {"include_market": True}, today=TODAY)
    perf = {s.title: s for s in srcs}["板块表现"].fields
    assert "近1个月涨跌幅" in perf
    assert "近3个月涨跌幅" not in perf and "近1年涨跌幅" not in perf


def test_performance_exact_values(monkeypatch):
    _patch_ok(monkeypatch)
    # cutoffs: 30d=2026-10-16, 91d=2026-08-16, 365d=2025-11-15; none of those days has a row
    pts = [
        ("2025-11-10", 100), ("2025-12-01", 200), ("2026-03-01", 160), ("2026-08-10", 170),
        ("2026-10-10", 180), ("2026-10-20", 190), ("2026-11-15", 198),
    ]
    df = pd.DataFrame({"date": [p[0] for p in pts], "close": [float(p[1]) for p in pts]})
    monkeypatch.setattr(market.industry_sources, "fetch_industry_index", lambda n, s, e: df)
    srcs, _ = market.market_sources(_Ctx(), "半导体", {"include_market": True}, today=TODAY)
    perf = {s.title: s for s in srcs}["板块表现"].fields
    assert perf == {
        "近1个月涨跌幅": "10.00%",  # 198 vs 180 (2026-10-10, last row on/before the cutoff)
        "近3个月涨跌幅": "16.47%",  # 198 vs 170
        "近1年涨跌幅": "98.00%",  # 198 vs 100 (2025-11-10)
        "近1年最大回撤": "-20.00%",  # 200 -> 160
    }
