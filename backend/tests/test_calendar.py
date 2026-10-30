from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from panel.market.calendar import (
    CN_TZ,
    Calendar,
    fetch_trade_calendar,
    load_calendar,
    refresh_calendar,
)

CAL = Calendar({date(2026, 10, 30), date(2026, 11, 2)})  # 10-31/11-01 weekend; 10-29 pretend holiday


def at(s):
    return datetime.fromisoformat(s).replace(tzinfo=CN_TZ)


@pytest.mark.parametrize("ts,state", [
    ("2026-10-30T09:00", "pre"), ("2026-10-30T09:30", "open"), ("2026-10-30T11:30", "lunch"),
    ("2026-10-30T12:59", "lunch"), ("2026-10-30T13:00", "open"), ("2026-10-30T14:59", "open"),
    ("2026-10-30T15:00", "post"), ("2026-10-29T10:00", "closed"), ("2026-10-31T10:00", "closed")])
def test_session_states(ts, state):
    assert CAL.session(at(ts)) == state


def test_naive_datetime_is_beijing_time():
    assert CAL.session(datetime(2026, 10, 30, 10, 0)) == "open"


def test_calendar_unavailable_falls_back_to_weekdays():
    c = Calendar(None)
    assert c.is_trading_day(date(2026, 10, 30)) and not c.is_trading_day(date(2026, 10, 31))


def test_last_trading_day_skips_weekend_and_holiday():
    assert CAL.last_trading_day(date(2026, 11, 1)) == date(2026, 10, 30)
    assert CAL.last_trading_day(date(2026, 10, 30)) == date(2026, 10, 30)


def test_next_open():
    assert CAL.next_open(at("2026-10-30T09:00")) == at("2026-10-30T09:30")
    assert CAL.next_open(at("2026-10-30T12:00")) == at("2026-10-30T13:00")
    assert CAL.next_open(at("2026-10-30T10:00")) == at("2026-11-02T09:30")
    assert CAL.next_open(at("2026-10-30T16:00")) == at("2026-11-02T09:30")
    assert CAL.next_open(at("2026-10-31T10:00")) == at("2026-11-02T09:30")


def _fixture_df():
    p = Path(__file__).parent / "fixtures" / "akshare" / "trade_calendar.csv"
    df = pd.read_csv(p, dtype=str)
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date  # akshare returns date objects
    return df


def test_fetch_trade_calendar_normalizes(monkeypatch):
    import akshare as ak

    monkeypatch.setattr(ak, "tool_trade_date_hist_sina", _fixture_df)
    df = fetch_trade_calendar()
    assert df["trade_date"].iloc[0] == "2025-01-02"
    assert isinstance(df["trade_date"].iloc[0], str)


def test_refresh_and_load_calendar(conn, monkeypatch):
    import threading

    import akshare as ak

    lock = threading.RLock()
    calls = []

    def fake():
        calls.append(1)
        return _fixture_df()

    monkeypatch.setattr(ak, "tool_trade_date_hist_sina", fake)
    assert load_calendar(conn, lock).days is None
    refresh_calendar(conn, {}, lock)
    assert len(calls) == 1
    cal = load_calendar(conn, lock)
    assert cal.days is not None and date(2025, 1, 2) in cal.days
    refresh_calendar(conn, {}, lock)  # fresh cache: no network
    assert len(calls) == 1


def test_market_status_endpoint(client):
    r = client.get("/api/market/status").json()
    assert r["calendar"] == "fallback" and r["session"] in {"pre", "open", "lunch", "post", "closed"}
    assert isinstance(r["trading_day"], bool) and r["now"] and r["next_open"]
