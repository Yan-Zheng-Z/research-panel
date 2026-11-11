"""行业页数据适配：同花顺行业指数日线、东方财富行业研报列表。

每个函数只调用一个数据源，返回固定英文列的 DataFrame；失败直接抛出（调用方用 fetch_frame）。
不访问数据库、不缓存、不重试。
"""

from datetime import date

import httpx
import pandas as pd

from panel.data import market_sources

_INDEX_COLS = ["date", "open", "high", "low", "close", "volume", "amount"]
_INDEX_SOURCE = {
    "日期": "date",
    "开盘价": "open",
    "最高价": "high",
    "最低价": "low",
    "收盘价": "close",
    "成交量": "volume",
    "成交额": "amount",
}
_REPORT_COLS = ["date", "title", "industry", "org", "rating", "info_code", "pdf_url"]
_REPORT_URL = "https://reportapi.eastmoney.com/report/list"
_PDF_URL = "https://pdf.dfcfw.com/pdf/H3_{}_1.pdf"


def fetch_industry_index(name: str, start: date, end: date) -> pd.DataFrame:
    import akshare as ak

    with market_sources._ths_guard():
        raw = ak.stock_board_industry_index_ths(
            symbol=name, start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d")
        )
    if raw is None or raw.empty:
        raise ValueError("同花顺行业指数返回空数据")
    missing = [c for c in _INDEX_SOURCE if c not in raw.columns]
    if missing:
        raise ValueError(f"同花顺行业指数缺少列 {missing}")
    out = raw[list(_INDEX_SOURCE)].rename(columns=_INDEX_SOURCE).copy()
    out["date"] = pd.to_datetime(out["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    for col in _INDEX_COLS[1:]:
        out[col] = pd.to_numeric(out[col], errors="coerce")
    return out.dropna(subset=["date"]).reset_index(drop=True)[_INDEX_COLS]


def fetch_industry_reports(
    begin: date, end: date, page_size: int = 50, page_no: int = 1, client: httpx.Client | None = None
) -> pd.DataFrame:
    params = {
        "industryCode": "*",
        "pageSize": str(page_size),
        "industry": "*",
        "rating": "*",
        "ratingChange": "*",
        "beginTime": begin.isoformat(),
        "endTime": end.isoformat(),
        "pageNo": str(page_no),
        "fields": "",
        "qType": "1",
        "orgCode": "",
        "rcode": "",
        "p": str(page_no),
        "pageNum": str(page_no),
        "pageNumber": str(page_no),
    }
    own = client is None
    client = client or httpx.Client(timeout=15.0, trust_env=False)
    try:
        resp = client.get(_REPORT_URL, params=params)
        resp.raise_for_status()
        payload = resp.json()
    finally:
        if own:
            client.close()
    rows = payload.get("data") if isinstance(payload, dict) else None
    if rows is None:
        raise ValueError("东方财富研报返回格式异常")
    records = []
    for r in rows:
        code = str(r.get("infoCode") or "").strip()
        if not code:
            continue
        records.append(
            {
                "date": str(r.get("publishDate") or "")[:10],
                "title": str(r.get("title") or "").strip(),
                "industry": str(r.get("industryName") or "").strip(),
                "org": str(r.get("orgSName") or "").strip(),
                "rating": str(r.get("emRatingName") or "").strip(),
                "info_code": code,
                "pdf_url": _PDF_URL.format(code),
            }
        )
    return pd.DataFrame(records, columns=_REPORT_COLS)
