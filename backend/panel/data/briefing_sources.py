"""Briefing adapters: overnight markets, macro calendar and flash news.

Each function calls one source and returns a DataFrame with fixed English columns;
numeric columns are numeric dtype and timestamps are Beijing-time strings. Failures
raise (callers use ``fetch_frame`` / ``call_source`` to record them per source).
No DB access, no caching, no retries here.
"""

import re
from datetime import date, timedelta

import httpx
import pandas as pd

from panel.clock import today_cn

US_INDICES = ((".DJI", "道琼斯"), (".IXIC", "纳斯达克"), (".INX", "标普 500"))
FX_URL = "https://qt.gtimg.cn/q=fxUSDCNY"

_US_INDEX_COLS = ["name", "symbol", "date", "close", "change", "pct"]
_A50_COLS = ["name", "date", "close", "change", "pct"]
_COMMODITY_COLS = ["name", "price", "change", "pct", "time"]
_US10Y_COLS = ["name", "date", "value", "change_bp"]
_FX_COLS = ["name", "price", "change", "pct", "time"]
_MACRO_COLS = ["time", "region", "event", "actual", "forecast", "previous", "importance"]
_FLASH_COLS = ["title", "content", "time", "source", "url"]

# Real Baidu data uses 1/2/3; the word forms are accepted in case the source changes.
_IMPORTANCE_WORDS = {
    "高": 3,
    "中": 2,
    "低": 1,
    "重要": 3,
    "一般": 2,
    "次要": 1,
}

_FX_LINE = re.compile(r'v_fxUSDCNY="([^"]*)"')


def _num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def _clean(value) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip()
    return text or None


def _float(value) -> float | None:
    text = _clean(value)
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _date_text(value) -> str:
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return str(value)
    return parsed.strftime("%Y-%m-%d")


def _minutes(value) -> str:
    parsed = pd.to_datetime(value, errors="coerce")
    return "" if pd.isna(parsed) else parsed.strftime("%Y-%m-%d %H:%M")


def _trend(last, prev) -> tuple[float, float]:
    last, prev = float(last), float(prev)
    if not prev:
        raise ValueError("上一行收盘价为 0，无法计算涨跌幅")
    change = last - prev
    return round(change, 2), round(change / prev * 100, 2)


def _last_two(raw: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    prev = raw.iloc[-2]
    last = raw.iloc[-1]
    return prev, last


def fetch_us_indices() -> pd.DataFrame:
    import akshare as ak

    rows = []
    for symbol, name in US_INDICES:
        raw = ak.index_us_stock_sina(symbol=symbol)
        if raw is None or len(raw) < 2:
            raise ValueError(f"{name}日线不足两行")
        prev, last = _last_two(raw)
        change, pct = _trend(last["close"], prev["close"])
        rows.append(
            {
                "name": name,
                "symbol": symbol,
                "date": _date_text(last["date"]),
                "close": float(last["close"]),
                "change": change,
                "pct": pct,
            }
        )
    df = pd.DataFrame(rows, columns=_US_INDEX_COLS)
    df["close"] = df["close"].astype("float64")
    df["change"] = df["change"].astype("float64")
    df["pct"] = df["pct"].astype("float64")
    return df


def fetch_a50() -> pd.DataFrame:
    import akshare as ak

    raw = ak.futures_foreign_hist(symbol="CHA50CFD")
    if raw is None or len(raw) < 2:
        raise ValueError("富时中国A50期货日线不足两行")
    prev, last = _last_two(raw)
    change, pct = _trend(last["close"], prev["close"])
    df = pd.DataFrame(
        [
            {
                "name": "富时中国A50期货",
                "date": _date_text(last["date"]),
                "close": float(last["close"]),
                "change": change,
                "pct": pct,
            }
        ],
        columns=_A50_COLS,
    )
    df["close"] = df["close"].astype("float64")
    df["change"] = df["change"].astype("float64")
    df["pct"] = df["pct"].astype("float64")
    return df


def fetch_commodities() -> pd.DataFrame:
    import akshare as ak

    raw = ak.futures_foreign_commodity_realtime(symbol=["GC", "CL"])
    if raw is None or raw.empty:
        raise ValueError("黄金、原油行情返回空数据")
    rows = []
    for _, r in raw.iterrows():
        day = _date_text(r.get("日期"))
        clock = _clean(r.get("行情时间")) or ""
        rows.append(
            {
                "name": _clean(r.get("名称")) or "",
                "price": _float(r.get("最新价")),
                "change": _round(_float(r.get("涨跌额")), 2),
                "pct": _round(_float(r.get("涨跌幅")), 2),
                "time": f"{day} {clock[:5]}".strip() if day else clock[:5],
            }
        )
    df = pd.DataFrame(rows, columns=_COMMODITY_COLS)
    df["price"] = df["price"].astype("float64")
    df["change"] = df["change"].astype("float64")
    df["pct"] = df["pct"].astype("float64")
    return df


def _round(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


def fetch_us10y() -> pd.DataFrame:
    import akshare as ak

    start = (today_cn() - timedelta(days=400)).strftime("%Y%m%d")
    raw = ak.bond_zh_us_rate(start_date=start)
    if raw is None or raw.empty:
        raise ValueError("美债收益率返回空数据")
    df = raw.reindex(columns=["日期", "美国国债收益率10年"]).copy()
    df["美国国债收益率10年"] = _num(df["美国国债收益率10年"])
    df = df.dropna(subset=["美国国债收益率10年"]).sort_values("日期")
    if len(df) < 2:
        raise ValueError("美债收益率有效值不足两个")
    prev_value = float(df["美国国债收益率10年"].iloc[-2])
    last = df.iloc[-1]
    value = float(last["美国国债收益率10年"])
    out = pd.DataFrame(
        [
            {
                "name": "10年期美债收益率",
                "date": _date_text(last["日期"]),
                "value": value,
                "change_bp": round((value - prev_value) * 100, 2),
            }
        ],
        columns=_US10Y_COLS,
    )
    out["value"] = out["value"].astype("float64")
    out["change_bp"] = out["change_bp"].astype("float64")
    return out


def _importance(value) -> int | None:
    text = _clean(value)
    if text is None:
        return None
    if text in _IMPORTANCE_WORDS:
        return _IMPORTANCE_WORDS[text]
    stars = text.count("★") or text.count("*")
    if stars:
        return min(stars, 3)
    try:
        number = float(text)
    except ValueError:
        return None
    return int(number) if number.is_integer() else None


def fetch_macro_calendar(day: date) -> pd.DataFrame:
    import akshare as ak

    raw = ak.news_economic_baidu(date=day.strftime("%Y%m%d"))
    if raw is None or raw.empty:
        raise ValueError("宏观日历返回空数据")
    df = raw.reindex(columns=["日期", "时间", "地区", "事件", "公布", "预期", "前值", "重要性"])
    wanted = day.strftime("%Y-%m-%d")
    days = pd.to_datetime(df["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
    df = df[days == wanted]
    if df.empty:
        raise ValueError(f"宏观日历没有 {wanted} 的数据")
    rows = []
    for _, r in df.iterrows():
        rows.append(
            {
                "time": _calendar_time(r["日期"], r["时间"]),
                "region": _clean(r["地区"]) or "",
                "event": _clean(r["事件"]) or "",
                "actual": _clean(r["公布"]),
                "forecast": _clean(r["预期"]),
                "previous": _clean(r["前值"]),
                "importance": _importance(r["重要性"]),
            }
        )
    out = pd.DataFrame(rows, columns=_MACRO_COLS)
    for column in ("actual", "forecast", "previous", "importance"):
        out[column] = pd.Series([row[column] for row in rows], dtype=object)
    return out


def _flash_time(day, clock) -> str:
    parsed_day = pd.to_datetime(day, errors="coerce")
    text = _clean(clock) or ""
    if pd.isna(parsed_day):
        return _minutes(text)
    if len(text) >= 8:
        return _minutes(f"{parsed_day.strftime('%Y-%m-%d')} {text}")
    return parsed_day.strftime("%Y-%m-%d %H:%M")


def _calendar_time(day, clock) -> str:
    """Full Beijing timestamp for a macro row; a blank clock stays blank (text column)."""
    text = _clean(clock) or ""
    if not text:
        return ""
    parsed_day = pd.to_datetime(day, errors="coerce")
    if pd.isna(parsed_day):
        return text
    combined = pd.to_datetime(f"{parsed_day.strftime('%Y-%m-%d')} {text}", errors="coerce")
    return "" if pd.isna(combined) else combined.strftime("%Y-%m-%d %H:%M")


def fetch_flash_news() -> pd.DataFrame:
    import akshare as ak

    frames: list[pd.DataFrame] = []
    cls = ak.stock_info_global_cls(symbol="全部")
    if cls is not None and not cls.empty:
        frames.append(
            pd.DataFrame(
                {
                    "title": cls["标题"].map(_clean),
                    "content": cls["内容"].map(_clean),
                    "time": [
                        _flash_time(d, t)
                        for d, t in zip(cls["发布日期"], cls["发布时间"])
                    ],
                    "source": "财联社",
                    "url": None,
                }
            )
        )
    em = ak.stock_info_global_em()
    if em is not None and not em.empty:
        frames.append(
            pd.DataFrame(
                {
                    "title": em["标题"].map(_clean),
                    "content": em["摘要"].map(_clean),
                    "time": [_minutes(t) for t in em["发布时间"]],
                    "source": "东方财富",
                    "url": em["链接"].map(_clean),
                }
            )
        )
    if not frames:
        raise ValueError("财联社与东方财富快讯均为空")
    df = pd.concat(frames, ignore_index=True).reindex(columns=_FLASH_COLS)
    df = df.dropna(subset=["title"])
    df = df.sort_values("time", ascending=False, kind="stable")
    df = df.drop_duplicates(subset=["title"], keep="first")
    return df.reset_index(drop=True)


def _fx_time(value) -> str:
    text = re.sub(r"\D", "", str(value or ""))
    if len(text) >= 14:
        return f"{text[:4]}-{text[4:6]}-{text[6:8]} {text[8:10]}:{text[10:12]}"
    if len(text) >= 12:
        return f"{text[:4]}-{text[4:6]}-{text[6:8]} {text[8:10]}:{text[10:12]}"
    return ""


def fetch_usdcny(client: httpx.Client) -> pd.DataFrame:
    resp = client.get(FX_URL)
    resp.raise_for_status()
    text = resp.content.decode("gbk", errors="replace")
    match = _FX_LINE.search(text)
    if match is None:
        raise ValueError("腾讯外汇返回格式异常")
    parts = match.group(1).split("~")
    price = _float(parts[3]) if len(parts) > 3 else None
    change = _float(parts[12]) if len(parts) > 12 else None
    pct = _float(parts[13]) if len(parts) > 13 else None
    df = pd.DataFrame(
        [
            {
                "name": "美元兑人民币",
                "price": price,
                "change": _round(change, 4),
                "pct": _round(pct, 2),
                "time": _fx_time(parts[5] if len(parts) > 5 else ""),
            }
        ],
        columns=_FX_COLS,
    )
    df["price"] = df["price"].astype("float64")
    df["change"] = df["change"].astype("float64")
    df["pct"] = df["pct"].astype("float64")
    return df
