"""Library storage: items, chunks (+ FTS), vectors, extracted facts."""

from pathlib import Path

import numpy as np

from panel.clock import stamp

_ITEM_COLS = (
    "kind", "title", "instrument_id", "industry", "doc_date", "source_url", "origin",
    "origin_ref", "sha256", "ext", "size", "text_source", "status", "error",
    "ai_generated", "added_at", "indexed_at", "extracted_at", "dd_subject_id", "dd_role",
)
_FACT_COLS = ("chunk_id", "metric", "value", "unit", "period", "subject", "quote", "page")


def raw_path(ws_dir: Path, sha: str, ext: str) -> Path:
    return Path(ws_dir) / "library" / "raw" / sha[:2] / f"{sha}.{ext}"


def upsert_item(conn, **fields) -> tuple[int, bool]:
    """Insert by (origin, origin_ref). Existing -> (id, False) plus an event row."""
    now = stamp()
    row = conn.execute(
        "SELECT id FROM library_items WHERE origin=? AND origin_ref=?",
        (fields["origin"], fields["origin_ref"]),
    ).fetchone()
    if row:
        conn.execute(
            "INSERT INTO library_item_events (item_id, at, via) VALUES (?,?,?)",
            (row["id"], now, fields.get("kind") or fields["origin"]),
        )
        conn.commit()
        return row["id"], False
    data = {"status": "pending", "ai_generated": 0, "added_at": now, **fields}
    cols = [c for c in _ITEM_COLS if c in data]
    cur = conn.execute(
        f"INSERT INTO library_items ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
        [data[c] for c in cols],
    )
    conn.commit()
    return cur.lastrowid, True


def get_item(conn, item_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM library_items WHERE id=?", (item_id,)).fetchone()
    return dict(row) if row else None


def list_items(
    conn, *, instrument_id=None, kind=None, date_from=None, date_to=None,
    q_title=None, dd_subject_ids=None, dd_role=None, limit=200,
) -> list[dict]:
    where, args = [], []
    if instrument_id is not None:
        where.append("instrument_id=?")
        args.append(instrument_id)
    if kind:
        where.append("kind=?")
        args.append(kind)
    if date_from:
        where.append("doc_date>=?")
        args.append(date_from)
    if date_to:
        where.append("doc_date<=?")
        args.append(date_to)
    if dd_subject_ids:
        where.append(f"dd_subject_id IN ({','.join('?' * len(dd_subject_ids))})")
        args += [int(x) for x in dd_subject_ids]
    if dd_role:
        where.append("dd_role=?")
        args.append(dd_role)
    if q_title:
        esc = q_title.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("title LIKE ? ESCAPE '\\'")
        args.append(f"%{esc}%")
    sql = "SELECT * FROM library_items"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY COALESCE(doc_date, added_at) DESC, id DESC LIMIT ?"
    return [dict(r) for r in conn.execute(sql, (*args, int(limit))).fetchall()]


def set_status(conn, item_id: int, status: str, error: str | None = None) -> None:
    indexed = stamp() if status == "indexed" else None
    conn.execute(
        "UPDATE library_items SET status=?, error=?, "
        "indexed_at=COALESCE(?, indexed_at) WHERE id=?",
        (status, error, indexed, item_id),
    )
    conn.commit()


def _drop_chunks(conn, item_id: int) -> None:
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM library_chunks WHERE item_id=?", (item_id,))]
    if ids:
        marks = ",".join("?" * len(ids))
        conn.execute(f"DELETE FROM library_fts WHERE rowid IN ({marks})", ids)
        conn.execute(f"DELETE FROM library_vectors WHERE chunk_id IN ({marks})", ids)
    conn.execute("DELETE FROM library_facts WHERE item_id=?", (item_id,))
    conn.execute("DELETE FROM library_chunks WHERE item_id=?", (item_id,))


def replace_chunks(conn, item_id: int, chunks: list[dict], commit: bool = True) -> list[int]:
    """Swap an item's chunks; keeps FTS in sync, drops old vectors and facts.
    ``commit=False`` leaves the transaction open for the caller to commit."""
    ids: list[int] = []
    try:
        _drop_chunks(conn, item_id)
        conn.execute("UPDATE library_items SET extracted_at=NULL WHERE id=?", (item_id,))
        for seq, ch in enumerate(chunks):
            cur = conn.execute(
                "INSERT INTO library_chunks (item_id, seq, header, body, page, heading, "
                "block_kind, ocr, start, end) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (item_id, seq, ch.get("header") or "", ch["body"], ch.get("page"),
                 ch.get("heading"), ch.get("block_kind") or "text", int(ch.get("ocr") or 0),
                 ch.get("start"), ch.get("end")),
            )
            conn.execute(
                "INSERT INTO library_fts (rowid, body) VALUES (?,?)", (cur.lastrowid, ch["body"])
            )
            ids.append(cur.lastrowid)
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    return ids


def put_vectors(conn, model: str, pairs: list[tuple[int, bytes]], commit: bool = True) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO library_vectors (chunk_id, model, vec) VALUES (?,?,?)",
        [(cid, model, vec) for cid, vec in pairs],
    )
    if commit:
        conn.commit()


def vectors(conn, model: str, chunk_ids: list[int] | None = None) -> tuple[list[int], np.ndarray]:
    sql = "SELECT chunk_id, vec FROM library_vectors WHERE model=?"
    args: list = [model]
    if chunk_ids is not None:
        if not chunk_ids:
            return [], np.zeros((0, 0), dtype=np.float32)
        sql += f" AND chunk_id IN ({','.join('?' * len(chunk_ids))})"
        args += list(chunk_ids)
    rows = conn.execute(sql + " ORDER BY chunk_id", args).fetchall()
    if not rows:
        return [], np.zeros((0, 0), dtype=np.float32)
    ids = [r[0] for r in rows]
    mat = np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
    return ids, mat


def add_facts(conn, item_id: int, model: str, facts: list[dict]) -> int:
    now = stamp()
    rows = [(item_id, *(f.get(c) for c in _FACT_COLS)) for f in facts]
    conn.executemany(
        "INSERT INTO library_facts (item_id, chunk_id, metric, value, unit, period, subject, "
        "quote, page, model, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [(*r[:9], model, now) for r in rows],
    )
    conn.execute("UPDATE library_items SET extracted_at=? WHERE id=?", (now, item_id))
    conn.commit()
    return len(rows)


def facts_for(conn, item_ids: list[int]) -> list[dict]:
    if not item_ids:
        return []
    marks = ",".join("?" * len(item_ids))
    rows = conn.execute(
        f"SELECT * FROM library_facts WHERE item_id IN ({marks}) ORDER BY item_id, id", item_ids
    ).fetchall()
    return [dict(r) for r in rows]


def delete_item(conn, ws_dir: Path, item_id: int) -> bool:
    item = get_item(conn, item_id)
    if not item:
        return False
    shared = None
    try:
        _drop_chunks(conn, item_id)
        conn.execute("DELETE FROM library_item_events WHERE item_id=?", (item_id,))
        conn.execute("DELETE FROM library_items WHERE id=?", (item_id,))
        if item["origin"] == "raw" and item["sha256"]:
            shared = conn.execute(
                "SELECT 1 FROM library_items WHERE sha256=? AND origin='raw' LIMIT 1",
                (item["sha256"],),
            ).fetchone()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    if item["origin"] == "raw" and item["sha256"] and not shared:
        try:
            raw_path(ws_dir, item["sha256"], item["ext"] or "").unlink(missing_ok=True)
        except OSError:
            pass
    return True


def searchable_clause() -> str:
    return "ai_generated=0"
