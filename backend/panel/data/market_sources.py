"""Market-wide adapters for the midday/close reports.

Each function calls one source and returns a DataFrame with fixed English columns;
numeric columns are numeric dtype, money columns named ``*_yi`` are in 亿元. Failures
raise (callers use ``fetch_frame`` / ``call_source``). No DB access, no caching, no retries.

Source units (checked against real data on 2026-11-04):
- Tencent quote field 37 (``amount``): 万元 -> /1e4 = 亿元.
- THS industry summary 总成交额 / 净流入: already 亿元.
- THS fund flow 流入资金 / 流出资金 / 净额: already 亿元.
- Sina concept 总成交额: 元 (unused here, only name/pct/count are returned).
- SSE margin 融资余额: 元 -> /1e8 = 亿元.
"""

import contextlib
import threading
from datetime import date, timedelta

import httpx
import pandas as pd

from panel.data.http_quotes import fetch_quotes

INDICES = (
    ("sh000001", "上证指数"),
    ("sz399001", "深证成指"),
    ("sz399006", "创业板指"),
    ("sh000688", "科创50"),
    ("sh000300", "沪深300"),
    ("sh000852", "中证1000"),
    ("sh000016", "上证50"),
)

# The THS functions run py_mini_racer (V8); concurrent calls crash the process.
_THS_LOCK = threading.Lock()
_THS_LOCK_TIMEOUT = 60  # seconds; AKShare has no request timeout, so a hung call must not block the rest


_ths_local = threading.local()  # .wait: per-thread lock wait set by ths_lock_wait()


@contextlib.contextmanager
def ths_lock_wait(seconds: float):
    """Shorter THS lock wait for the calls made in this thread (user-facing pages)."""
    old = getattr(_ths_local, "wait", None)
    _ths_local.wait = seconds
    try:
        yield
    finally:
        _ths_local.wait = old


@contextlib.contextmanager
def _ths_guard(timeout: float | None = None):
    """timeout: seconds to wait for the lock; default the thread's ths_lock_wait(), else 60."""
    if timeout is None:
        timeout = getattr(_ths_local, "wait", None)
    if timeout is None:
        timeout = _THS_LOCK_TIMEOUT
    if not _THS_LOCK.acquire(timeout=timeout):
        raise RuntimeError("同花顺接口繁忙，稍后重试")
    try:
        yield
    finally:
        _THS_LOCK.release()

_INDEX_COLS = ["symbol", "name", "price", "change", "pct", "amount_yi", "time"]
_BREADTH_COLS = [
    "up", "down", "flat", "limit_up", "limit_down", "real_limit_up",
    "real_limit_down", "suspended", "activity_pct", "as_of",
]
_BREADTH_ITEMS = {
    "up": "上涨",
    "down": "下跌",
    "flat": "平盘",
    "limit_up": "涨停",
    "limit_down": "跌停",
    "real_limit_up": "真实涨停",
    "real_limit_down": "真实跌停",
    "suspended": "停牌",
}
_INDUSTRY_COLS = ["name", "pct", "amount_yi", "net_inflow_yi", "up", "down", "leader", "leader_pct"]
_FLOW_COLS = ["name", "pct", "inflow_yi", "outflow_yi", "net_yi"]
_CONCEPT_COLS = ["name", "pct", "count"]
_ZT_COLS = ["code", "name", "pct", "boards"]
_MARGIN_COLS = ["date", "margin_balance_yi"]


def _num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def _need(raw, columns: list[str], what: str) -> pd.DataFrame:
    if raw is None or raw.empty:
        raise ValueError(f"{what}返回空数据")
    missing = [c for c in columns if c not in raw.columns]
    if missing:
        raise ValueError(f"{what}缺少列 {missing}")
    return raw


def fetch_index_quotes(client: httpx.Client) -> pd.DataFrame:
    raw = fetch_quotes([s for s, _ in INDICES], client)
    if raw.empty:
        raise ValueError("指数行情返回空数据")
    names = dict(INDICES)
    amount = pd.to_numeric(raw["amount"], errors="coerce") / 10000
    df = pd.DataFrame(
        {
            "symbol": raw["symbol"],
            "name": raw["symbol"].map(names).fillna(raw["name"]),
            "price": pd.to_numeric(raw["price"], errors="coerce"),
            "change": pd.to_numeric(raw["change"], errors="coerce"),
            "pct": pd.to_numeric(raw["pct"], errors="coerce"),
            "amount_yi": amount.round(2),
            "time": raw["time"],
        },
        columns=_INDEX_COLS,
    )
    order = {s: i for i, (s, _) in enumerate(INDICES)}
    df = df.sort_values("symbol", key=lambda s: s.map(order), kind="stable")
    return df.reset_index(drop=True)


def fetch_breadth() -> pd.DataFrame:
    import akshare as ak

    raw = _need(ak.stock_market_activity_legu(), ["item", "value"], "涨跌家数")
    values = {str(k).strip(): v for k, v in zip(raw["item"], raw["value"])}
    row: dict = {}
    for column, item in _BREADTH_ITEMS.items():
        if item not in values:
            raise ValueError(f"涨跌家数缺少「{item}」")
        row[column] = pd.to_numeric(values[item], errors="coerce")
    activity = pd.to_numeric(str(values.get("活跃度", "")).replace("%", ""), errors="coerce")
    row["activity_pct"] = activity
    row["as_of"] = str(values.get("统计日期", ""))
    df = pd.DataFrame([row], columns=_BREADTH_COLS)
    for column in _BREADTH_COLS[:-1]:
        df[column] = df[column].astype("float64")
    return df


def fetch_ths_industries() -> pd.DataFrame:
    import akshare as ak

    with _ths_guard():
        raw = ak.stock_board_industry_summary_ths()
    raw = _need(
        raw,
        ["板块", "涨跌幅", "总成交额", "净流入", "上涨家数", "下跌家数", "领涨股", "领涨股-涨跌幅"],
        "同花顺行业板块",
    )
    return pd.DataFrame(
        {
            "name": raw["板块"],
            "pct": _num(raw["涨跌幅"]),
            "amount_yi": _num(raw["总成交额"]),
            "net_inflow_yi": _num(raw["净流入"]),
            "up": _num(raw["上涨家数"]),
            "down": _num(raw["下跌家数"]),
            "leader": raw["领涨股"],
            "leader_pct": _num(raw["领涨股-涨跌幅"]),
        },
        columns=_INDUSTRY_COLS,
    ).reset_index(drop=True)


def fetch_ths_fund_flow() -> pd.DataFrame:
    import akshare as ak

    with _ths_guard():
        raw = ak.stock_fund_flow_industry(symbol="即时")
    raw = _need(raw, ["行业", "行业-涨跌幅", "流入资金", "流出资金", "净额"], "同花顺行业资金流")
    return pd.DataFrame(
        {
            "name": raw["行业"],
            "pct": _num(raw["行业-涨跌幅"]),
            "inflow_yi": _num(raw["流入资金"]),
            "outflow_yi": _num(raw["流出资金"]),
            "net_yi": _num(raw["净额"]),
        },
        columns=_FLOW_COLS,
    ).reset_index(drop=True)


def fetch_sina_concepts() -> pd.DataFrame:
    import akshare as ak

    raw = _need(ak.stock_sector_spot(indicator="概念"), ["板块", "涨跌幅", "公司家数"], "新浪概念板块")
    return pd.DataFrame(
        {"name": raw["板块"], "pct": _num(raw["涨跌幅"]), "count": _num(raw["公司家数"])},
        columns=_CONCEPT_COLS,
    ).reset_index(drop=True)


def fetch_zt_pool(day: date) -> pd.DataFrame:
    import akshare as ak

    raw = _need(
        ak.stock_zt_pool_em(date=day.strftime("%Y%m%d")),
        ["代码", "名称", "涨跌幅", "连板数"],
        "涨停池",
    )
    return pd.DataFrame(
        {
            "code": raw["代码"].astype(str),
            "name": raw["名称"],
            "pct": _num(raw["涨跌幅"]),
            "boards": _num(raw["连板数"]),
        },
        columns=_ZT_COLS,
    ).reset_index(drop=True)


def fetch_margin_sse(day: date) -> pd.DataFrame:
    import akshare as ak

    raw = ak.stock_margin_sse(
        start_date=(day - timedelta(days=10)).strftime("%Y%m%d"),
        end_date=day.strftime("%Y%m%d"),
    )
    raw = _need(raw, ["信用交易日期", "融资余额"], "上交所两融")
    stamp = pd.to_datetime(raw["信用交易日期"].astype(str), format="%Y%m%d", errors="coerce")
    df = pd.DataFrame(
        {"date": stamp.dt.strftime("%Y-%m-%d"), "margin_balance_yi": (_num(raw["融资余额"]) / 1e8).round(2)},
        columns=_MARGIN_COLS,
    )
    df = df.dropna(subset=["date"]).sort_values("date", kind="stable")
    if df.empty:
        raise ValueError("上交所两融没有有效日期")
    return df.reset_index(drop=True)
