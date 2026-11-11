"""Notes and file attachments for instruments."""

import hashlib
import html as html_lib
import re
import uuid
from pathlib import Path

from panel.clock import stamp
from panel.errors import ApiError

MAX_NOTE_CHARS = 2 * 1024 * 1024
MAX_FILE_BYTES = 200 * 1024 * 1024
MAX_NAME_LEN = 120

_COLS = (
    "id, instrument_id, category, title, filename, rel_path, size, sha256, "
    "source_url, created_at"
)
_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')


def _now() -> str:
    return stamp()


def get_note(conn, iid: int) -> dict | None:
    row = conn.execute(
        "SELECT html, updated_at FROM notes WHERE instrument_id=?", (iid,)
    ).fetchone()
    return {"html": row["html"], "updated_at": row["updated_at"]} if row else None


def save_note(conn, iid: int, html: str) -> dict:
    if len(html) > MAX_NOTE_CHARS:
        raise ApiError(422, "笔记过长", field="html")
    now = _now()
    conn.execute(
        "INSERT INTO notes (instrument_id, html, updated_at) VALUES (?,?,?) "
        "ON CONFLICT(instrument_id) DO UPDATE SET html=excluded.html, "
        "updated_at=excluded.updated_at",
        (iid, html, now),
    )
    conn.commit()
    return {"html": html, "updated_at": now}


def _has_ai_section(html: str, message_id: int) -> bool:
    """True when the note already holds the AI section of this message, whatever the
    attribute order or spacing the editor used when it re-serialised the HTML."""
    if not html or "data-message" not in html:
        return False
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    return any(
        (sec.get("data-message") or "").strip() == str(message_id)
        for sec in soup.find_all("section", attrs={"data-source": "ai"})
    )


def append_ai_note(conn, iid: int, text: str, message_id: int) -> bool:
    """Append an AI answer to the instrument's note as ``<section data-source="ai"
    data-message="<id>">``. ``text`` is plain text: it is HTML-escaped here, one ``<p>``
    per line. Library indexing skips these sections (Q96). Saving the same message twice
    is a no-op (returns False)."""
    marker = f'data-source="ai" data-message="{int(message_id)}"'
    note = get_note(conn, iid)
    current = note["html"] if note else ""
    if _has_ai_section(current, int(message_id)):
        return False
    body = "".join(
        f"<p>{html_lib.escape(line)}</p>" for line in (text or "").splitlines() if line.strip()
    )
    save_note(conn, iid, current + f"<section {marker}>{body}</section>")
    return True


def safe_filename(name: str) -> str:
    # keep only the last path component, then strip reserved characters
    name = re.split(r"[\\/]", name or "")[-1]
    name = _BAD_CHARS.sub("", name).replace("..", "").strip().strip(".").strip()
    if not name:
        name = "file"
    if len(name) > MAX_NAME_LEN:
        stem, dot, ext = name.rpartition(".")
        if dot and 0 < len(ext) <= 10:
            name = stem[: MAX_NAME_LEN - len(ext) - 1] + "." + ext
        else:
            name = name[:MAX_NAME_LEN]
    return name


def _row(r) -> dict:
    return {k: r[k] for k in r.keys()}


def list_files(conn, iid: int) -> list[dict]:
    rows = conn.execute(
        f"SELECT {_COLS} FROM documents WHERE instrument_id=? ORDER BY id DESC",
        (iid,),
    ).fetchall()
    return [_row(r) for r in rows]


def get_file(conn, doc_id: int) -> dict | None:
    r = conn.execute(
        f"SELECT {_COLS} FROM documents WHERE id=?", (doc_id,)
    ).fetchone()
    return _row(r) if r else None


def save_file(
    conn,
    files_dir: Path,
    iid: int,
    category: str,
    title: str,
    filename: str,
    data: bytes,
    source_url: str | None = None,
) -> dict:
    if len(data) > MAX_FILE_BYTES:
        raise ApiError(422, "文件过大（上限 200 MB）", field="file")
    sha = hashlib.sha256(data).hexdigest()
    dup = conn.execute(
        f"SELECT {_COLS} FROM documents WHERE instrument_id=? AND sha256=?",
        (iid, sha),
    ).fetchone()
    if dup:
        if source_url and not dup["source_url"]:
            conn.execute(
                "UPDATE documents SET source_url=?, category=CASE WHEN ?='research' "
                "THEN 'research' ELSE category END WHERE id=?",
                (source_url, category, dup["id"]),
            )
            conn.commit()
            return get_file(conn, dup["id"])
        return _row(dup)
    inst = conn.execute(
        "SELECT kind, code FROM instruments WHERE id=?", (iid,)
    ).fetchone()
    if inst is None:
        raise ApiError(404, "标的不存在")
    safe = safe_filename(filename)
    stored = f"{uuid.uuid4().hex[:8]}_{safe}"
    sub = f"instruments/{inst['kind']}_{inst['code']}"
    target_dir = Path(files_dir) / sub
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / stored
    target.write_bytes(data)
    try:
        cur = conn.execute(
            "INSERT INTO documents (instrument_id, category, title, filename, "
            "rel_path, size, sha256, source_url, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (iid, category, title or safe, stored, f"{sub}/{stored}", len(data),
             sha, source_url, _now()),
        )
        conn.commit()
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return get_file(conn, cur.lastrowid)


def file_path(files_dir: Path, doc: dict) -> Path:
    return Path(files_dir) / doc["rel_path"]


def delete_file(conn, files_dir: Path, doc_id: int) -> bool:
    doc = get_file(conn, doc_id)
    if doc is None:
        return False
    try:
        file_path(files_dir, doc).unlink(missing_ok=True)
    except OSError:
        pass
    conn.execute("DELETE FROM documents WHERE id=?", (doc_id,))
    conn.commit()
    return True
