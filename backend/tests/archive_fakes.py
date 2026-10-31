"""Fake adapters for the archive tests (no network)."""

import pandas as pd

from panel.data import akshare_fund, akshare_stock


def kline_frame(n: int = 30, start: str = "2026-09-01") -> pd.DataFrame:
    dates = pd.bdate_range(start, periods=n).strftime("%Y-%m-%d")
    close = [10 + i * 0.1 for i in range(n)]
    return pd.DataFrame(
        {
            "date": dates,
            "open": close,
            "high": [c + 0.2 for c in close],
            "low": [c - 0.2 for c in close],
            "close": close,
            "volume": [float("nan")] * n,  # Tencent fallback has no volume
            "amount": [1000.0] * n,
            "turnover": [0.1] * n,
        }
    )


def minute_frame(n: int = 30, period: str = "60") -> pd.DataFrame:
    dates = pd.date_range("2026-10-30 09:30", periods=n, freq=f"{period}min").strftime(
        "%Y-%m-%d %H:%M"
    )
    close = [10 + i * 0.01 for i in range(n)]
    return pd.DataFrame(
        {
            "date": dates,
            "open": close,
            "high": [c + 0.02 for c in close],
            "low": [c - 0.02 for c in close],
            "close": close,
            "volume": [1000.0] * n,
            "amount": [10000.0] * n,
            "turnover": [None] * n,
        }
    )


def nav_frame(n: int = 30, start: str = "2026-09-01") -> pd.DataFrame:
    dates = pd.bdate_range(start, periods=n).strftime("%Y-%m-%d")
    unit = [1 + i * 0.01 for i in range(n)]
    return pd.DataFrame(
        {"date": dates, "unit": unit, "acc": [u + 0.5 for u in unit], "daily_pct": [0.1] * n}
    )


def _frame(**cols):
    return pd.DataFrame(cols)


FAKES = {
    (akshare_stock, "fetch_profile"): lambda code: _frame(company=["贵州茅台"], industry=["酒"]),
    (akshare_stock, "fetch_kline"): lambda code, start, end: kline_frame(),
    (akshare_stock, "fetch_minute_kline"): lambda code, kind, period: minute_frame(
        period=period
    ),
    (akshare_stock, "fetch_valuation"): lambda code: _frame(date=["2026-10-30"], pe_ttm=[20.0]),
    (akshare_stock, "fetch_financials"): lambda code: _frame(
        category=["常用指标"], indicator=["营业总收入"], period=["2025-12-31"], value=[1.0]
    ),
    (akshare_stock, "fetch_news"): lambda code: _frame(title=["新闻"], url=["u"]),
    (akshare_stock, "fetch_notices"): lambda code, begin, end: _frame(title=["公告"], date=["2026-10-30"]),
    (akshare_stock, "fetch_research"): lambda code: _frame(title=["研报"], pdf_url=["p"]),
    (akshare_stock, "fetch_index_kline"): lambda symbol="sh000300": kline_frame()[["date", "close"]],
    (akshare_fund, "fetch_fund_nav"): lambda code: nav_frame(),
    (akshare_fund, "fetch_etf_nav"): lambda code: nav_frame(),
    (akshare_fund, "fetch_etf_kline"): lambda code, start, end: kline_frame(),
    (akshare_fund, "fetch_overview"): lambda code: _frame(full_name=["某基金"]),
    (akshare_fund, "fetch_ranking"): lambda code: _frame(kind=["阶段业绩"], period=["近1年"]),
    (akshare_fund, "fetch_holdings"): lambda code, today: _frame(stock_code=["600519"]),
    (akshare_fund, "fetch_industry"): lambda code, today: _frame(industry=["制造业"]),
    (akshare_fund, "fetch_announcements"): lambda code: _frame(title=["年报"], date=["2026-03-30"]),
    (akshare_fund, "fetch_manager_table"): lambda: _frame(
        name=["张三", "张三", "李四", "王五"],
        company=["甲基金", "甲基金", "甲基金", "乙基金"],
        fund_code=["510300", "000001", "510300", "000002"],
        fund_name=["沪深300ETF", "某混合", "沪深300ETF", "某债券"],
        tenure=[1000.0, 1000.0, 300.0, 50.0],
        aum=[100.0, 100.0, 20.0, 5.0],
        best_return=[12.0, 12.0, 3.0, 1.0],
    ),
}
