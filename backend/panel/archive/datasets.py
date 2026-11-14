"""Registry of archive datasets per instrument kind.

Each `Spec.fetch` takes an Instrument dict (ruling P3) and calls an adapter. Adapters
are looked up on their module at call time so tests can monkeypatch them.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

import pandas as pd

from panel.data import akshare_fund, akshare_stock
from panel.clock import now_cn_aware

Instrument = dict[str, Any]  # {"id", "kind", "code", "name", "exchange"}

DAY = timedelta(days=1)
WEEK = timedelta(days=7)
MINUTE = timedelta(minutes=5)
KLINE_YEARS = 5
NOTICE_DAYS = 180
INDEX_CODE = "000300"
_SESSIONS = ((time(9, 30), time(11, 30)), (time(13, 0), time(15, 0)))


def now() -> datetime:
    """Beijing time, tz-aware (routes through panel.clock; tests patch the clock)."""
    return now_cn_aware()


def _minute_age() -> timedelta:
    """Intraday bars go stale after 5 minutes during a Beijing weekday session,
    otherwise after a day (Q14: holiday weekdays use the 5-minute age)."""
    t = now()
    in_session = any(start <= t.time() <= end for start, end in _SESSIONS)
    return MINUTE if t.weekday() < 5 and in_session else DAY


def today() -> date:
    return now().date()


def _ymd(d: date) -> str:
    return d.strftime("%Y%m%d")


def _years_back(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year - years)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year - years, day=28)


def _kline_window() -> tuple[str, str]:
    t = today()
    return _ymd(_years_back(t, KLINE_YEARS)), _ymd(t)


def _notice_window() -> tuple[str, str]:
    t = today()
    return _ymd(t - timedelta(days=NOTICE_DAYS)), _ymd(t)


@dataclass(frozen=True)
class Spec:
    name: str
    fetch: Callable[[Instrument], pd.DataFrame]
    max_age: timedelta | Callable[[], timedelta]
    daily: bool
    allow_empty: bool = False  # list datasets: an empty list is valid data ("暂无")

    def current_max_age(self) -> timedelta:
        """Resolve a callable `max_age` (the minute datasets depend on the session)."""
        return self.max_age() if callable(self.max_age) else self.max_age


def _minute_spec(name: str, kind: str, period: str) -> Spec:
    return Spec(
        name,
        lambda i: akshare_stock.fetch_minute_kline(i["code"], kind, period),
        _minute_age,
        True,
    )


def market_instrument(code: str) -> Instrument:
    return {"id": None, "kind": "market", "code": code, "name": "", "exchange": None}


SPECS: dict[str, list[Spec]] = {
    "stock": [
        Spec("profile", lambda i: akshare_stock.fetch_profile(i["code"]), WEEK, False),
        Spec("kline", lambda i: akshare_stock.fetch_kline(i["code"], *_kline_window()), DAY, True),
        _minute_spec("kline_60m", "stock", "60"),
        _minute_spec("kline_30m", "stock", "30"),
        _minute_spec("kline_15m", "stock", "15"),
        _minute_spec("kline_5m", "stock", "5"),
        Spec("valuation", lambda i: akshare_stock.fetch_valuation(i["code"]), DAY, True),
        Spec("financials", lambda i: akshare_stock.fetch_financials(i["code"]), WEEK, False),
        Spec("news", lambda i: akshare_stock.fetch_news(i["code"]), DAY, True, True),
        Spec(
            "notices",
            lambda i: akshare_stock.fetch_notices(i["code"], *_notice_window()),
            DAY,
            True,
            True,
        ),
        Spec("research", lambda i: akshare_stock.fetch_research(i["code"]), WEEK, False, True),
    ],
    "etf": [
        Spec("kline", lambda i: akshare_fund.fetch_etf_kline(i["code"], *_kline_window()), DAY, True),
        _minute_spec("kline_60m", "etf", "60"),
        _minute_spec("kline_30m", "etf", "30"),
        _minute_spec("kline_15m", "etf", "15"),
        _minute_spec("kline_5m", "etf", "5"),
        Spec("nav", lambda i: akshare_fund.fetch_etf_nav(i["code"]), DAY, True),
        Spec("overview", lambda i: akshare_fund.fetch_overview(i["code"]), WEEK, False),
        Spec("holdings", lambda i: akshare_fund.fetch_holdings(i["code"], today()), WEEK, False, True),
        Spec("industry", lambda i: akshare_fund.fetch_industry(i["code"], today()), WEEK, False, True),
        Spec("announcements", lambda i: akshare_fund.fetch_announcements(i["code"]), DAY, True, True),
        Spec("ranking", lambda i: akshare_fund.fetch_ranking(i["code"]), WEEK, False),
    ],
    "fund": [
        Spec("nav", lambda i: akshare_fund.fetch_fund_nav(i["code"]), DAY, True),
        Spec("overview", lambda i: akshare_fund.fetch_overview(i["code"]), WEEK, False),
        Spec("ranking", lambda i: akshare_fund.fetch_ranking(i["code"]), WEEK, False),
        Spec("holdings", lambda i: akshare_fund.fetch_holdings(i["code"], today()), WEEK, False, True),
        Spec("industry", lambda i: akshare_fund.fetch_industry(i["code"], today()), WEEK, False, True),
        Spec("announcements", lambda i: akshare_fund.fetch_announcements(i["code"]), DAY, True, True),
    ],
    # trade_calendar is owned by panel.market.calendar (ruling P2)
    "market": [
        Spec("index_kline", lambda i: akshare_stock.fetch_index_kline("sh" + i["code"]), DAY, True),
        Spec("managers", lambda i: akshare_fund.fetch_manager_table(), DAY, True),
        # code is the full index symbol ("sz399370"), unlike index_kline (Q129)
        Spec("style_index", lambda i: akshare_stock.fetch_index_kline(i["code"]), DAY, True),
    ],
}

# market-level datasets live under these pseudo-instrument codes
MARKET_CODES = {"index_kline": INDEX_CODE, "managers": ""}


def spec_for(kind: str, name: str) -> Spec | None:
    return next((s for s in SPECS.get(kind, []) if s.name == name), None)
