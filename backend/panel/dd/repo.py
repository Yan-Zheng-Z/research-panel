"""Persistence for due-diligence subjects and report versions."""

import json

from panel import clock

KINDS = ("public", "manager", "product")
EDITABLE = ("name", "note", "benchmark", "nav_columns")


class SubjectInUse(Exception):
    """A manager that still has products cannot be deleted."""


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _subject(row) -> dict:
    out = dict(row)
    raw = out.pop("nav_columns_json", None)
    out["nav_columns"] = json.loads(raw) if raw else None
    return out


def get_subject(conn, sid: int) -> dict | None:
    row = conn.execute("SELECT * FROM dd_subjects WHERE id=?", (sid,)).fetchone()
    return _subject(row) if row is not None else None


def create_subject(conn, *, kind, name, instrument_id=None, parent_id=None,
                   benchmark=None, note=None) -> dict:
    if kind not in KINDS:
        raise ValueError("尽调对象类型不正确")
    if kind == "public":
        if instrument_id is None:
            raise ValueError("公募基金必须关联一只基金")
        row = conn.execute(
            "SELECT id FROM dd_subjects WHERE instrument_id=?", (instrument_id,)
        ).fetchone()
        if row is not None:
            return get_subject(conn, row["id"])
        parent_id = None
    elif kind == "product":
        parent = get_subject(conn, parent_id) if parent_id is not None else None
        if parent is None or parent["kind"] != "manager":
            raise ValueError("私募产品必须归属于一个管理人")
        instrument_id = None
    else:
        instrument_id = parent_id = None
    now = clock.stamp()
    cur = conn.execute(
        "INSERT INTO dd_subjects (kind, name, instrument_id, parent_id, benchmark, note,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (kind, name, instrument_id, parent_id, benchmark, note, now, now),
    )
    conn.commit()
    return get_subject(conn, cur.lastrowid)


def list_subjects(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT s.*, (SELECT MAX(r.created_at) FROM dd_reports r"
        " WHERE r.subject_id=s.id AND r.status='done') AS last_report_at"
        " FROM dd_subjects s ORDER BY s.id"
    ).fetchall()
    return [_subject(r) for r in rows]


def update_subject(conn, sid: int, **fields) -> dict:
    bad = [k for k in fields if k not in EDITABLE]
    if bad:
        raise ValueError("不能修改这些字段：" + "、".join(bad))
    sets, args = [], []
    for key, value in fields.items():
        if key == "nav_columns":
            sets.append("nav_columns_json=?")
            args.append(_dumps(value) if value is not None else None)
        else:
            sets.append(f"{key}=?")
            args.append(value)
    if sets:
        sets.append("updated_at=?")
        args += [clock.stamp(), sid]
        conn.execute(f"UPDATE dd_subjects SET {', '.join(sets)} WHERE id=?", args)
        conn.commit()
    return get_subject(conn, sid)


def children(conn, sid: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM dd_subjects WHERE parent_id=? ORDER BY id", (sid,)
    ).fetchall()
    return [_subject(r) for r in rows]


def delete_subject(conn, sid: int) -> None:
    if conn.execute(
        "SELECT 1 FROM dd_subjects WHERE parent_id=?", (sid,)
    ).fetchone() is not None:
        raise SubjectInUse("该管理人名下还有产品，请先删除产品")
    conn.execute(
        "UPDATE library_items SET dd_subject_id=NULL, dd_role=NULL WHERE dd_subject_id=?",
        (sid,),
    )
    conn.execute("DELETE FROM dd_reports WHERE subject_id=?", (sid,))
    conn.execute("DELETE FROM dd_subjects WHERE id=?", (sid,))
    conn.commit()


def scope_ids(conn, sid: int) -> list[int]:
    """Subject ids whose library material is searched for this subject (Q132).

    Manager: itself and all its products. Product: itself and its manager.
    Public: itself only (its material is matched by instrument_id by the caller).
    """
    subject = get_subject(conn, sid)
    if subject is None:
        return []
    ids = [sid]
    if subject["kind"] == "manager":
        ids += [c["id"] for c in children(conn, sid)]
    elif subject["kind"] == "product" and subject["parent_id"] is not None:
        ids.append(subject["parent_id"])
    return ids


def _report(row) -> dict:
    return {
        "id": row["id"],
        "subject_id": row["subject_id"],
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


def insert_report(conn, sid: int, record: dict) -> int:
    cur = conn.execute(
        "INSERT INTO dd_reports (subject_id, status, created_at, model, prompt_tokens,"
        " completion_tokens, template_json, sources_json, content_json, error)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (sid, *_values(record)),
    )
    conn.commit()
    return cur.lastrowid


def save_report(conn, rid: int, record: dict) -> None:
    conn.execute(
        "UPDATE dd_reports SET status=?, created_at=?, model=?, prompt_tokens=?,"
        " completion_tokens=?, template_json=?, sources_json=?, content_json=?, error=?"
        " WHERE id=?",
        (*_values(record), rid),
    )
    conn.commit()


def get_report(conn, rid: int) -> dict | None:
    row = conn.execute("SELECT * FROM dd_reports WHERE id=?", (rid,)).fetchone()
    return _report(row) if row is not None else None


def list_reports(conn, sid: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, status, created_at, error FROM dd_reports WHERE subject_id=?"
        " ORDER BY created_at DESC, id DESC",
        (sid,),
    ).fetchall()
    return [dict(r) for r in rows]


def latest_running(conn, sid: int) -> dict | None:
    row = conn.execute(
        "SELECT * FROM dd_reports WHERE subject_id=? AND status='running'"
        " ORDER BY id DESC LIMIT 1",
        (sid,),
    ).fetchone()
    return _report(row) if row is not None else None
