import logging
import threading
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from panel import net
from panel.clock import now_cn, stamp, today_cn
from panel.data import akshare_universe
from panel.data.source import (
    DataUnavailable,
    call_source,
    last_success,
    mark_error,
    mark_success,
)
from panel.instruments.classify import (
    KIND_ORDER,
    fund_exchange,
    fund_kind,
    stock_exchange,
)

log = logging.getLogger("panel.instruments")

UNIVERSE_SOURCE = "universe"


@dataclass
class Hit:
    kind: str
    code: str
    name: str
    exchange: str | None


@dataclass
class SearchResult:
    items: list[Hit]
    source_status: Literal["ok", "stale", "unavailable"]
    message: str | None = None


def build_rows(stocks, funds) -> list[tuple]:
    rows: dict[tuple[str, str], tuple] = {}
    for code, name in zip(stocks["code"], stocks["name"]):
        ex = stock_exchange(code)
        if ex is not None:  # 北交所 etc. unsupported
            rows[("stock", code)] = ("stock", code, name, ex)
    for code, name in zip(funds["code"], funds["name"]):
        kind = fund_kind(code)
        rows[(kind, code)] = (kind, code, name, fund_exchange(code))
    return list(rows.values())


def build_fund_types(funds) -> list[tuple]:
    """``(code, fund_type)`` pairs from the fund list; empty when the column is absent."""
    if "fund_type" not in getattr(funds, "columns", ()):
        return []
    return [
        (code, t)
        for code, t in zip(funds["code"], funds["fund_type"])
        if isinstance(t, str) and t.strip() and t != "nan"
    ]


def replace_universe(
    conn, rows: list[tuple], lock=None, fund_types: list[tuple] | None = None
) -> None:
    with lock or nullcontext():
        with conn:  # one transaction
            conn.execute("DELETE FROM universe")
            conn.executemany(
                "INSERT INTO universe (kind, code, name, exchange) VALUES (?,?,?,?)", rows
            )
            if fund_types is not None:
                conn.execute("DELETE FROM fund_types")
                conn.executemany(
                    "INSERT OR REPLACE INTO fund_types (code, fund_type) VALUES (?,?)",
                    fund_types,
                )
    mark_success(conn, UNIVERSE_SOURCE, lock)


COOLDOWN = timedelta(minutes=5)
_refresh_lock = threading.Lock()  # single-flight: one universe download at a time
_thread_lock = threading.Lock()
_thread: threading.Thread | None = None


def _done_today(conn, lock) -> bool:
    done = last_success(conn, UNIVERSE_SOURCE, lock)
    return bool(done) and done[:10] == today_cn().isoformat()


def _in_cooldown(conn, lock) -> bool:
    with lock or nullcontext():
        row = conn.execute(
            "SELECT last_error_at FROM source_status WHERE source=?", (UNIVERSE_SOURCE,)
        ).fetchone()
    if not row or not row[0]:
        return False
    return now_cn() - datetime.fromisoformat(row[0]) < COOLDOWN


def refresh_universe(conn, settings: dict, lock=None) -> None:
    with _refresh_lock:
        # re-check after acquiring: a concurrent refresh may have just finished or failed
        if _done_today(conn, lock):
            return
        if _in_cooldown(conn, lock):
            raise DataUnavailable(UNIVERSE_SOURCE, "刷新失败后 5 分钟内不再重试")
        try:
            # both fetches happen outside the DB lock; the table is replaced only
            # if both succeed
            stocks = call_source(
                conn, "stocks", akshare_universe.fetch_stocks, settings=settings, lock=lock
            )
            funds = call_source(
                conn, "funds", akshare_universe.fetch_funds, settings=settings, lock=lock
            )
        except DataUnavailable as e:
            mark_error(
                conn, UNIVERSE_SOURCE, e.reason, lock, at=stamp()
            )
            raise
        replace_universe(
            conn, build_rows(stocks, funds), lock, fund_types=build_fund_types(funds)
        )


def refresh_in_flight() -> threading.Thread | None:
    """The running background refresh thread, if any (tests join it)."""
    t = _thread
    return t if t is not None and t.is_alive() else None


def _refresh_in_background(conn, settings: dict, lock) -> None:
    global _thread

    def run():
        try:
            refresh_universe(conn, settings, lock)
        except Exception:  # noqa: BLE001 - failure is recorded in source_status
            pass

    with _thread_lock:
        if refresh_in_flight() is not None:
            return
        _thread = threading.Thread(target=run, name="universe-refresh", daemon=True)
        _thread.start()


def _rank(q: str, h: Hit) -> int | None:
    if h.code == q:
        return 0
    if h.code.startswith(q):
        return 1
    if q.lower() in h.name.lower():
        return 2
    return None


def _like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search(conn, settings: dict, q: str, limit: int = 20, lock=None) -> SearchResult:
    q = q.strip()
    status, message = "ok", None
    with lock or nullcontext():
        cached = conn.execute("SELECT COUNT(*) FROM universe").fetchone()[0]
    if not cached:
        try:
            refresh_universe(conn, settings, lock)  # first run: nothing to show yet
        except Exception as e:
            if not isinstance(e, DataUnavailable):
                log.exception("first-run universe refresh failed unexpectedly")
            return SearchResult(
                [], "unavailable", "数据源暂不可用，可以手动录入代码和名称"
            )
    elif not _done_today(conn, lock):
        when = (last_success(conn, UNIVERSE_SOURCE, lock) or "")[:10] or "较早"
        status = "stale"
        if net.akshare_allowed(settings) and not _in_cooldown(conn, lock):
            message = f"正在更新，显示的是 {when} 的缓存"
            _refresh_in_background(conn, settings, lock)
        else:
            message = f"数据源暂不可用，显示的是 {when} 的缓存"
    if not q:
        return SearchResult([], status, message)
    pat = _like(q)
    with lock or nullcontext():
        rows = conn.execute(
            "SELECT kind, code, name, exchange FROM universe"
            " WHERE code LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\'",
            (pat + "%", "%" + pat + "%"),
        ).fetchall()
    ranked = []
    for r in rows:
        h = Hit(r["kind"], r["code"], r["name"], r["exchange"])
        rank = _rank(q, h)
        if rank is not None:
            ranked.append((rank, KIND_ORDER.get(h.kind, 9), h.code, h))
    ranked.sort(key=lambda t: t[:3])
    return SearchResult([t[3] for t in ranked[:limit]], status, message)


def add_instrument(
    conn, kind: str, code: str, name: str, exchange: str | None = None
) -> int:
    row = conn.execute(
        "SELECT id FROM instruments WHERE kind=? AND code=?", (kind, code)
    ).fetchone()
    if row:
        return row[0]
    cur = conn.execute(
        "INSERT INTO instruments (kind, code, name, exchange) VALUES (?,?,?,?)",
        (kind, code, name, exchange),
    )
    conn.commit()
    return cur.lastrowid


def get_instrument(conn, instrument_id: int):
    return conn.execute(
        "SELECT id, kind, code, name, exchange FROM instruments WHERE id=?",
        (instrument_id,),
    ).fetchone()


def add_watch(conn, instrument_id: int, note: str = "") -> None:
    conn.execute(
        "INSERT INTO watchlist (instrument_id, note, added_at) VALUES (?,?,?)"
        " ON CONFLICT(instrument_id) DO UPDATE SET note=excluded.note",
        (instrument_id, note, stamp()),
    )
    conn.commit()


def remove_watch(conn, instrument_id: int) -> bool:
    cur = conn.execute("DELETE FROM watchlist WHERE instrument_id=?", (instrument_id,))
    conn.commit()
    return cur.rowcount > 0


def list_watch(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT i.id, i.kind, i.code, i.name, i.exchange, w.note, w.added_at"
        " FROM watchlist w JOIN instruments i ON i.id = w.instrument_id"
        " ORDER BY w.added_at, i.id"
    ).fetchall()
    return [dict(r) for r in rows]
