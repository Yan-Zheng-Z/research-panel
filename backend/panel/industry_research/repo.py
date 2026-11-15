"""Persistence for industry research report versions and the stock -> industry map."""

import json

from panel import clock


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _report(row) -> dict:
    return {
        "id": row["id"],
        "target_kind": row["target_kind"],
        "target": row["target"],
        "status": row["status"],
        "created_at": row["created_at"],
        "model": row["model"],
        "prompt_tokens": row["prompt_tokens"],
        "completion_tokens": row["completion_tokens"],
        "template": json.loads(row["template_json"]),
        "sources": json.loads(row["sources_json"]),
        "content": json.loads(row["content_json"]),
        "error": row["error"],
    }


def _values(record: dict) -> tuple:
    return (
        record["status"],
        record["created_at"],
        record.get("model"),
        record.get("prompt_tokens"),
        record.get("completion_tokens"),
        _dumps(record["template"]),
        _dumps(record["sources"]),
        _dumps(record["content"]),
        record.get("error"),
    )


def insert_report(conn, target_kind: str, target: str, record: dict) -> int:
    cur = conn.execute(
        "INSERT INTO industry_reports (target_kind, target, status, created_at, model,"
        " prompt_tokens, completion_tokens, template_json, sources_json, content_json, error)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (target_kind, target, *_values(record)),
    )
    conn.commit()
    return cur.lastrowid


def save_report(conn, rid: int, record: dict) -> None:
    conn.execute(
        "UPDATE industry_reports SET status=?, created_at=?, model=?, prompt_tokens=?,"
        " completion_tokens=?, template_json=?, sources_json=?, content_json=?, error=?"
        " WHERE id=?",
        (*_values(record), rid),
    )
    conn.commit()


def get_report(conn, rid: int) -> dict | None:
    row = conn.execute("SELECT * FROM industry_reports WHERE id=?", (rid,)).fetchone()
    return _report(row) if row is not None else None


def list_reports(conn, target_kind: str, target: str) -> list[dict]:
    rows = conn.execute(
        "SELECT id, status, created_at, error FROM industry_reports"
        " WHERE target_kind=? AND target=? ORDER BY created_at DESC, id DESC",
        (target_kind, target),
    ).fetchall()
    return [dict(r) for r in rows]


def latest_running(conn, target_kind: str, target: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM industry_reports WHERE target_kind=? AND target=? AND status='running'"
        " ORDER BY id DESC LIMIT 1",
        (target_kind, target),
    ).fetchone()
    return _report(row) if row is not None else None


def get_stock_industry(conn, code: str) -> dict | None:
    row = conn.execute("SELECT * FROM stock_industries WHERE code=?", (code,)).fetchone()
    return dict(row) if row is not None else None


def set_stock_industry(conn, code: str, industry: str, origin: str,
                       source_name: str | None = None) -> None:
    """Remember a stock's THS industry; an automatic result never replaces a user choice."""
    if origin != "user":
        row = conn.execute(
            "SELECT origin FROM stock_industries WHERE code=?", (code,)
        ).fetchone()
        if row is not None and row["origin"] == "user":
            return
    conn.execute(
        "INSERT INTO stock_industries (code, industry, origin, source_name, updated_at)"
        " VALUES (?, ?, ?, ?, ?) ON CONFLICT(code) DO UPDATE SET industry=excluded.industry,"
        " origin=excluded.origin, source_name=excluded.source_name,"
        " updated_at=excluded.updated_at",
        (code, industry, origin, source_name, clock.stamp()),
    )
    conn.commit()


def stocks_for_industry(conn, industry: str) -> list[dict]:
    rows = conn.execute(
        "SELECT DISTINCT i.id AS instrument_id, i.code AS code, i.name AS name"
        " FROM stock_industries s JOIN instruments i ON i.code=s.code AND i.kind='stock'"
        " WHERE s.industry=? ORDER BY i.code",
        (industry,),
    ).fetchall()
    return [dict(r) for r in rows]
