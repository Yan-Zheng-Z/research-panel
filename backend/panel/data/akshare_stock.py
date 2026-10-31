"""AKShare stock adapters: call the source, rename Chinese columns to English,
convert numbers/dates. No DB access, no caching (callers go through call_source)."""

from datetime import timedelta
from typing import Literal

import pandas as pd

from panel.clock import today_cn
from panel.instruments.classify import fund_exchange, stock_exchange

_KLINE_COLS = ["date", "open", "high", "low", "close", "volume", "amount", "turnover"]
_MINUTE_PERIODS = ("60", "30", "15", "5")


def _prefixed(code: str) -> str:
    ex = stock_exchange(code)
    if ex is None:
        raise ValueError(f"不支持的股票代码：{code}")
    return ex.lower() + code


def _dates(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series, errors="coerce").dt.strftime("%Y-%m-%d")


def _nonempty(raw, label: str):
    if raw is None or raw.empty:
        raise ValueError(f"{label}返回空数据")
    return raw


def recent_window(days: int) -> tuple[str, str]:
    """(start, end) as YYYYMMDD ending today; used by selfcheck."""
    today = today_cn()
    return (today - timedelta(days=days)).strftime("%Y%m%d"), today.strftime("%Y%m%d")


def fetch_profile(code: str) -> pd.DataFrame:
    import akshare as ak

    raw = ak.stock_profile_cninfo(symbol=code)
    mapping = {
        "公司名称": "company",
        "所属行业": "industry",
        "所属市场": "market",
        "上市日期": "listed_date",
        "主营业务": "main_business",
        "入选指数": "indices",
    }
    df = raw[list(mapping)].rename(columns=mapping).head(1).copy()
    df["listed_date"] = _dates(df["listed_date"])
    return df.reset_index(drop=True)


def fetch_kline(code: str, start: str, end: str) -> pd.DataFrame:
    import akshare as ak

    symbol = _prefixed(code)
    source = "sina"
    try:
        raw = _nonempty(
            ak.stock_zh_a_daily(symbol=symbol, start_date=start, end_date=end, adjust="qfq"),
            "新浪",
        )
    except Exception:
        source = "tencent"
        raw = _nonempty(
            ak.stock_zh_a_hist_tx(symbol=symbol, start_date=start, end_date=end, adjust="qfq"),
            "腾讯",
        )
    df = raw.reindex(columns=_KLINE_COLS).copy()
    df["date"] = _dates(df["date"])
    for c in _KLINE_COLS[1:]:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    df.attrs["source"] = source
    return df.reset_index(drop=True)


def fetch_minute_kline(
    code: str, kind: Literal["stock", "etf"], period: Literal["60", "30", "15", "5"]
) -> pd.DataFrame:
    """Sina intraday bars; `date` is YYYY-MM-DD HH:MM, turnover is always None."""
    import akshare as ak

    if period not in _MINUTE_PERIODS:
        raise ValueError(f"不支持的分钟周期：{period}")
    if kind == "stock":
        symbol, adjust = _prefixed(code), "qfq"
    elif kind == "etf":
        exchange = fund_exchange(code)
        if exchange is None:
            raise ValueError(f"不是场内基金代码：{code}")
        symbol, adjust = exchange.lower() + code, ""
    else:
        raise ValueError(f"不支持的标的类型：{kind}")
    raw = _nonempty(
        ak.stock_zh_a_minute(symbol=symbol, period=period, adjust=adjust), "新浪"
    )
    df = raw.rename(columns={"day": "date"}).reindex(columns=_KLINE_COLS).copy()
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d %H:%M")
    for c in _KLINE_COLS[1:]:
        df[c] = (
            None
            if c == "turnover"
            else pd.to_numeric(df[c], errors="coerce").astype("float64")
        )
    df.attrs["source"] = "sina"
    return df.reset_index(drop=True)


def fetch_valuation(code: str) -> pd.DataFrame:
    import akshare as ak

    raw = ak.stock_value_em(symbol=code)
    mapping = {
        "数据日期": "date",
        "当日收盘价": "close",
        "当日涨跌幅": "pct",
        "总市值": "total_mv",
        "流通市值": "float_mv",
        "PE(TTM)": "pe_ttm",
        "PE(静)": "pe_static",
        "市净率": "pb",
    }
    df = raw[list(mapping)].rename(columns=mapping).copy()
    df["date"] = _dates(df["date"])
    for c in df.columns[1:]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.reset_index(drop=True)


def fetch_financials(code: str) -> pd.DataFrame:
    import akshare as ak

    raw = ak.stock_financial_abstract(symbol=code)
    period_cols = [c for c in raw.columns if str(c).isdigit() and len(str(c)) == 8]
    long = raw.melt(
        id_vars=["选项", "指标"],
        value_vars=period_cols,
        var_name="period",
        value_name="value",
    ).rename(columns={"选项": "category", "指标": "indicator"})
    long["period"] = _dates(long["period"].astype(str))
    long["value"] = pd.to_numeric(long["value"], errors="coerce")
    long = long.dropna(subset=["value"])
    return long[["category", "indicator", "period", "value"]].reset_index(drop=True)


def fetch_news(code: str) -> pd.DataFrame:
    import akshare as ak

    raw = ak.stock_news_em(symbol=code)
    mapping = {
        "新闻标题": "title",
        "新闻内容": "content",
        "发布时间": "published_at",
        "文章来源": "source",
        "新闻链接": "url",
    }
    df = raw[list(mapping)].rename(columns=mapping).copy()
    df["published_at"] = df["published_at"].astype(str)
    return df.sort_values("published_at", ascending=False).reset_index(drop=True)


def fetch_notices(code: str, begin: str, end: str) -> pd.DataFrame:
    import akshare as ak

    cols = ["title", "type", "date", "url"]
    try:
        raw = ak.stock_individual_notice_report(
            security=code, symbol="全部", begin_date=begin, end_date=end
        )
    except KeyError:
        # AKShare raises KeyError('代码') when the window holds no notices.
        return pd.DataFrame(columns=cols)
    mapping = {"公告标题": "title", "公告类型": "type", "公告日期": "date", "网址": "url"}
    df = raw[list(mapping)].rename(columns=mapping).copy()
    df["date"] = _dates(df["date"])
    return df.sort_values("date", ascending=False).reset_index(drop=True)


def fetch_research(code: str) -> pd.DataFrame:
    import akshare as ak

    raw = ak.stock_research_report_em(symbol=code)
    mapping = {
        "报告名称": "title",
        "东财评级": "rating",
        "机构": "org",
        "日期": "date",
        "报告PDF链接": "pdf_url",
        "行业": "industry",
    }
    df = raw[list(mapping)].rename(columns=mapping).copy()
    df["date"] = _dates(df["date"])
    return df.sort_values("date", ascending=False).head(50).reset_index(drop=True)


def fetch_index_kline(symbol: str = "sh000300") -> pd.DataFrame:
    import akshare as ak

    source = "sina"
    try:
        raw = _nonempty(ak.stock_zh_index_daily(symbol=symbol), "新浪")
    except Exception:
        source = "tencent"
        raw = _nonempty(
            ak.stock_zh_index_daily_tx(
                symbol=symbol,
                start_date="20000101",
                end_date=today_cn().strftime("%Y%m%d"),
            ),
            "腾讯",
        )
    df = raw[["date", "close"]].copy()
    df["date"] = _dates(df["date"])
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df.attrs["source"] = source
    return df.reset_index(drop=True)
