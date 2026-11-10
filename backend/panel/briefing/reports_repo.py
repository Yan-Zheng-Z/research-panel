"""Persistence for midday / close reports, their archived versions and market snapshots."""

import json

from panel import clock

KINDS = ("midday", "close", "weekly", "monthly")
NAMES = {"midday": "午报", "close": "复盘", "weekly": "周报", "monthly": "月报"}


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _row_to_record(row) -> dict:
    return {
        "day": row["day"],
        "kind": row["kind"],
        "status": row["status"],
        "created_at": row["created_at"],
        "window_start": row["window_start"],
        "window_end": row["window_end"],
        "model": row["model"],
        "prompt_tokens": row["prompt_tokens"],
        "completion_tokens": row["completion_tokens"],
        "template": json.loads(row["template_json"]),
        "sources": json.loads(row["sources_json"]),
        "content": json.loads(row["content_json"]),
        "error": row["error"],
    }


def get(conn, day: str, kind: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM market_reports WHERE day=? AND kind=?", (day, kind)
    ).fetchone()
    return _row_to_record(row) if row is not None else None


def list_days(conn, kind: str, limit: int = 60) -> list[dict]:
    rows = conn.execute(
        "SELECT day, kind, status, created_at, error FROM market_reports"
        " WHERE kind=? ORDER BY day DESC LIMIT ?",
        (kind, limit),
    ).fetchall()
    return [dict(row) for row in rows]


def delete(conn, day: str, kind: str, *, versions: bool = True) -> bool:
    """Delete one report (and, by default, its history versions). Permanent."""
    cur = conn.execute("DELETE FROM market_reports WHERE day=? AND kind=?", (day, kind))
    if versions:
        conn.execute(
            "DELETE FROM market_report_versions WHERE day=? AND kind=?", (day, kind)
        )
    conn.commit()
    return cur.rowcount > 0


def save(conn, day: str, kind: str, record: dict, *, archive: bool = True) -> dict:
    """Insert/overwrite one report; an existing finished record is first archived verbatim.

    A transient ``running`` row is never archived, same rule as ``repo.save``.
    """
    existing = conn.execute(
        "SELECT * FROM market_reports WHERE day=? AND kind=?", (day, kind)
    ).fetchone()
    if existing is not None and archive and existing["status"] != "running":
        conn.execute(
            "INSERT INTO market_report_versions (day, kind, archived_at, payload_json)"
            " VALUES (?, ?, ?, ?)",
            (day, kind, clock.stamp(), _dumps(_row_to_record(existing))),
        )
    conn.execute(
        "INSERT INTO market_reports (day, kind, status, created_at, window_start,"
        " window_end, model, prompt_tokens, completion_tokens, template_json,"
        " sources_json, content_json, error)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(day, kind) DO UPDATE SET status=excluded.status,"
        " created_at=excluded.created_at, window_start=excluded.window_start,"
        " window_end=excluded.window_end, model=excluded.model,"
        " prompt_tokens=excluded.prompt_tokens,"
        " completion_tokens=excluded.completion_tokens,"
        " template_json=excluded.template_json, sources_json=excluded.sources_json,"
        " content_json=excluded.content_json, error=excluded.error",
        (
            day,
            kind,
            record["status"],
            record["created_at"],
            record["window_start"],
            record["window_end"],
            record.get("model"),
            record.get("prompt_tokens"),
            record.get("completion_tokens"),
            _dumps(record["template"]),
            _dumps(record["sources"]),
            _dumps(record["content"]),
            record.get("error"),
        ),
    )
    conn.commit()
    return record


def add_snapshot(conn, day: str, slot: str, payload: dict) -> None:
    """Append-only: never updates or replaces an earlier snapshot."""
    conn.execute(
        "INSERT INTO market_snapshots (day, slot, captured_at, payload_json)"
        " VALUES (?, ?, ?, ?)",
        (day, slot, clock.stamp(), _dumps(payload)),
    )
    conn.commit()


def latest_snapshot(conn, slot: str, before_day: str) -> tuple[str, dict] | None:
    row = conn.execute(
        "SELECT day, payload_json FROM market_snapshots"
        " WHERE slot=? AND day<? ORDER BY day DESC, id DESC LIMIT 1",
        (slot, before_day),
    ).fetchone()
    if row is None:
        return None
    return row["day"], json.loads(row["payload_json"])


def snapshots_since(conn, slot: str, since_day: str) -> list[tuple[str, dict]]:
    rows = conn.execute(
        "SELECT day, payload_json FROM market_snapshots s"
        " WHERE slot=? AND day>=?"
        " AND id=(SELECT MAX(id) FROM market_snapshots WHERE slot=s.slot AND day=s.day)"
        " ORDER BY day DESC",
        (slot, since_day),
    ).fetchall()
    return [(row["day"], json.loads(row["payload_json"])) for row in rows]
