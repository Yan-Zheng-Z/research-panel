import threading
import time
from collections.abc import Callable
from contextlib import nullcontext
from datetime import datetime

import pandas as pd

from panel import net

MIN_INTERVAL_S = 0.5
_gate = threading.Lock()
_last_call: dict[str, float] = {}


class DataUnavailable(Exception):
    def __init__(self, source: str, reason: str, last_success_at: str | None = None):
        super().__init__(f"{source}: {reason}")
        self.source = source
        self.reason = reason
        self.last_success_at = last_success_at


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def last_success(conn, source: str, lock=None) -> str | None:
    with lock or nullcontext():
        row = conn.execute(
            "SELECT last_success_at FROM source_status WHERE source=?", (source,)
        ).fetchone()
    return row[0] if row else None


def mark_success(conn, source: str, lock=None) -> None:
    with lock or nullcontext():
        conn.execute(
            "INSERT INTO source_status (source, last_success_at, last_error, last_error_at)"
            " VALUES (?, ?, NULL, NULL)"
            " ON CONFLICT(source) DO UPDATE SET last_success_at=excluded.last_success_at,"
            " last_error=NULL, last_error_at=NULL",
            (source, _now()),
        )
        conn.commit()


def mark_error(
    conn, source: str, error: str, lock=None, at: str | None = None
) -> None:
    with lock or nullcontext():
        conn.execute(
            "INSERT INTO source_status (source, last_error, last_error_at) VALUES (?, ?, ?)"
            " ON CONFLICT(source) DO UPDATE SET last_error=excluded.last_error,"
            " last_error_at=excluded.last_error_at",
            (source, error, at or _now()),
        )
        conn.commit()


def _throttle(source: str) -> None:
    with _gate:
        wait = _last_call.get(source, 0.0) + MIN_INTERVAL_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call[source] = time.monotonic()


DISABLED_REASON = "联网取数已在设置中关闭"


def fetch_frame(
    source: str,
    fn: Callable[[], pd.DataFrame],
    *,
    settings: dict,
    retries: int = 2,
    backoff_s: float = 1.0,
    allow_empty: bool = False,
    throttle_key: str | None = None,
) -> pd.DataFrame:
    """Run an adapter with rate limit and retry. No DB access at all.

    Raises `DataUnavailable(source, reason)` with `last_success_at=None`; callers that
    keep bookkeeping fill it in (`call_source`, `panel.archive.service`).
    `allow_empty=True` accepts an empty frame (list datasets where "none" is valid data).
    `throttle_key` (default: `source`) groups calls that share the minimum interval.
    """
    if not net.akshare_allowed(settings):
        raise DataUnavailable(source, DISABLED_REASON)
    error = ""
    for attempt in range(retries + 1):
        if attempt:
            time.sleep(backoff_s * 2 ** (attempt - 1))
        _throttle(throttle_key or source)
        try:
            df = fn()
            if df is None or (len(df) == 0 and not allow_empty):
                raise ValueError("数据源返回空结果")
        except Exception as e:  # noqa: BLE001 - any adapter failure is a source failure
            error = f"{type(e).__name__}: {e}"
            continue
        return df
    raise DataUnavailable(source, error)


def call_source(
    conn,
    source: str,
    fn: Callable[[], pd.DataFrame],
    *,
    settings: dict,
    retries: int = 2,
    backoff_s: float = 1.0,
    lock=None,
    allow_empty: bool = False,
) -> pd.DataFrame:
    """Run an AKShare adapter with rate limit, retry and status bookkeeping.

    `lock` (the AppContext lock) guards only the DB writes, never the network call.
    """
    try:
        df = fetch_frame(
            source, fn, settings=settings, retries=retries, backoff_s=backoff_s,
            allow_empty=allow_empty,
        )
    except DataUnavailable as e:
        if e.reason != DISABLED_REASON:
            mark_error(conn, source, e.reason, lock)
        raise DataUnavailable(source, e.reason, last_success(conn, source, lock)) from None
    mark_success(conn, source, lock)
    return df
