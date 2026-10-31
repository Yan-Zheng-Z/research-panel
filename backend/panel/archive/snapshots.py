"""Append-only daily snapshots of "current value" datasets (spec 7.3).

Only datasets that describe a point in time are snapshotted: quotes, the latest
valuation row, fund/ETF ranking and overview, the fund estimate, and the managers
running a fund. Full-history series (kline, nav) are already in `datasets` and are
deliberately not copied. Snapshotting only reads cached blocks, so it never touches
the network, and the whole pass runs under `ctx.lock` with a workspace re-check
before every write (a switch mid-pass stops it and keeps what was already written).
"""

import json
from datetime import date
from typing import Any

from panel.clock import stamp
from panel.data import store
from panel.instruments import repo as instruments_repo
from panel.ledger import repo as ledger_repo

# kinds that get snapshots -> the "current value" datasets for that kind
SNAPSHOT_DATASETS: dict[str, tuple[str, ...]] = {
    "stock": ("quote", "valuation"),
    "etf": ("quote", "ranking", "overview", "managers"),
    "fund": ("ranking", "overview", "estimate", "managers"),
}
MANAGERS = ("market", "", "managers")


def _tracked(conn) -> list[dict]:
    """Held instruments (quantity > 0) plus watchlist, deduped by kind+code."""
    found: dict[tuple[str, str], dict] = {}
    for pr in ledger_repo.positions(conn):
        inst = pr.instrument
        if pr.position.quantity > 0 and inst["kind"] in SNAPSHOT_DATASETS:
            found[(inst["kind"], inst["code"])] = {
                "kind": inst["kind"], "code": inst["code"]
            }
    for w in instruments_repo.list_watch(conn):
        if w["kind"] in SNAPSHOT_DATASETS:
            found.setdefault((w["kind"], w["code"]), {"kind": w["kind"], "code": w["code"]})
    return list(found.values())


def _latest_row(data: Any) -> dict | None:
    if isinstance(data, dict):
        return data
    if not isinstance(data, list):
        return None
    rows = [r for r in data if isinstance(r, dict)]
    if not rows:
        return None
    return max(rows, key=lambda r: str(r.get("date") or ""))


def _actual_unit(conn, code: str, day: date) -> Any:
    """The day's published unit NAV, so a later pass can score the estimate."""
    block = store.get_block(conn, "fund", code, "nav")
    if block is None or not isinstance(block.data, list):
        return None
    for row in block.data:
        if isinstance(row, dict) and row.get("date") == day.isoformat():
            return row.get("unit")
    return None


def _date_of(value: Any) -> str | None:
    """The date part of an as_of string ("2026-10-30" / "2026-10-30 15:00")."""
    text = str(value or "")[:10]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _entries(
    conn, kind: str, code: str, day: date, managers: Any
) -> list[tuple[str, Any, str]]:
    """(dataset, payload, source) for the cached blocks of one instrument."""
    out: list[tuple[str, Any, str]] = []
    for dataset in SNAPSHOT_DATASETS[kind]:
        if dataset == "managers":
            block = managers
            if block is None or not isinstance(block.data, list):
                continue
            rows = [
                r for r in block.data
                if isinstance(r, dict) and str(r.get("fund_code")) == str(code)
            ]
            if rows:
                out.append((dataset, rows, block.source))
            continue
        block = store.get_block(conn, kind, code, dataset)
        if block is None:
            continue
        data = block.data
        if dataset == "quote":
            # Only the closing quote of the day being closed: a catch-up must not
            # copy today's live quote into a previous trading day (append-only).
            if not isinstance(data, dict):
                continue
            if str(data.get("trade_date")) != day.isoformat():
                continue
        elif dataset == "valuation":
            data = _latest_row(data)
            if data is None:
                continue
        elif dataset == "estimate":
            if not isinstance(data, dict):
                continue
            if _date_of(data.get("as_of")) != day.isoformat():
                continue
            data = dict(data)
            data["actual_unit"] = _actual_unit(conn, code, day)
        out.append((dataset, data, block.source))
    return out


def _insert(
    conn, kind: str, code: str, dataset: str, day: str, payload: Any, source: str
) -> bool:
    cur = conn.execute(
        "INSERT INTO snapshots"
        " (kind, code, dataset, day, payload_json, source, recorded_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(kind, code, dataset, day) DO NOTHING",
        (
            kind,
            code,
            dataset,
            day,
            json.dumps(payload, ensure_ascii=False, default=str),
            source,
            stamp(),
        ),
    )
    conn.commit()
    return cur.rowcount > 0


def record_daily(ctx, day: date, workspace: str | None = None) -> int:
    """Append today's current values for held and watched instruments.

    `workspace` is the workspace the caller captured earlier (the post-close run
    passes it so a switch between its success mark and this call writes nothing).
    Idempotent: an existing (kind, code, dataset, day) row is left untouched.
    Returns the number of rows actually inserted. If the workspace changes while
    writing, stops and returns what was written so far.
    """
    written = 0
    with ctx.lock:
        if workspace is not None and ctx.workspace_id != workspace:
            return 0
        if ctx.conn is None:
            ctx.ensure_connection()
        if ctx.conn is None:
            return 0
        workspace = ctx.workspace_id
        managers = store.get_block(ctx.conn, *MANAGERS)
        for inst in _tracked(ctx.conn):
            entries = _entries(ctx.conn, inst["kind"], inst["code"], day, managers)
            for dataset, payload, source in entries:
                if ctx.workspace_id != workspace or ctx.conn is None:
                    return written
                if _insert(
                    ctx.conn, inst["kind"], inst["code"], dataset,
                    day.isoformat(), payload, source,
                ):
                    written += 1
    return written
