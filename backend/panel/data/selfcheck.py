import time
from functools import partial
from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from panel import net, settings_store
from panel.clock import today_cn
from panel.data import (
    akshare_fund,
    akshare_stock,
    akshare_universe,
    briefing_sources,
    http_quotes,
)
from panel.data.source import DataUnavailable, call_source
from panel.market.calendar import fetch_trade_calendar

_SAMPLE = "600519"
_FUND = "110022"
_ETF = "510300"

def _tencent_quote() -> pd.DataFrame:
    with net.httpx_client(dict(settings_store.DEFAULTS)) as c:
        return http_quotes.fetch_quotes(["sh600519"], c)


def _tencent_minute() -> pd.DataFrame:
    with net.httpx_client(dict(settings_store.DEFAULTS)) as c:
        return http_quotes.fetch_minutes("sh600519", c)


def _usdcny() -> pd.DataFrame:
    with net.httpx_client(dict(settings_store.DEFAULTS)) as c:
        return briefing_sources.fetch_usdcny(c)


def _macro_calendar() -> pd.DataFrame:
    return briefing_sources.fetch_macro_calendar(today_cn())


# name -> zero-arg adapter returning a DataFrame; later phases register more here.
REGISTRY: dict[str, Callable[[], pd.DataFrame]] = {
    "stocks": akshare_universe.fetch_stocks,
    "funds": akshare_universe.fetch_funds,
    "trade_calendar": fetch_trade_calendar,
    "stock_kline": lambda: akshare_stock.fetch_kline(
        _SAMPLE, *akshare_stock.recent_window(10)
    ),
    "minute_kline": lambda: akshare_stock.fetch_minute_kline(_SAMPLE, "stock", "60"),
    "stock_profile": partial(akshare_stock.fetch_profile, _SAMPLE),
    "stock_valuation": partial(akshare_stock.fetch_valuation, _SAMPLE),
    "stock_financials": partial(akshare_stock.fetch_financials, _SAMPLE),
    "stock_news": partial(akshare_stock.fetch_news, _SAMPLE),
    "stock_notices": lambda: akshare_stock.fetch_notices(
        _SAMPLE, *akshare_stock.recent_window(30)
    ),
    "stock_research": partial(akshare_stock.fetch_research, _SAMPLE),
    "index_kline": akshare_stock.fetch_index_kline,
    "fund_nav": partial(akshare_fund.fetch_fund_nav, _FUND),
    "etf_nav": partial(akshare_fund.fetch_etf_nav, _ETF),
    "etf_kline": lambda: akshare_fund.fetch_etf_kline(_ETF, *akshare_stock.recent_window(30)),
    "fund_overview": partial(akshare_fund.fetch_overview, _FUND),
    "fund_ranking": partial(akshare_fund.fetch_ranking, _FUND),
    "fund_holdings": lambda: akshare_fund.fetch_holdings(_FUND, today_cn()),
    "fund_industry": lambda: akshare_fund.fetch_industry(_FUND, today_cn()),
    "fund_managers": akshare_fund.fetch_manager_table,
    "fund_announcements": partial(akshare_fund.fetch_announcements, _FUND),
    "fund_estimates": akshare_fund.fetch_estimates,
    "tencent_quote": _tencent_quote,
    "tencent_minute": _tencent_minute,
    "us_indices": briefing_sources.fetch_us_indices,
    "a50": briefing_sources.fetch_a50,
    "commodities": briefing_sources.fetch_commodities,
    "us10y": briefing_sources.fetch_us10y,
    "usdcny": _usdcny,
    "macro_calendar": _macro_calendar,
    "flash_news": briefing_sources.fetch_flash_news,
}


@dataclass
class CheckResult:
    name: str
    ok: bool
    rows: int
    error: str | None
    elapsed_ms: int


def run(conn, settings: dict, lock=None) -> list[CheckResult]:
    results = []
    for name, fn in list(REGISTRY.items()):
        start = time.monotonic()
        try:
            df = call_source(conn, name, fn, settings=settings, lock=lock)
            ok, rows, error = True, len(df), None
        except DataUnavailable as e:
            ok, rows, error = False, 0, e.reason
        results.append(
            CheckResult(name, ok, rows, error, int((time.monotonic() - start) * 1000))
        )
    return results
