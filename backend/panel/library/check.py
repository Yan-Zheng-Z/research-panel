"""Library consistency check, repair and vector rebuild.

``check`` is read-only and does no network or embedding. ``repair`` and ``rebuild_vectors``
embed the STORED chunk texts (``header + "\\n" + body``), never re-parse sources (dataset
rows may have left the cache), in slices outside ``ctx.lock``; every write re-checks the
workspace. Never logs text.
"""

import logging
import threading
import time

from panel import settings_store
from panel.docs import repo as docs_repo
from panel.errors import ApiError
from panel.library import embed, ingest
from panel.library import repo as lib
from panel.library.search import index_model
from panel.workspaces import workspace_dir

log = logging.getLogger("panel.library")

SLICE = 64
_MISSING_FILE_REASON = "原文件缺失，请重新添加"

_state_lock = threading.Lock()
_state: dict[str, dict] = {}


class _WorkspaceChanged(Exception):
    pass


def _same(ctx, ws: str) -> bool:
    return ctx.workspace_id == ws and ctx.conn is not None


def _missing_rows(conn, model: str) -> list[tuple[int, str]]:
    rows = conn.execute(
        "SELECT c.id, c.header, c.body FROM library_chunks c WHERE NOT EXISTS "
        "(SELECT 1 FROM library_vectors v WHERE v.chunk_id=c.id AND v.model=?) ORDER BY c.id",
        (model,),
    ).fetchall()
    return [(r[0], r[1] + "\n" + r[2]) for r in rows]


def _missing_files(conn, ws_dir) -> list[int]:
    out = []
    items = conn.execute(
        "SELECT id, origin, origin_ref, sha256, ext FROM library_items "
        "WHERE origin IN ('raw','document') AND status!='failed' ORDER BY id"
    ).fetchall()
    for it in items:
        if it["origin"] == "raw":
            path = lib.raw_path(ws_dir, it["sha256"] or "", it["ext"] or "bin") if it["sha256"] else None
        else:
            doc = docs_repo.get_file(conn, int(it["origin_ref"])) if str(it["origin_ref"]).isdigit() else None
            path = docs_repo.file_path(ws_dir / "files", doc) if doc else None
        if path is None or not path.is_file():
            out.append(it["id"])
    return out


def _empty_items(conn) -> list[int]:
    """Items marked indexed that hold no chunks at all."""
    return [r[0] for r in conn.execute(
        "SELECT id FROM library_items WHERE status='indexed' AND NOT EXISTS "
        "(SELECT 1 FROM library_chunks c WHERE c.item_id=library_items.id) ORDER BY id")]


def _count(conn, sql: str, *args) -> int:
    return conn.execute(sql, args).fetchone()[0]


def check(conn, ws_dir, model: str) -> dict:
    return {
        "items": _count(conn, "SELECT COUNT(*) FROM library_items"),
        "chunks": _count(conn, "SELECT COUNT(*) FROM library_chunks"),
        "vectors": _count(conn, "SELECT COUNT(*) FROM library_vectors WHERE model=?", model),
        "fts": _count(conn, "SELECT COUNT(*) FROM library_fts"),
        "missing_vectors": [cid for cid, _ in _missing_rows(conn, model)],
        "orphan_vectors": _count(
            conn, "SELECT COUNT(*) FROM library_vectors "
                  "WHERE chunk_id NOT IN (SELECT id FROM library_chunks)"),
        "orphan_fts": _count(
            conn, "SELECT COUNT(*) FROM library_fts "
                  "WHERE rowid NOT IN (SELECT id FROM library_chunks)"),
        "missing_files": _missing_files(conn, ws_dir),
        "empty_items": _empty_items(conn),
    }


def _fill_missing(ctx, ws: str, model: str, progress=None) -> int:
    """Embed every chunk lacking a vector under ``model`` (stored texts, slices outside the
    lock) and write them after re-checking the workspace. Returns how many were written."""
    with ctx.lock:
        if not _same(ctx, ws):
            raise _WorkspaceChanged
        rows = _missing_rows(ctx.conn, model)
    if not rows:
        return 0
    embedder = embed.get_embedder()
    if progress is not None:
        progress["total"] = progress.get("total", 0) + len(rows)
    pairs: list[tuple[int, str, bytes]] = []
    for i in range(0, len(rows), SLICE):
        part = rows[i:i + SLICE]
        with ctx.lock:
            if not _same(ctx, ws):
                raise _WorkspaceChanged
        vecs = embedder.embed([t for _, t in part])
        pairs.extend((cid, t, embed.to_blob(v)) for (cid, t), v in zip(part, vecs))
        if progress is not None:
            progress["done"] = progress.get("done", 0) + len(part)
    with ctx.lock:
        if not _same(ctx, ws):
            raise _WorkspaceChanged
        # chunk ids are reused after a re-ingest: keep a vector only if the chunk still has
        # the text that was embedded and nothing has stored a vector for it meanwhile
        current = {r[0]: r[1] + chr(10) + r[2] for r in ctx.conn.execute(
            "SELECT id, header, body FROM library_chunks "
            "WHERE NOT EXISTS (SELECT 1 FROM library_vectors v "
            "WHERE v.chunk_id=library_chunks.id AND v.model=?)", (model,))}
        keep = [(cid, blob) for cid, text, blob in pairs if current.get(cid) == text]
        lib.put_vectors(ctx.conn, model, keep)
    return len(keep)


def repair(ctx) -> dict:
    ctx.ensure_connection()
    with ctx.lock:
        ws = ctx.workspace_id
        conn = ctx.conn
        model = index_model(conn)
        v = conn.execute(
            "DELETE FROM library_vectors WHERE chunk_id NOT IN (SELECT id FROM library_chunks)"
        ).rowcount
        f = conn.execute(
            "DELETE FROM library_fts WHERE rowid NOT IN (SELECT id FROM library_chunks)"
        ).rowcount
        conn.commit()
        failed = _missing_files(conn, workspace_dir(ctx.data_root, ws))
        for iid in failed:
            lib.set_status(conn, iid, "failed", _MISSING_FILE_REASON)
        requeued = _empty_items(conn)  # items whose source is gone were just marked failed
        for iid in requeued:
            lib.set_status(conn, iid, "pending")
        missing = len(_missing_rows(conn, model))
    for iid in requeued:
        ingest.enqueue(ctx, iid)
    added, skipped, error = 0, 0, None
    if missing:
        if model != embed.get_embedder().model_id:
            skipped = missing  # cannot produce vectors for a model that is not installed
        else:
            try:
                added = _fill_missing(ctx, ws, model)
            except _WorkspaceChanged:
                raise ApiError(409, "工作空间已切换，修复已中止") from None
            except embed.ModelMissing as e:
                error = str(e)[:100] or "向量模型文件缺失，请重新安装"
    return {"orphans_removed": v + f, "vectors_added": added, "vectors_skipped": skipped,
            "vectors_error": error, "failed_items": failed, "requeued": requeued}


# ---- rebuild ----------------------------------------------------------------------


def rebuild_status(ctx) -> dict:
    with ctx.lock:
        ws = ctx.workspace_id
    with _state_lock:
        s = _state.get(ws)
        if s is None:
            return {"state": "idle", "done": 0, "total": 0, "error": None, "model": None}
        return {"state": s["state"], "done": s["done"], "total": s["total"],
                "error": s["error"], "model": s["model"]}


def join_rebuild(timeout: float = 10.0) -> None:
    """Test hook: wait for every workspace's rebuild thread."""
    deadline = time.monotonic() + timeout
    with _state_lock:
        threads = [s["thread"] for s in _state.values() if s["thread"] is not None]
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))


def _safe_error(e: Exception) -> str:
    if isinstance(e, embed.ModelMissing) and str(e):
        return str(e)[:100]
    return f"重建失败：{type(e).__name__}"


def _rebuild(ctx, ws: str, model: str, s: dict) -> None:
    try:
        for _ in range(3):  # chunks added while embedding get another pass
            _fill_missing(ctx, ws, model, s)
            with ctx.lock:
                if not _same(ctx, ws):
                    raise _WorkspaceChanged
                if _missing_rows(ctx.conn, model):
                    continue
                settings_store.set_many(ctx.conn, {"library.index_model": model})
                ctx.conn.execute("DELETE FROM library_vectors WHERE model!=?", (model,))
                ctx.conn.commit()
            with _state_lock:
                s["state"] = "done"
            return
        raise RuntimeError("chunks kept changing")
    except _WorkspaceChanged:
        with _state_lock:
            s["state"], s["error"] = "error", "工作空间已切换，重建已中止"
    except Exception as e:  # noqa: BLE001 - setting and old vectors stay untouched
        log.info("library rebuild failed error=%s", type(e).__name__)
        with _state_lock:
            s["state"], s["error"] = "error", _safe_error(e)


def rebuild_vectors(ctx, new_model: str | None = None) -> dict:
    """Start a background rebuild of all vectors under ``new_model`` (default: the installed
    embedder's model). The setting is switched and old-model rows deleted only after every
    chunk has a new vector; a failure keeps the old state. Returns the status."""
    ctx.ensure_connection()
    model = embed.get_embedder().model_id
    if new_model not in (None, "", model):
        raise ApiError(422, "只能重建为当前已安装的向量模型", field="model")
    with ctx.lock:
        ws = ctx.workspace_id
    with _state_lock:
        s = _state.get(ws)
        if s is not None and s["thread"] is not None and s["thread"].is_alive():
            return {"state": "running", "done": s["done"], "total": s["total"],
                    "error": None, "model": s["model"]}
        s = {"state": "running", "done": 0, "total": 0, "error": None, "model": model,
             "thread": None}
        t = threading.Thread(target=_rebuild, args=(ctx, ws, model, s), daemon=True,
                             name="library-rebuild")
        s["thread"] = t
        _state[ws] = s
        t.start()
        return {"state": "running", "done": 0, "total": 0, "error": None, "model": model}
