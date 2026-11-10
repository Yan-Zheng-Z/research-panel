"""行业页：列表与详情，每个子块独立成败（数据块格式）。网络请求都在锁外。"""

import threading
import time
from datetime import timedelta

from panel import clock, net
from panel.data import industry_sources, market_sources
from panel.data.source import DataUnavailable, fetch_frame
from panel.settings_store import get_all

LIST_TTL_S = 60
INDEX_DAYS = 365
REPORT_DAYS = 30
REPORT_PAGE_SIZE = 100
REPORT_MAX_PAGES = 15
REPORT_TTL_S = 6 * 3600

_monotonic = time.monotonic
_cache_lock = threading.Lock()
_list_cache: dict = {}  # {"at": float, "block": dict}
_reports_cache: dict = {}  # {"at": float, "rows": list[dict]}


def clear_caches() -> None:
    with _cache_lock:
        _list_cache.clear()
        _reports_cache.clear()


def _block(status, data, source, error=None, fetched_at=None):
    return {
        "status": status,
        "data": data,
        "fetched_at": fetched_at,
        "source": source,
        "error": error,
        "last_success_at": fetched_at,
        "stale": False,
    }


def _ok(data, source):
    return _block("ok", data, source, None, clock.stamp())


def _err(source, e):
    reason = e.reason if isinstance(e, DataUnavailable) else f"{type(e).__name__}: {e}"
    return _block("error", None, source, reason)


def _records(df):
    out = df.astype(object).where(df.notna(), None)
    return out.to_dict("records")


def _settings(ctx):
    with ctx.lock:
        return get_all(ctx.conn)


def _norm(name: str) -> str:
    out = str(name)
    for ch in ("Ⅰ", "Ⅱ", "Ⅲ", " ", "　"):
        out = out.replace(ch, "")
    return out


def industry_matches(ths_name: str, report_industry: str) -> bool:
    """同名优先；其次去掉 Ⅱ/Ⅲ/空白后互相包含。"""
    if ths_name == report_industry:
        return True
    a, b = _norm(ths_name), _norm(report_industry)
    if not a or not b:
        return False
    return a == b or a in b or b in a


def list_block(ctx) -> dict:
    with _cache_lock:
        if _list_cache and _monotonic() - _list_cache["at"] < LIST_TTL_S:
            return _list_cache["block"]
    source = "同花顺行业板块"
    try:
        df = fetch_frame(source, lambda: market_sources.fetch_ths_industries(), settings=_settings(ctx), retries=1)
        block = _ok(_records(df), source)
    except Exception as e:  # noqa: BLE001
        return _err(source, e)
    with _cache_lock:
        _list_cache.update(at=_monotonic(), block=block)
    return block


def _index_block(name, settings):
    source = "同花顺行业指数"
    try:
        end = clock.today_cn()
        start = end - timedelta(days=INDEX_DAYS)
        df = fetch_frame(
            source, lambda: industry_sources.fetch_industry_index(name, start, end), settings=settings, retries=1
        )
        return _ok(_records(df), source)
    except Exception as e:  # noqa: BLE001
        return _err(source, e)


def _flow_block(name, settings):
    source = "同花顺行业资金流"
    try:
        df = fetch_frame(source, lambda: market_sources.fetch_ths_fund_flow(), settings=settings, retries=1)
        hit = df[df["name"] == name]
        if hit.empty:
            hit = df[[industry_matches(name, n) for n in df["name"]]]
            hit = hit.loc[hit["name"].astype(str).str.len().sort_values(kind="stable").index]
        if hit.empty:
            return _block("error", None, source, "资金流表中没有该行业")
        return _ok(_records(hit.head(1))[0], source)
    except Exception as e:  # noqa: BLE001
        return _err(source, e)


def _all_reports(settings) -> tuple[list[dict], str]:
    """近 30 天全部行业研报（整表缓存 6 小时，不在锁内联网）。"""
    with _cache_lock:
        if _reports_cache and _monotonic() - _reports_cache["at"] < REPORT_TTL_S:
            return _reports_cache["rows"], _reports_cache["fetched_at"]
    source = "东方财富行业研报"
    end = clock.today_cn()
    begin = end - timedelta(days=REPORT_DAYS)
    rows: list[dict] = []
    with net.httpx_client(settings) as client:
        for page in range(1, REPORT_MAX_PAGES + 1):
            df = fetch_frame(
                source,
                lambda p=page: industry_sources.fetch_industry_reports(
                    begin, end, REPORT_PAGE_SIZE, p, client=client
                ),
                settings=settings,
                retries=1,
                allow_empty=True,
            )
            rows.extend(_records(df))
            if len(df) < REPORT_PAGE_SIZE:
                break
    fetched_at = clock.stamp()
    with _cache_lock:
        _reports_cache.update(at=_monotonic(), rows=rows, fetched_at=fetched_at)
    return rows, fetched_at


def _reports_block(name, settings):
    source = "东方财富行业研报"
    try:
        rows, fetched_at = _all_reports(settings)
        data = [r for r in rows if industry_matches(name, r["industry"])]
        return _block("ok", data, source, None, fetched_at)
    except Exception as e:  # noqa: BLE001
        return _err(source, e)


def detail(ctx, name: str) -> dict:
    settings = _settings(ctx)
    return {
        "index": _index_block(name, settings),
        "flow": _flow_block(name, settings),
        "reports": _reports_block(name, settings),
    }
