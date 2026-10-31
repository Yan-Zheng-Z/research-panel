"""Cached archive datasets: read from the `datasets` table, refresh in the background.

Network calls never run under `ctx.lock`. Every DB write goes through `guarded_put` /
`guarded_error`, which re-check `ctx.workspace_id` under the lock: a refresh that
started in one workspace writes nothing (neither the block nor `source_status`) if the
user switched workspace meanwhile. That is why this module calls
`source.fetch_frame` (no DB access) instead of `call_source`, whose own bookkeeping
would write through a connection captured before the switch.
"""

import logging
import threading
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from panel import settings_store
from panel.archive import datasets
from panel.archive.datasets import Instrument, Spec
from panel.data import source as data_source
from panel.data import store
from panel.data.source import DataUnavailable
from panel.clock import to_cn

log = logging.getLogger("panel.archive")

RETRIES = 2
BACKOFF_S = 1.0
RETRY_COOLDOWN = timedelta(minutes=5)  # a failed dataset is not re-fetched on every read
SYNC_WAIT_S = 120.0
THROTTLE_KEY = "archive"

_flight_lock = threading.Lock()
_inflight: dict[tuple[str, str, str, str], threading.Event] = {}
_threads: set[threading.Thread] = set()


def status_key(kind: str, code: str, name: str) -> str:
    return f"archive:{name}:{kind}:{code}"


def _spec(inst: Instrument, name: str) -> Spec:
    spec = datasets.spec_for(inst["kind"], name)
    if spec is None:
        raise KeyError(f"{inst['kind']} has no dataset {name!r}")
    return spec


def _parse(ts: str | None) -> datetime | None:
    """Stored timestamps are naive Beijing time (ruling P14: store.put_block,
    source.mark_* use panel.clock.stamp); a naive value is read as Beijing, an aware
    one converted to Beijing."""
    if not ts:
        return None
    try:
        return to_cn(datetime.fromisoformat(ts))
    except ValueError:
        return None


def _older_than(ts: str | None, age: timedelta) -> bool:
    t = _parse(ts)
    return t is None or datasets.now() - t > age


def _status(conn, key: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT last_success_at, last_error, last_error_at FROM source_status WHERE source=?",
        (key,),
    ).fetchone()
    if row is None:
        return {"last_success_at": None, "last_error": None, "last_error_at": None}
    return {"last_success_at": row[0], "last_error": row[1], "last_error_at": row[2]}


def to_records(df: pd.DataFrame) -> list[dict]:
    """DataFrame -> JSON-able rows with NaN/NaT as None."""
    return df.astype(object).where(pd.notna(df), None).to_dict(orient="records")


# ---- guarded writes (ruling P1; reused by the quotes service) -------------------


def guarded_put(
    ctx, expected_ws: str, kind: str, code: str, name: str, data: Any, source: str
) -> bool:
    """Store a block and mark `archive:{name}:{kind}:{code}` successful, unless the
    workspace changed since `expected_ws` was captured. Returns whether it wrote."""
    with ctx.lock:
        if ctx.workspace_id != expected_ws or ctx.conn is None:
            return False
        store.put_block(ctx.conn, kind, code, name, data, source)
        data_source.mark_success(ctx.conn, status_key(kind, code, name))
    return True


def guarded_error(ctx, expected_ws: str, key: str, error: str) -> bool:
    """Record a failed refresh in `source_status[key]` unless the workspace changed."""
    with ctx.lock:
        if ctx.workspace_id != expected_ws or ctx.conn is None:
            return False
        data_source.mark_error(ctx.conn, key, error)
    return True


# ---- refresh --------------------------------------------------------------------


def _refresh(ctx, inst: Instrument, spec: Spec, expected_ws: str) -> None:
    """Fetch outside the lock, then write through the workspace guard."""
    kind, code = inst["kind"], inst["code"]
    key = status_key(kind, code, spec.name)
    with ctx.lock:
        if ctx.workspace_id != expected_ws:
            return
        settings = settings_store.get_all(ctx.conn)
    try:
        df = data_source.fetch_frame(
            key,
            lambda: spec.fetch(inst),
            settings=settings,
            retries=RETRIES,
            backoff_s=BACKOFF_S,
            allow_empty=spec.allow_empty,
            throttle_key=THROTTLE_KEY,
        )
        data = to_records(df)
    except DataUnavailable as e:
        guarded_error(ctx, expected_ws, key, e.reason)
        return
    except Exception as e:  # noqa: BLE001 - malformed frame
        guarded_error(ctx, expected_ws, key, f"{type(e).__name__}: {e}")
        return
    guarded_put(ctx, expected_ws, kind, code, spec.name, data, df.attrs.get("source") or "akshare")


def _flight_key(ws: str, inst: Instrument, name: str) -> tuple[str, str, str, str]:
    return (ws, inst["kind"], inst["code"], name)


def _current_ws(ctx) -> str:
    with ctx.lock:
        return ctx.workspace_id


def _in_flight(key) -> bool:
    with _flight_lock:
        return key in _inflight


def _start_background(ctx, inst: Instrument, name: str) -> threading.Thread | None:
    spec = _spec(inst, name)
    ws = _current_ws(ctx)
    key = _flight_key(ws, inst, name)
    done = threading.Event()

    def run():
        try:
            _refresh(ctx, inst, spec, ws)
        except Exception:  # noqa: BLE001 - never let a refresh kill the process
            log.exception("archive refresh %s failed", key)
        finally:
            with _flight_lock:
                _inflight.pop(key, None)
                _threads.discard(threading.current_thread())
            done.set()

    with _flight_lock:
        if key in _inflight:
            return None
        _inflight[key] = done
        t = threading.Thread(target=run, name=f"archive-{name}-{inst['code']}", daemon=True)
        _threads.add(t)
    t.start()
    return t


def refresh_in_background(ctx, inst: Instrument, name: str) -> None:
    """Start a background refresh unless one for the same
    (workspace, kind, code, name) is already running (single flight)."""
    _start_background(ctx, inst, name)


def join_all(timeout: float = 10.0) -> int:
    """Test hook: wait for the background refreshes running now; returns how many."""
    with _flight_lock:
        threads = list(_threads)
    for t in threads:
        t.join(timeout)
    return len(threads)


def refresh_block(ctx, inst: Instrument, name: str) -> dict:
    """Synchronous refresh (network outside the lock), then the `read_block` result.

    If the same dataset is already refreshing, waits for that run instead.
    """
    spec = _spec(inst, name)
    ws = _current_ws(ctx)
    key = _flight_key(ws, inst, name)
    with _flight_lock:
        running = _inflight.get(key)
        if running is None:
            mine = threading.Event()
            _inflight[key] = mine
    if running is not None:
        running.wait(SYNC_WAIT_S)
    else:
        try:
            _refresh(ctx, inst, spec, ws)
        finally:
            with _flight_lock:
                _inflight.pop(key, None)
            mine.set()
    return read_block(ctx, inst, name, trigger=False)


# ---- read -----------------------------------------------------------------------


def _result(status, block=None, st=None, stale=False, error=None) -> dict:
    return {
        "status": status,
        "data": block.data if block else None,
        "fetched_at": block.fetched_at if block else None,
        "source": block.source if block else None,
        "error": error,
        "last_success_at": (st or {}).get("last_success_at"),
        "stale": stale,
    }


def read_block(ctx, inst: Instrument, name: str, *, trigger: bool = True) -> dict:
    """Cached block -> "ok" (stale ones trigger a background refresh); no cache ->
    background refresh + "loading"; no cache and the last refresh failed -> "error"
    (retried in the background once `RETRY_COOLDOWN` has passed)."""
    spec = _spec(inst, name)
    kind, code = inst["kind"], inst["code"]
    with ctx.lock:
        ws = ctx.workspace_id
        block = store.get_block(ctx.conn, kind, code, name)
        st = _status(ctx.conn, status_key(kind, code, name))
    error = st["last_error"]  # mark_success clears it, so set = the last attempt failed
    may_retry = error is None or _older_than(st["last_error_at"], RETRY_COOLDOWN)
    in_flight = _in_flight(_flight_key(ws, inst, name))

    if block is not None:
        stale = _older_than(block.fetched_at, spec.current_max_age())
        if stale and trigger and may_retry:
            refresh_in_background(ctx, inst, name)
        return _result("ok", block, st, stale=stale, error=error)
    if in_flight:
        return _result("loading", st=st)
    if trigger and may_retry:
        refresh_in_background(ctx, inst, name)
        return _result("loading", st=st)
    if error is not None:
        return _result("error", st=st, error=error)
    return _result("loading", st=st)


def is_stale(ctx, inst: Instrument, name: str) -> bool:
    """True when the dataset has no cache or is older than its `max_age`."""
    spec = _spec(inst, name)
    with ctx.lock:
        block = store.get_block(ctx.conn, inst["kind"], inst["code"], name)
    return block is None or _older_than(block.fetched_at, spec.current_max_age())
