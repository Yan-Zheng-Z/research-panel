import time

import pandas as pd
import pytest

from panel.data import selfcheck
from panel.data.source import DataUnavailable, call_source
from panel.settings_store import DEFAULTS

df = pd.DataFrame({"code": ["1"]})


def test_call_source_disabled_raises(conn):
    with pytest.raises(DataUnavailable) as e:
        call_source(
            conn, "stocks", lambda: df, settings={**DEFAULTS, "network.akshare_enabled": False}
        )
    assert e.value.reason == "联网取数已在设置中关闭"


def test_call_source_retries_then_records_error(conn):
    calls = []

    def boom():
        calls.append(1)
        raise ConnectionError("x")

    with pytest.raises(DataUnavailable):
        call_source(conn, "stocks", boom, settings=DEFAULTS, retries=2, backoff_s=0)
    assert len(calls) == 3
    assert conn.execute("select last_error from source_status where source='stocks'").fetchone()[0]


def test_call_source_success_recorded_and_error_cleared(conn):
    with pytest.raises(DataUnavailable):
        call_source(conn, "s", lambda: 1 / 0, settings=DEFAULTS, retries=0)
    out = call_source(conn, "s", lambda: df, settings=DEFAULTS)
    assert len(out) == 1
    row = conn.execute(
        "select last_success_at, last_error from source_status where source='s'"
    ).fetchone()
    assert row[0] and row[1] is None


def test_call_source_empty_is_failure(conn):
    with pytest.raises(DataUnavailable):
        call_source(conn, "e", lambda: pd.DataFrame(), settings=DEFAULTS, retries=0)


def test_call_source_allow_empty(conn):
    empty = pd.DataFrame(columns=["title"])
    out = call_source(conn, "list", lambda: empty, settings=DEFAULTS, retries=0, allow_empty=True)
    assert len(out) == 0
    assert conn.execute("select last_success_at from source_status where source='list'").fetchone()[0]
    with pytest.raises(DataUnavailable):  # None is still a failure
        call_source(conn, "list", lambda: None, settings=DEFAULTS, retries=0, allow_empty=True)


def test_call_source_min_interval(conn):
    call_source(conn, "r", lambda: df, settings=DEFAULTS)
    t = time.monotonic()
    call_source(conn, "r", lambda: df, settings=DEFAULTS)
    assert time.monotonic() - t >= 0.45


def test_selfcheck_reports_each_adapter(conn, monkeypatch):
    def bad():
        raise RuntimeError("down")

    monkeypatch.setattr(selfcheck, "REGISTRY", {"a": lambda: df, "b": bad})
    monkeypatch.setattr(time, "sleep", lambda s: None)
    res = selfcheck.run(conn, {**DEFAULTS})
    assert [(r.name, r.ok, r.rows) for r in res] == [("a", True, 1), ("b", False, 0)]
    assert "down" in res[1].error


def test_selfcheck_registry_has_phase1_adapters():
    assert set(selfcheck.REGISTRY) == {"stocks", "funds", "trade_calendar", "stock_kline", "minute_kline", "stock_profile", "stock_valuation", "stock_financials", "stock_news", "stock_notices", "stock_research", "index_kline", "fund_nav", "etf_nav", "etf_kline", "fund_overview", "fund_ranking", "fund_holdings", "fund_industry", "fund_managers", "fund_announcements", "fund_estimates", "tencent_quote", "tencent_minute", "us_indices", "a50", "commodities", "us10y", "usdcny", "macro_calendar", "flash_news"}
