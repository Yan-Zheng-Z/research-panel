"""AI workspace conversations and messages (tables ``conversations`` / ``chat_messages``).

Callers hold ``ctx.lock``. Every write commits. ``context_json`` always reads back with
the defaults filled in (see :data:`DEFAULT_CONTEXT`).

Message roles: ``user``, ``assistant`` and ``summary`` (Q95: a compressed digest of the
earliest turns; its ``sources`` is ``{"covers_until": <last message id it replaces>}``).
Compressed messages stay in the table; they are only no longer sent to the model.
"""

import json

from panel.clock import stamp

DEFAULT_CONTEXT: dict = {
    "instrument_data": True,
    "library": True,
    "briefing": False,
    "instruments": [],
    "items": [],
    "archive": [],
}
_FLAGS = ("instrument_data", "library", "briefing")
_LISTS = ("instruments", "items", "archive")
_META = ("deleted_count", "prompt_tokens", "completion_tokens", "edited", "excluded")


def normalize_context(raw) -> dict:
    """Defaults + known keys only: flags as bool, lists as unique ints."""
    out = {key: (list(v) if isinstance(v, list) else v) for key, v in DEFAULT_CONTEXT.items()}
    if not isinstance(raw, dict):
        return out
    for key in _FLAGS:
        if key in raw:
            out[key] = bool(raw[key])
    for key in _LISTS:
        values = raw.get(key)
        if isinstance(values, list):
            ids = []
            for v in values:
                try:
                    ids.append(int(v))
                except (TypeError, ValueError):
                    continue
            out[key] = list(dict.fromkeys(ids))
    return out


def _conversation(row) -> dict:
    out = dict(row)
    try:
        raw = json.loads(out.pop("context_json") or "{}")
    except ValueError:
        raw = {}
    out["context"] = normalize_context(raw)
    return out


def create_conversation(conn, instrument_id: int | None, title: str) -> int:
    now = stamp()
    cur = conn.execute(
        "INSERT INTO conversations (instrument_id, title, context_json, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (instrument_id, title, json.dumps(DEFAULT_CONTEXT, ensure_ascii=False), now, now),
    )
    conn.commit()
    return cur.lastrowid


def get_conversation(conn, cid: int) -> dict | None:
    row = conn.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
    return _conversation(row) if row else None


def list_conversations(conn, instrument_id: int | None, general: bool) -> list[dict]:
    """``general`` → the 综合工作区 (no instrument); else one instrument's (or all when None)."""
    sql = "SELECT * FROM conversations"
    args: list = []
    if general:
        sql += " WHERE instrument_id IS NULL"
    elif instrument_id is not None:
        sql += " WHERE instrument_id=?"
        args.append(instrument_id)
    sql += " ORDER BY updated_at DESC, id DESC"
    return [_conversation(r) for r in conn.execute(sql, args).fetchall()]


def _touch(conn, cid: int) -> None:
    conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (stamp(), cid))


def rename(conn, cid: int, title: str) -> bool:
    cur = conn.execute(
        "UPDATE conversations SET title=?, updated_at=? WHERE id=?", (title, stamp(), cid)
    )
    conn.commit()
    return cur.rowcount > 0


def delete_conversation(conn, cid: int) -> bool:
    try:
        conn.execute("DELETE FROM chat_messages WHERE conversation_id=?", (cid,))
        cur = conn.execute("DELETE FROM conversations WHERE id=?", (cid,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return cur.rowcount > 0


def set_context(conn, cid: int, ctx: dict) -> dict:
    """Merge ``ctx`` over the stored context; returns the normalized result."""
    current = get_conversation(conn, cid)
    if current is None:
        raise KeyError(cid)
    merged = normalize_context({**current["context"], **(ctx or {})})
    conn.execute(
        "UPDATE conversations SET context_json=?, updated_at=? WHERE id=?",
        (json.dumps(merged, ensure_ascii=False), stamp(), cid),
    )
    conn.commit()
    return merged


def add_message(conn, cid: int, role: str, content: str, **meta) -> int:
    """``meta``: ``sources`` (JSON-able), ``deleted_count``, ``prompt_tokens``,
    ``completion_tokens``, ``edited``, ``excluded``."""
    sources = meta.get("sources")
    values = {key: meta.get(key) for key in _META}
    cur = conn.execute(
        "INSERT INTO chat_messages (conversation_id, role, content, sources_json, deleted_count,"
        " prompt_tokens, completion_tokens, edited, excluded, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            cid,
            role,
            content,
            None if sources is None else json.dumps(sources, ensure_ascii=False, default=str),
            int(values["deleted_count"] or 0),
            values["prompt_tokens"],
            values["completion_tokens"],
            1 if values["edited"] else 0,
            1 if values["excluded"] else 0,
            stamp(),
        ),
    )
    _touch(conn, cid)
    conn.commit()
    return cur.lastrowid


def _message(row) -> dict:
    out = dict(row)
    raw = out.pop("sources_json")
    try:
        out["sources"] = json.loads(raw) if raw else None
    except ValueError:
        out["sources"] = None
    out["edited"] = bool(out["edited"])
    out["excluded"] = bool(out["excluded"])
    return out


def messages(conn, cid: int, include_excluded: bool = False) -> list[dict]:
    sql = "SELECT * FROM chat_messages WHERE conversation_id=?"
    if not include_excluded:
        sql += " AND excluded=0"
    return [_message(r) for r in conn.execute(sql + " ORDER BY id", (cid,)).fetchall()]


def get_message(conn, mid: int) -> dict | None:
    row = conn.execute("SELECT * FROM chat_messages WHERE id=?", (mid,)).fetchone()
    return _message(row) if row else None


def update_message(conn, mid: int, content: str, edited: bool = True) -> bool:
    cur = conn.execute(
        "UPDATE chat_messages SET content=?, edited=? WHERE id=?", (content, 1 if edited else 0, mid)
    )
    conn.commit()
    return cur.rowcount > 0


def exclude_messages(conn, ids: list[int]) -> int:
    ids = [int(i) for i in ids or []]
    if not ids:
        return 0
    marks = ",".join("?" * len(ids))
    cur = conn.execute(f"UPDATE chat_messages SET excluded=1 WHERE id IN ({marks})", ids)
    conn.commit()
    return cur.rowcount
