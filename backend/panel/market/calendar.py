from contextlib import nullcontext
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

import pandas as pd

from panel.data import store
from panel.data.source import call_source

CN_TZ = timezone(timedelta(hours=8))
SOURCE = "trade_calendar"
REFRESH_AFTER = timedelta(days=30)

Session = Literal["pre", "open", "lunch", "post", "closed"]

_MORNING_OPEN, _MORNING_CLOSE = time(9, 30), time(11, 30)
_AFTERNOON_OPEN, _AFTERNOON_CLOSE = time(13, 0), time(15, 0)


def fetch_trade_calendar() -> pd.DataFrame:
    import akshare as ak

    df = ak.tool_trade_date_hist_sina()
    dates = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
    return pd.DataFrame({"trade_date": dates.astype(str).tolist()})


class Calendar:
    def __init__(self, days: set[date] | None):
        self.days = days

    def is_trading_day(self, d: date) -> bool:
        if self.days is None:
            return d.weekday() < 5
        return d in self.days

    def _local(self, now: datetime) -> datetime:
        if now.tzinfo is None:
            return now.replace(tzinfo=CN_TZ)
        return now.astimezone(CN_TZ)

    def session(self, now: datetime) -> Session:
        now = self._local(now)
        if not self.is_trading_day(now.date()):
            return "closed"
        t = now.time()
        if t < _MORNING_OPEN:
            return "pre"
        if t < _MORNING_CLOSE:
            return "open"
        if t < _AFTERNOON_OPEN:
            return "lunch"
        if t < _AFTERNOON_CLOSE:
            return "open"
        return "post"

    def last_trading_day(self, on_or_before: date) -> date:
        d = on_or_before
        for _ in range(400):
            if self.is_trading_day(d):
                return d
            d -= timedelta(days=1)
        raise ValueError("no trading day found")

    def next_open(self, now: datetime) -> datetime:
        now = self._local(now)
        state = self.session(now)
        if state == "pre":
            return datetime.combine(now.date(), _MORNING_OPEN, CN_TZ)
        if state == "lunch":
            return datetime.combine(now.date(), _AFTERNOON_OPEN, CN_TZ)
        d = now.date() + timedelta(days=1)
        for _ in range(400):
            if self.is_trading_day(d):
                return datetime.combine(d, _MORNING_OPEN, CN_TZ)
            d += timedelta(days=1)
        raise ValueError("no trading day found")


def load_calendar(conn, lock=None) -> Calendar:
    with lock or nullcontext():
        block = store.get_block(conn, "market", "", "trade_calendar")
    if block is None or not block.data:
        return Calendar(None)
    return Calendar({date.fromisoformat(s) for s in block.data})


def refresh_calendar(conn, settings: dict, lock=None) -> None:
    """Refresh the cached calendar if missing or older than 30 days."""
    with lock or nullcontext():
        block = store.get_block(conn, "market", "", "trade_calendar")
    if block is not None:
        try:
            age = datetime.now() - datetime.fromisoformat(block.fetched_at)
            if age <= REFRESH_AFTER:
                return
        except ValueError:
            pass
    df = call_source(conn, SOURCE, fetch_trade_calendar, settings=settings, lock=lock)
    days = sorted(set(df["trade_date"].astype(str)))
    with lock or nullcontext():
        store.put_block(conn, "market", "", "trade_calendar", days, SOURCE)
