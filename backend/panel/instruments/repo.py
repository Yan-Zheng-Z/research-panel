from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from panel.data import akshare_universe
from panel.data.source import DataUnavailable, call_source, last_success, mark_success
from panel.instruments.classify import (
    KIND_ORDER,
    fund_exchange,
    fund_kind,
    stock_exchange,
)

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


def replace_universe(conn, rows: list[tuple], lock=None) -> None:
    with lock or nullcontext():
        with conn:  # one transaction
            conn.execute("DELETE FROM universe")
            conn.executemany(
                "INSERT INTO universe (kind, code, name, exchange) VALUES (?,?,?,?)", rows
            )
    mark_success(conn, UNIVERSE_SOURCE, lock)


def refresh_universe(conn, settings: dict, lock=None) -> None:
    done = last_success(conn, UNIVERSE_SOURCE, lock)
    if done and done[:10] == date.today().isoformat():
        return
    # both fetches happen outside the DB lock; the table is replaced only if both succeed
    stocks = call_source(
        conn, "stocks", akshare_universe.fetch_stocks, settings=settings, lock=lock
    )
    funds = call_source(
        conn, "funds", akshare_universe.fetch_funds, settings=settings, lock=lock
    )
    replace_universe(conn, build_rows(stocks, funds), lock)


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
    try:
        refresh_universe(conn, settings, lock)
    except DataUnavailable:
        with lock or nullcontext():
            cached = conn.execute("SELECT COUNT(*) FROM universe").fetchone()[0]
        if not cached:
            return SearchResult(
                [], "unavailable", "数据源暂不可用，可以手动录入代码和名称"
            )
        when = (last_success(conn, UNIVERSE_SOURCE, lock) or "")[:10] or "较早"
        status, message = "stale", f"数据源暂不可用，显示的是 {when} 的缓存"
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
        (instrument_id, note, datetime.now().isoformat(timespec="seconds")),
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
