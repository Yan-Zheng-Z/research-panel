"""AKShare fund / ETF adapters: call the source, rename Chinese columns to English,
convert numbers/dates. No DB access, no caching (callers go through call_source)."""

from datetime import date

import pandas as pd

from panel.clock import today_cn
from panel.data.akshare_stock import _dates, _nonempty
from panel.instruments.classify import fund_exchange

_NAV_COLS = ["date", "unit", "acc", "daily_pct"]
_KLINE_COLS = ["date", "open", "high", "low", "close", "volume", "amount", "turnover"]
_OVERVIEW_MAP = {
    "基金全称": "full_name",
    "基金类型": "fund_type",
    "发行日期": "issue_date",
    "成立日期/规模": "inception",
    "净资产规模": "net_assets",
    "份额规模": "shares",
    "基金管理人": "company",
    "基金托管人": "custodian",
    "基金经理人": "managers",
    "成立来分红": "dividends",
    "管理费率": "mgmt_fee",
    "托管费率": "custody_fee",
    "销售服务费率": "sales_fee",
    "最高认购费率": "max_subscribe_fee",
    "业绩比较基准": "benchmark",
    "跟踪标的": "tracking",
}
_RANKING_COLS = ["kind", "period", "return_pct", "max_drawdown_pct", "rank"]
_HOLDINGS_COLS = ["stock_code", "stock_name", "weight_pct", "shares", "market_value", "quarter"]
_INDUSTRY_COLS = ["industry", "weight_pct", "market_value", "as_of"]
_MANAGER_COLS = ["name", "company", "fund_code", "fund_name", "tenure", "aum", "best_return"]
_ANNOUNCE_COLS = ["title", "date", "report_id", "category"]
_ESTIMATE_COLS = ["code", "estimate", "estimate_pct", "as_of"]


def _pct(series: pd.Series) -> pd.Series:
    """'12.34%' -> 12.34; plain numbers pass through; '---' -> NaN."""
    return pd.to_numeric(series.astype(str).str.rstrip("%").str.strip(), errors="coerce")


def _num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def _nav_frame(raw: pd.DataFrame, mapping: dict[str, str]) -> pd.DataFrame:
    df = raw.reindex(columns=list(mapping)).rename(columns=mapping).copy()
    df["date"] = _dates(df["date"])
    for c in df.columns[1:]:
        df[c] = _num(df[c])
    return df


def fetch_fund_nav(code: str) -> pd.DataFrame:
    import akshare as ak

    unit = _nonempty(ak.fund_open_fund_info_em(symbol=code, indicator="单位净值走势"), "单位净值")
    acc = _nonempty(ak.fund_open_fund_info_em(symbol=code, indicator="累计净值走势"), "累计净值")
    u = _nav_frame(unit, {"净值日期": "date", "单位净值": "unit", "日增长率": "daily_pct"})
    a = _nav_frame(acc, {"净值日期": "date", "累计净值": "acc"})
    df = u.merge(a, on="date", how="outer").reindex(columns=_NAV_COLS)
    return df.sort_values("date").reset_index(drop=True)


def fetch_etf_nav(code: str) -> pd.DataFrame:
    import akshare as ak

    today = today_cn()
    start = f"{today.year - 5}0101"
    end = today.strftime("%Y%m%d")
    raw = _nonempty(ak.fund_etf_fund_info_em(fund=code, start_date=start, end_date=end), "ETF净值")
    df = _nav_frame(
        raw,
        {"净值日期": "date", "单位净值": "unit", "累计净值": "acc", "日增长率": "daily_pct"},
    )
    return df.sort_values("date").reset_index(drop=True)


def fetch_etf_kline(code: str, start: str, end: str) -> pd.DataFrame:
    import akshare as ak

    source = "eastmoney"
    try:
        raw = _nonempty(
            ak.fund_etf_hist_em(
                symbol=code, period="daily", start_date=start, end_date=end, adjust="qfq"
            ),
            "东方财富",
        )
        raw = raw.rename(
            columns={
                "日期": "date",
                "开盘": "open",
                "最高": "high",
                "最低": "low",
                "收盘": "close",
                "成交量": "volume",
                "成交额": "amount",
                "换手率": "turnover",
            }
        )
        df = raw.reindex(columns=_KLINE_COLS).copy()
        df["date"] = _dates(df["date"])
    except Exception:
        ex = fund_exchange(code)
        if ex is None:
            raise ValueError(f"不是场内基金代码：{code}")
        source = "sina"
        raw = _nonempty(ak.fund_etf_hist_sina(symbol=ex.lower() + code), "新浪")
        df = raw.reindex(columns=_KLINE_COLS).copy()
        df["date"] = _dates(df["date"])
        lo = pd.to_datetime(start).strftime("%Y-%m-%d")
        hi = pd.to_datetime(end).strftime("%Y-%m-%d")
        df = df[(df["date"] >= lo) & (df["date"] <= hi)]
    for c in _KLINE_COLS[1:]:
        df[c] = _num(df[c]).astype("float64")
    df.attrs["source"] = source
    return df.reset_index(drop=True)


def fetch_overview(code: str) -> pd.DataFrame:
    import akshare as ak

    raw = _nonempty(ak.fund_overview_em(symbol=code), "基金概况")
    df = raw.reindex(columns=list(_OVERVIEW_MAP)).rename(columns=_OVERVIEW_MAP)
    return df.head(1).reset_index(drop=True)


def fetch_ranking(code: str) -> pd.DataFrame:
    import akshare as ak

    raw = _nonempty(ak.fund_individual_achievement_xq(symbol=code), "同类排名")
    mapping = {
        "业绩类型": "kind",
        "周期": "period",
        "本产品区间收益": "return_pct",
        "本产品最大回撒": "max_drawdown_pct",
        "周期收益同类排名": "rank",
    }
    df = raw.reindex(columns=list(mapping)).rename(columns=mapping).copy()
    df["return_pct"] = _pct(df["return_pct"])
    df["max_drawdown_pct"] = _pct(df["max_drawdown_pct"])
    df["period"] = df["period"].astype(str)
    return df[_RANKING_COLS].reset_index(drop=True)


def _by_year(fn, code: str, today: date) -> pd.DataFrame:
    """Try this year, then the previous one. Returns the first non-empty raw frame;
    an empty frame if no call failed but all were empty; raises the last error if
    every call failed."""
    last_exc: Exception | None = None
    ok = False
    for year in (today.year, today.year - 1):
        try:
            raw = fn(symbol=code, date=str(year))
        except Exception as e:
            last_exc = e
            continue
        ok = True
        if raw is not None and not raw.empty:
            return raw
    if not ok and last_exc is not None:
        raise last_exc
    return pd.DataFrame()


def fetch_holdings(code: str, today: date) -> pd.DataFrame:
    import akshare as ak

    raw = _by_year(ak.fund_portfolio_hold_em, code, today)
    if raw.empty:
        return pd.DataFrame(columns=_HOLDINGS_COLS)
    mapping = {
        "股票代码": "stock_code",
        "股票名称": "stock_name",
        "占净值比例": "weight_pct",
        "持股数": "shares",
        "持仓市值": "market_value",
        "季度": "quarter",
    }
    df = raw.reindex(columns=list(mapping)).rename(columns=mapping).copy()
    df = df[df["quarter"] == df["quarter"].max()].copy()
    for c in ("weight_pct", "shares", "market_value"):
        df[c] = _num(df[c])
    return df[_HOLDINGS_COLS].reset_index(drop=True)


def fetch_industry(code: str, today: date) -> pd.DataFrame:
    import akshare as ak

    raw = _by_year(ak.fund_portfolio_industry_allocation_em, code, today)
    if raw.empty:
        return pd.DataFrame(columns=_INDUSTRY_COLS)
    mapping = {
        "行业类别": "industry",
        "占净值比例": "weight_pct",
        "市值": "market_value",
        "截止时间": "as_of",
    }
    df = raw.reindex(columns=list(mapping)).rename(columns=mapping).copy()
    df["as_of"] = _dates(df["as_of"])
    df = df[df["as_of"] == df["as_of"].max()].copy()
    for c in ("weight_pct", "market_value"):
        df[c] = _num(df[c])
    return df[_INDUSTRY_COLS].reset_index(drop=True)


def fetch_manager_table() -> pd.DataFrame:
    import akshare as ak

    raw = _nonempty(ak.fund_manager_em(), "基金经理")
    mapping = {
        "姓名": "name",
        "所属公司": "company",
        "现任基金代码": "fund_code",
        "现任基金": "fund_name",
        "累计从业时间": "tenure",
        "现任基金资产总规模": "aum",
        "现任基金最佳回报": "best_return",
    }
    df = raw.reindex(columns=list(mapping)).rename(columns=mapping).copy()
    df["fund_code"] = df["fund_code"].astype(str).str.zfill(6)
    for c in ("tenure", "aum", "best_return"):
        df[c] = _num(df[c])
    return df[_MANAGER_COLS].reset_index(drop=True)


def fetch_announcements(code: str) -> pd.DataFrame:
    import akshare as ak

    sources = [
        ("定期报告", ak.fund_announcement_report_em),
        ("人事公告", ak.fund_announcement_personnel_em),
    ]
    frames, errors = [], []
    for category, fn in sources:
        try:
            raw = fn(symbol=code)
        except Exception as e:
            errors.append(e)
            continue
        if raw is None or raw.empty:
            continue
        df = (
            raw.rename(columns={"公告标题": "title", "公告日期": "date", "报告ID": "report_id"})
            .reindex(columns=["title", "date", "report_id"])
            .copy()
        )
        df["date"] = _dates(df["date"])
        df["category"] = category
        frames.append(df)
    if len(errors) == len(sources):
        raise errors[-1]
    if not frames:
        return pd.DataFrame(columns=_ANNOUNCE_COLS)
    out = pd.concat(frames, ignore_index=True)
    out = out.sort_values("date", ascending=False, kind="stable").head(100)
    return out[_ANNOUNCE_COLS].reset_index(drop=True)


def _suffix_col(columns, suffix: str):
    for c in columns:
        if str(c).endswith(suffix):
            return c
    raise ValueError(f"估算净值缺少列：{suffix}")


def fetch_estimates() -> pd.DataFrame:
    import akshare as ak

    raw = _nonempty(ak.fund_value_estimation_em(symbol="全部"), "估算净值")
    est_col = _suffix_col(raw.columns, "估算数据-估算值")
    pct_col = _suffix_col(raw.columns, "估算数据-估算增长率")
    as_of = str(est_col).removesuffix("估算数据-估算值").rstrip("-")
    df = pd.DataFrame(
        {
            "code": raw["基金代码"].astype(str).str.zfill(6),
            "estimate": _num(raw[est_col]),
            "estimate_pct": _pct(raw[pct_col]),
            "as_of": as_of,
        }
    )
    return df[_ESTIMATE_COLS].reset_index(drop=True)
