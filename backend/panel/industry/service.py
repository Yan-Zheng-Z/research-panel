"""行业页：列表与详情，每个子块独立成败（数据块格式）。网络请求都在锁外。

用户在页面上等着，所以每块都有时限（BLOCK_TIMEOUT）、不重试，同花顺锁也只等 THS_WAIT；
超时的块返回错误块，后台那次请求自己结束（研报整表结束后照样进缓存）。"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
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
BLOCK_TIMEOUT = 20.0  # seconds per block on the user-facing endpoints
THS_WAIT = 10.0  # seconds to wait for the shared THS lock on these endpoints
TIMEOUT_MESSAGE = "数据源响应超时，稍后重试"

_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="industry")

_monotonic = time.monotonic  # cache clock (tests fake it)
_monotonic_real = time.monotonic  # block deadlines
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


def _submit(fn):
    """Run fn on the shared pool with the short THS lock wait."""

    def run():
        with market_sources.ths_lock_wait(THS_WAIT):
            return fn()

    return _pool.submit(run)


def _wait(future, source, deadline):
    try:
        return future.result(timeout=max(0.0, deadline - _monotonic_real()))
    except FutureTimeout:
        future.cancel()  # still queued: never start it
        return _block("error", None, source, TIMEOUT_MESSAGE)


def _list_fetch(settings):
    source = "同花顺行业板块"
    try:
        df = fetch_frame(source, lambda: market_sources.fetch_ths_industries(), settings=settings, retries=0)
        return _ok(_records(df), source)
    except Exception as e:  # noqa: BLE001
        return _err(source, e)


def list_block(ctx) -> dict:
    with _cache_lock:
        if _list_cache and _monotonic() - _list_cache["at"] < LIST_TTL_S:
            return _list_cache["block"]
    settings = _settings(ctx)
    block = _wait(_submit(lambda: _list_fetch(settings)), "同花顺行业板块", _monotonic_real() + BLOCK_TIMEOUT)
    if block["status"] != "ok":
        return block
    with _cache_lock:
        _list_cache.update(at=_monotonic(), block=block)
    return block


def _index_block(name, settings):
    source = "同花顺行业指数"
    try:
        end = clock.today_cn()
        start = end - timedelta(days=INDEX_DAYS)
        df = fetch_frame(
            source, lambda: industry_sources.fetch_industry_index(name, start, end), settings=settings, retries=0
        )
        return _ok(_records(df), source)
    except Exception as e:  # noqa: BLE001
        return _err(source, e)


def _flow_block(name, settings):
    source = "同花顺行业资金流"
    try:
        df = fetch_frame(source, lambda: market_sources.fetch_ths_fund_flow(), settings=settings, retries=0)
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
                retries=0,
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
    futures = {
        "index": (_submit(lambda: _index_block(name, settings)), "同花顺行业指数"),
        "flow": (_submit(lambda: _flow_block(name, settings)), "同花顺行业资金流"),
        "reports": (_submit(lambda: _reports_block(name, settings)), "东方财富行业研报"),
    }
    deadline = _monotonic_real() + BLOCK_TIMEOUT
    return {key: _wait(fut, source, deadline) for key, (fut, source) in futures.items()}
