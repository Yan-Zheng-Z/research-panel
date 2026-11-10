import threading
import time
from datetime import date
from pathlib import Path

import akshare
import httpx
import pandas as pd
import pytest

from panel.data import market_sources

FX = Path(__file__).parent / "fixtures" / "akshare"
TENCENT = Path(__file__).parent / "fixtures" / "tencent"


def _frame(name):
    return pd.read_csv(FX / name, dtype=str)


def _patch(monkeypatch, func, fixture, calls=None):
    def fake(**kw):
        if calls is not None:
            calls[func] = kw
        return _frame(fixture)

    monkeypatch.setattr(akshare, func, fake)


def test_index_quotes_amount_in_yi():
    content = (TENCENT / "index_quotes.txt").read_bytes()
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=content)))
    df = market_sources.fetch_index_quotes(client)
    assert list(df.columns) == ["symbol", "name", "price", "change", "pct", "amount_yi", "time"]
    assert list(df["symbol"]) == [s for s, _ in market_sources.INDICES]
    sh = df[df["symbol"] == "sh000001"].iloc[0]
    assert sh["amount_yi"] == 6543.21
    assert sh["name"] == "上证指数"


def test_breadth_parses_activity(monkeypatch):
    _patch(monkeypatch, "stock_market_activity_legu", "market_activity_legu.csv")
    df = market_sources.fetch_breadth()
    assert list(df.columns) == [
        "up", "down", "flat", "limit_up", "limit_down", "real_limit_up",
        "real_limit_down", "suspended", "activity_pct", "as_of",
    ]
    assert len(df) == 1
    row = df.iloc[0]
    assert row["activity_pct"] == 82.91
    assert row["up"] == 4331
    assert row["as_of"] == "2026-11-04 15:00:00"


def test_ths_industries_columns(monkeypatch):
    _patch(monkeypatch, "stock_board_industry_summary_ths", "market_ths_industry.csv")
    df = market_sources.fetch_ths_industries()
    assert list(df.columns) == ["name", "pct", "amount_yi", "net_inflow_yi", "up", "down", "leader", "leader_pct"]
    assert len(df) == len(_frame("market_ths_industry.csv"))
    assert df["amount_yi"].dtype == "float64"


def test_fund_flow_columns(monkeypatch):
    calls = {}
    _patch(monkeypatch, "stock_fund_flow_industry", "market_ths_fund_flow.csv", calls)
    df = market_sources.fetch_ths_fund_flow()
    assert calls["stock_fund_flow_industry"] == {"symbol": "即时"}
    assert list(df.columns) == ["name", "pct", "inflow_yi", "outflow_yi", "net_yi"]
    assert len(df) == len(_frame("market_ths_fund_flow.csv"))
    assert df["net_yi"].dtype == "float64"


def test_concepts_columns(monkeypatch):
    calls = {}
    _patch(monkeypatch, "stock_sector_spot", "market_sina_concept.csv", calls)
    df = market_sources.fetch_sina_concepts()
    assert calls["stock_sector_spot"] == {"indicator": "概念"}
    assert list(df.columns) == ["name", "pct", "count"]
    assert len(df) == len(_frame("market_sina_concept.csv"))
    assert df["pct"].dtype == "float64"


def test_zt_pool_boards(monkeypatch):
    calls = {}
    _patch(monkeypatch, "stock_zt_pool_em", "market_zt_pool.csv", calls)
    df = market_sources.fetch_zt_pool(date(2026, 11, 4))
    assert calls["stock_zt_pool_em"] == {"date": "20261104"}
    assert list(df.columns) == ["code", "name", "pct", "boards"]
    expected = pd.to_numeric(_frame("market_zt_pool.csv")["连板数"]).max()
    assert df["boards"].max() == expected
    assert df["code"].iloc[0] == "000096"


def test_margin_sse_sorted(monkeypatch):
    calls = {}
    _patch(monkeypatch, "stock_margin_sse", "market_margin_sse.csv", calls)
    day = date(2026, 11, 4)
    df = market_sources.fetch_margin_sse(day)
    assert calls["stock_margin_sse"] == {"start_date": "20261025", "end_date": "20261104"}
    assert list(df.columns) == ["date", "margin_balance_yi"]
    assert list(df["date"]) == sorted(df["date"])
    assert df["date"].iloc[-1] <= day.strftime("%Y-%m-%d")
    assert df["margin_balance_yi"].iloc[-1] == 11766.22


def test_ths_calls_are_serialized(monkeypatch):
    state = {"now": 0, "max": 0}
    guard = threading.Lock()

    def make(fixture):
        def fake(**kw):
            with guard:
                state["now"] += 1
                state["max"] = max(state["max"], state["now"])
            time.sleep(0.2)
            with guard:
                state["now"] -= 1
            return _frame(fixture)

        return fake

    monkeypatch.setattr(akshare, "stock_board_industry_summary_ths", make("market_ths_industry.csv"))
    monkeypatch.setattr(akshare, "stock_fund_flow_industry", make("market_ths_fund_flow.csv"))
    threads = [
        threading.Thread(target=market_sources.fetch_ths_industries),
        threading.Thread(target=market_sources.fetch_ths_fund_flow),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert state["max"] == 1


def test_ths_lock_timeout_gives_chinese_error(monkeypatch):
    monkeypatch.setattr(market_sources, "_THS_LOCK_TIMEOUT", 0.05)
    called = []
    monkeypatch.setattr(akshare, "stock_board_industry_summary_ths", lambda **kw: called.append(1))
    market_sources._THS_LOCK.acquire()
    try:
        with pytest.raises(RuntimeError, match="同花顺接口繁忙"):
            market_sources.fetch_ths_industries()
        with pytest.raises(RuntimeError, match="同花顺接口繁忙"):
            market_sources.fetch_ths_fund_flow()
    finally:
        market_sources._THS_LOCK.release()
    assert called == []


def test_ths_guard_accepts_shorter_wait(monkeypatch):
    called = []
    monkeypatch.setattr(akshare, "stock_board_industry_summary_ths", lambda **kw: called.append(1))
    market_sources._THS_LOCK.acquire()
    try:
        t0 = time.monotonic()
        with pytest.raises(RuntimeError, match="同花顺接口繁忙"):
            with market_sources._ths_guard(timeout=0.05):
                pass
        with market_sources.ths_lock_wait(0.05):
            with pytest.raises(RuntimeError, match="同花顺接口繁忙"):
                market_sources.fetch_ths_industries()
        assert time.monotonic() - t0 < 2.0
    finally:
        market_sources._THS_LOCK.release()
    assert called == []
    assert getattr(market_sources._ths_local, "wait", None) is None  # restored after the block
