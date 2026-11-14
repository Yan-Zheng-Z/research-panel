"""Library ingest queue: one background worker per workspace, items processed in order.

Per item: load the source (raw file / attachment / cached dataset row / note) under
``ctx.lock``, then parse -> chunk -> embed outside the lock, then write chunks + vectors
under the lock after re-checking the workspace. A workspace switch discards the write
and stops that workspace's queue; unfinished items stay ``pending``. Never logs text.
"""

import hashlib
import json
import logging
import os
import threading
import time
from collections import deque
from urllib.parse import urlsplit

from panel import net, settings_store
from panel.clock import stamp
from panel.data import web_fetch
from panel.docs import repo as docs_repo
from panel.errors import ApiError
from panel.library import chunk as chunk_mod
from panel.library import embed, extract
from panel.library import parse as parse_mod
from panel.library import repo as lib
from panel.library.parse import ParseError
from panel.workspaces import workspace_dir

log = logging.getLogger("panel.library")

MAX_FILE_BYTES = 50 * 1024 * 1024
EMBED_SLICE = 64
MAX_ATTEMPTS = 3  # automatic tries per item; a file that kills the process must not loop
_RAW_ORIGINS = ("raw", "document")
# (instrument kind, dataset) -> library kind
_DATASETS = {("stock", "news"): "news", ("stock", "notices"): "notice",
             ("fund", "announcements"): "notice"}


# Called after an item is indexed, outside the lock (tests replace it).
_extract = extract.run

_qlock = threading.Lock()
_queues: dict[str, dict] = {}


# ---- helpers ----------------------------------------------------------------------


def _same(ctx, ws: str) -> bool:
    return ctx.workspace_id == ws and ctx.conn is not None


def _ext(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _ws_dir(ctx, ws: str):
    return workspace_dir(ctx.data_root, ws)


def _touch(conn, item_id: int, via: str) -> None:
    conn.execute(
        "INSERT INTO library_item_events (item_id, at, via) VALUES (?,?,?)",
        (item_id, stamp(), via),
    )
    conn.commit()


def _link_dd(conn, item_id: int, dd_subject_id, dd_role) -> bool:
    """Attach an existing item to a due-diligence subject (or set/replace its role for the
    same subject). Never moves an item off another subject; returns True in that case."""
    if dd_subject_id is None:
        return False
    cur = conn.execute(
        "UPDATE library_items SET dd_subject_id=?, dd_role=COALESCE(?, dd_role) "
        "WHERE id=? AND (dd_subject_id IS NULL OR dd_subject_id=?)",
        (dd_subject_id, dd_role, item_id, dd_subject_id))
    conn.commit()
    return cur.rowcount == 0


def _dup(item_id: int, duplicate: bool, elsewhere: bool) -> dict:
    out = {"item_id": item_id, "duplicate": duplicate}
    if elsewhere:
        out["linked_elsewhere"] = True
    return out


def _item_by_sha(conn, sha: str) -> int | None:
    row = conn.execute(
        "SELECT id FROM library_items WHERE sha256=? AND origin IN ('raw','document') "
        "ORDER BY id LIMIT 1", (sha,),
    ).fetchone()
    return row["id"] if row else None


def _doc_fields(doc: dict) -> dict:
    return {
        "kind": "research" if doc["category"] == "research" else "document",
        "title": doc["title"] or doc["filename"],
        "instrument_id": doc["instrument_id"],
        "source_url": doc["source_url"],
        "origin": "document",
        "origin_ref": str(doc["id"]),
        "sha256": doc["sha256"],
        "ext": _ext(doc["filename"]),
        "size": doc["size"],
    }


def _row_key(row: dict) -> tuple[str, str]:
    title = str(row.get("title") or "").strip()
    when = str(row.get("published_at") or row.get("date") or "").strip()
    return title, when


def _row_hash(title: str, when: str) -> str:
    return hashlib.sha1((title + when).encode("utf-8")).hexdigest()[:12]


def _strip_ai_sections(html: str) -> str:
    """Note HTML without the AI-written ``<section data-source="ai">`` parts (Q96)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "lxml")
    for sec in soup.find_all("section", attrs={"data-source": "ai"}):
        sec.decompose()
    return str(soup)



def _reason(e: Exception) -> str:
    if isinstance(e, (ParseError, embed.ModelMissing)) and str(e):
        return str(e)[:100]
    if isinstance(e, OSError):
        return "原文件缺失或无法读取"
    return f"入库失败：{type(e).__name__}"


# ---- adding items -----------------------------------------------------------------


def add_file(
    ctx, filename: str, data: bytes, *, instrument_id: int | None, industry: str | None = None,
    kind="upload", title: str | None = None, source_url: str | None = None,
    doc_date: str | None = None, expected_ws: str | None = None,
    dd_subject_id: int | None = None, dd_role: str | None = None,
) -> dict:
    if len(data) > MAX_FILE_BYTES:
        raise ApiError(422, "文件过大（上限 50 MB）", field="file")
    ctx.ensure_connection()
    sha = hashlib.sha256(data).hexdigest()
    name = docs_repo.safe_filename(filename)
    ext = _ext(name) or "bin"
    meta = {"kind": kind, "industry": industry,
            "source_url": source_url, "doc_date": doc_date}
    if dd_subject_id is not None:
        meta["dd_subject_id"] = dd_subject_id
        meta["dd_role"] = dd_role
    with ctx.lock:
        ws = ctx.workspace_id
        if expected_ws is not None and not _same(ctx, expected_ws):
            raise ApiError(409, "工作空间已切换，已放弃保存")
        existing = _item_by_sha(ctx.conn, sha)
        if existing is not None:
            _touch(ctx.conn, existing, kind)
            elsewhere = _link_dd(ctx.conn, existing, dd_subject_id, dd_role)
            return _dup(existing, True, elsewhere)
        doc = ctx.conn.execute(
            "SELECT id, instrument_id, title, filename FROM documents WHERE sha256=? "
            "ORDER BY id LIMIT 1", (sha,),
        ).fetchone()
        elsewhere = False
        if doc is not None:
            item_id, created = lib.upsert_item(
                ctx.conn, **meta,
                title=title or doc["title"] or name,
                instrument_id=instrument_id if instrument_id is not None else doc["instrument_id"],
                origin="document", origin_ref=str(doc["id"]), sha256=sha,
                ext=_ext(doc["filename"]) or ext, size=len(data),
            )
            if not created:
                elsewhere = _link_dd(ctx.conn, item_id, dd_subject_id, dd_role)
    if doc is not None:
        if created:
            _enqueue(ctx, ws, [item_id])
        return _dup(item_id, not created, elsewhere)

    path = lib.raw_path(_ws_dir(ctx, ws), sha, ext)  # file I/O stays outside the lock
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        part.write_bytes(data)
        os.replace(part, path)
    with ctx.lock:
        if not _same(ctx, ws) or (expected_ws is not None and ws != expected_ws):
            raise ApiError(409, "工作空间已切换，请重试")
        item_id, created = lib.upsert_item(
            ctx.conn, **meta, title=title or name, instrument_id=instrument_id,
            origin="raw", origin_ref=sha,
            sha256=sha, ext=ext, size=len(data),
        )
        if not created:
            elsewhere = _link_dd(ctx.conn, item_id, dd_subject_id, dd_role)
    if created:
        _enqueue(ctx, ws, [item_id])
    return _dup(item_id, not created, elsewhere)


def _web_settings(ctx) -> tuple[str, dict]:
    ctx.ensure_connection()
    with ctx.lock:
        ws = ctx.workspace_id
        settings = settings_store.get_all(ctx.conn)
    if not net.akshare_allowed(settings):
        raise ApiError(422, "联网取数已关闭，无法下载")
    return ws, settings


def add_url(ctx, url: str, *, instrument_id: int | None = None,
            industry: str | None = None, dd_subject_id: int | None = None,
            dd_role: str | None = None) -> dict:
    """Fetch a web page (SSRF-checked, outside the lock) and add it as kind 'url'."""
    ws, settings = _web_settings(ctx)
    try:
        page = web_fetch.fetch_page(url, settings)
    except web_fetch.FetchRefused as e:
        raise ApiError(422, str(e), field="url") from None
    final = page["final_url"]
    if "pdf" in page:
        name = urlsplit(final).path.rsplit("/", 1)[-1]
        if not name.lower().endswith(".pdf"):
            name = "网页.pdf"
        return add_file(ctx, name, page["pdf"], instrument_id=instrument_id, industry=industry,
                        kind="url", source_url=final, expected_ws=ws,
                        dd_subject_id=dd_subject_id, dd_role=dd_role)
    title = (parse_mod.html_to_text(page["html"])[0] or "").strip()
    if not title:
        parts = urlsplit(final)
        title = (parts.hostname or "") + parts.path
    return add_file(ctx, "page.html", page["body"], instrument_id=instrument_id,
                    industry=industry, kind="url", title=title[:200], source_url=final, expected_ws=ws,
                    dd_subject_id=dd_subject_id, dd_role=dd_role)


def add_research(ctx, *, pdf_url: str, title: str, date: str,
                 instrument_id: int | None, industry: str | None) -> dict:
    """Download a research-report PDF (same whitelist as the archive endpoint) and add it."""
    from panel.api import docs as docs_api

    ws, settings = _web_settings(ctx)
    data = docs_api.download_report(settings, pdf_url)
    if not data.startswith(b"%PDF"):
        raise ApiError(422, "下载内容不是 PDF 文件")
    full = f"{date} {title}".strip()
    return add_file(ctx, f"{full}.pdf", data, instrument_id=instrument_id, industry=industry,
                    kind="research", title=full, source_url=pdf_url, doc_date=date or None,
                    expected_ws=ws)


def add_document(ctx, doc_id) -> dict:
    ctx.ensure_connection()
    with ctx.lock:
        ws = ctx.workspace_id
        doc = docs_repo.get_file(ctx.conn, int(doc_id))
        if doc is None:
            raise ApiError(404, "附件不存在")
        existing = _item_by_sha(ctx.conn, doc["sha256"])
        if existing is not None:
            _touch(ctx.conn, existing, "document")
            return {"item_id": existing, "duplicate": True}
        item_id, created = lib.upsert_item(ctx.conn, **_doc_fields(doc))
    if created:
        _enqueue(ctx, ws, [item_id])
    return {"item_id": item_id, "duplicate": not created}


def sync_existing(ctx, instrument_id: int | None = None) -> int:
    """Create items for attachments, cached news / notices / announcements and notes,
    and queue them (plus changed notes and still-pending items). Returns how many queued."""
    ctx.ensure_connection()
    flt = "" if instrument_id is None else " AND i.id=?"
    args = () if instrument_id is None else (instrument_id,)
    with ctx.lock:
        ws = ctx.workspace_id
        conn = ctx.conn
        docs = [dict(r) for r in conn.execute(
            "SELECT d.* FROM documents d JOIN instruments i ON i.id=d.instrument_id "
            f"WHERE 1=1{flt} ORDER BY d.id", args)]
        sets = conn.execute(
            "SELECT d.kind, d.code, d.dataset, d.payload_json, i.id AS iid FROM datasets d "
            "JOIN instruments i ON i.kind=d.kind AND i.code=d.code "
            "WHERE d.dataset IN ('news','notices','announcements')" + flt, args,
        ).fetchall()
        sets = [dict(r) for r in sets]
        notes = [dict(r) for r in conn.execute(
            "SELECT n.instrument_id, n.html, i.name FROM notes n "
            f"JOIN instruments i ON i.id=n.instrument_id WHERE 1=1{flt}", args)]
        items = {(r["origin"], r["origin_ref"]): dict(r) for r in conn.execute(
            "SELECT id, origin, origin_ref, sha256, status, instrument_id FROM library_items")}

    # parsing payloads and note HTML happens outside the lock
    new: list[dict] = []
    shas = {r["sha256"] for r in items.values() if r["origin"] in _RAW_ORIGINS and r["sha256"]}
    for doc in docs:
        if ("document", str(doc["id"])) in items or doc["sha256"] in shas:
            continue
        shas.add(doc["sha256"])
        new.append(_doc_fields(doc))
    seen: set[str] = set()
    for s in sets:
        lib_kind = _DATASETS.get((s["kind"], s["dataset"]))
        if lib_kind is None:
            continue
        try:
            rows = json.loads(s["payload_json"])
        except ValueError:
            continue
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            title, when = _row_key(row)
            if not title:
                continue
            ref = f"{s['kind']}:{s['code']}:{s['dataset']}:{_row_hash(title, when)}"
            if ref in seen or ("dataset", ref) in items:
                continue
            seen.add(ref)
            new.append({"kind": lib_kind, "title": title[:200], "instrument_id": s["iid"],
                        "doc_date": when[:10] or None, "source_url": row.get("url") or None,
                        "origin": "dataset", "origin_ref": ref})
    changed: list[tuple[int, str]] = []
    for n in notes:
        sha = hashlib.sha256(_strip_ai_sections(n["html"]).encode("utf-8")).hexdigest()
        cur = items.get(("note", str(n["instrument_id"])))
        if cur is None:
            new.append({"kind": "note", "title": f"{n['name']} 笔记",
                        "instrument_id": n["instrument_id"], "origin": "note",
                        "origin_ref": str(n["instrument_id"]), "sha256": sha, "ext": "html"})
        elif cur["sha256"] != sha:
            changed.append((cur["id"], sha))
    pending = [r["id"] for r in items.values() if r["status"] == "pending"
               and (instrument_id is None or r["instrument_id"] == instrument_id)]

    queue: list[int] = []
    with ctx.lock:
        if not _same(ctx, ws):
            return 0
        for fields in new:
            item_id, created = lib.upsert_item(ctx.conn, **fields)
            if created:
                queue.append(item_id)
        for item_id, sha in changed:
            ctx.conn.execute(
                "UPDATE library_items SET sha256=?, status='pending', error=NULL, attempts=0 WHERE id=?",
                (sha, item_id),
            )
            queue.append(item_id)
        ctx.conn.commit()
    queue += [i for i in pending if i not in queue]
    if queue:
        _enqueue(ctx, ws, queue)
    return len(queue)


# ---- queue ------------------------------------------------------------------------


def _q(ws: str) -> dict:
    return _queues.setdefault(
        ws, {"queue": deque(), "current": None, "thread": None, "done": 0, "failed": 0,
             "reprocess": set()}
    )


def _enqueue(ctx, ws: str, ids: list[int], *, reprocess: bool = False) -> None:
    with _qlock:
        q = _q(ws)
        for i in ids:
            if i != q["current"] and i not in q["queue"]:
                q["queue"].append(i)
                if reprocess:
                    q["reprocess"].add(i)
        t = q["thread"]
        if t is not None and t.is_alive():
            return
        t = threading.Thread(target=_worker, args=(ctx, ws), daemon=True, name="library-ingest")
        q["thread"] = t
        try:
            t.start()
        except Exception as e:  # noqa: BLE001 - items stay pending; retry restarts the worker
            q["thread"] = None
            log.warning("library ingest thread failed to start: %s", type(e).__name__)


def enqueue(ctx, item_id) -> None:
    ctx.ensure_connection()
    with ctx.lock:
        ws = ctx.workspace_id
    _enqueue(ctx, ws, [int(item_id)])


def retry(ctx, item_id) -> dict:
    ctx.ensure_connection()
    with ctx.lock:
        ws = ctx.workspace_id
        if lib.get_item(ctx.conn, int(item_id)) is None:
            raise ApiError(404, "条目不存在")
        ctx.conn.execute("UPDATE library_items SET attempts=0 WHERE id=?", (int(item_id),))
        lib.set_status(ctx.conn, int(item_id), "pending")
    _enqueue(ctx, ws, [int(item_id)])
    return {"item_id": int(item_id), "status": "pending"}


def reprocess_pdfs(ctx) -> dict:
    """Queue every indexed PDF item for re-chunking + re-embedding without extraction
    (Q127). Raises ``embed.ModelMissing`` up front, like rebuild. -> {"queued": n}."""
    ctx.ensure_connection()
    embed.get_embedder()
    with ctx.lock:
        ws = ctx.workspace_id
        ids = [r[0] for r in ctx.conn.execute(
            "SELECT id FROM library_items WHERE status='indexed' AND lower(ext)='pdf' "
            "AND origin IN ('raw','document') ORDER BY id")]
    if ids:
        _enqueue(ctx, ws, ids, reprocess=True)
    log.info("library reprocess pdfs queued=%s", len(ids))
    return {"queued": len(ids)}


def _worker_alive(ws: str) -> bool:
    with _qlock:
        q = _queues.get(ws)
        return q is not None and q["thread"] is not None and q["thread"].is_alive()


def resume_pending(ctx) -> int:
    """Queues are memory-only: after an app restart or a workspace switch, ``pending``
    rows have no worker. When the current workspace has no live worker, queue them
    (``_enqueue`` skips ids already queued; ``_process`` skips non-pending items).
    Returns how many were queued. Cheap when nothing is pending."""
    ctx.ensure_connection()
    with ctx.lock:
        ws = ctx.workspace_id
        if ctx.conn is None:
            return 0
    if _worker_alive(ws):
        return 0
    with ctx.lock:
        if not _same(ctx, ws):
            return 0
        ids = [r[0] for r in ctx.conn.execute(
            "SELECT id FROM library_items WHERE status='pending' ORDER BY id")]
    if ids:
        _enqueue(ctx, ws, ids)
    return len(ids)


def status(ctx) -> dict:
    resume_pending(ctx)
    with ctx.lock:
        ws = ctx.workspace_id
    with _qlock:
        q = _queues.get(ws)
        if q is None:
            return {"state": "idle", "queue": 0, "current": None, "done": 0, "failed": 0}
        running = q["thread"] is not None and q["thread"].is_alive()
        return {"state": "running" if running else "idle", "queue": len(q["queue"]),
                "current": q["current"], "done": q["done"], "failed": q["failed"]}


def join_all(timeout: float = 10.0) -> int:
    """Test hook: wait until every workspace's worker has finished; returns how many."""
    deadline = time.monotonic() + timeout
    joined: set[int] = set()
    while True:
        with _qlock:
            threads = [q["thread"] for q in _queues.values()
                       if q["thread"] is not None and q["thread"].is_alive()]
        if not threads:
            return len(joined)
        for t in threads:
            left = deadline - time.monotonic()
            if left <= 0:
                return len(joined)
            t.join(left)
            joined.add(id(t))


def _worker(ctx, ws: str) -> None:
    q = None
    try:
        while True:
            with _qlock:
                q = _q(ws)
                if not q["queue"]:
                    q["thread"] = None
                    return
                item_id = q["queue"].popleft()
                q["current"] = item_id
                again = item_id in q["reprocess"]
                q["reprocess"].discard(item_id)
            result = _reprocess(ctx, ws, item_id) if again else _process(ctx, ws, item_id)
            with _qlock:
                q["current"] = None
                if result == "stopped":
                    q["queue"].clear()  # unfinished items stay pending in that workspace
                    q["reprocess"].clear()
                    q["thread"] = None
                    return
                if result == "indexed":
                    q["done"] += 1
                elif result == "failed":
                    q["failed"] += 1
    except BaseException as e:  # noqa: BLE001 - never leave the queue looking busy
        log.warning("library ingest worker stopped: %s", type(e).__name__)
        with _qlock:
            if q is not None and q["thread"] is threading.current_thread():
                q["current"] = None
                q["thread"] = None
        if not isinstance(e, Exception):
            raise


# ---- processing -------------------------------------------------------------------


def _loader(ctx, ws: str, item: dict):
    """Capture the item's source under the lock; return a callable that turns it into
    Blocks outside the lock."""
    origin = item["origin"]
    if origin == "raw":
        path = lib.raw_path(_ws_dir(ctx, ws), item["sha256"], item["ext"] or "bin")
        name = f"file.{item['ext'] or 'bin'}"
        return lambda: _parse_file(name, path.read_bytes())
    if origin == "document":
        doc = docs_repo.get_file(ctx.conn, int(item["origin_ref"]))
        if doc is None:
            def gone():
                raise ParseError("原文件缺失")
            return gone
        path = docs_repo.file_path(_ws_dir(ctx, ws) / "files", doc)
        return lambda: _parse_file(doc["filename"], path.read_bytes())
    if origin == "dataset":
        parts = item["origin_ref"].split(":", 3)
        if len(parts) != 4:
            raise ParseError("来源记录无效")
        kind, code, dataset, digest = parts
        row = ctx.conn.execute(
            "SELECT payload_json FROM datasets WHERE kind=? AND code=? AND dataset=?",
            (kind, code, dataset),
        ).fetchone()
        payload = row[0] if row else "[]"  # decoded outside the lock
        return lambda: _dataset_blocks(payload, digest)
    if origin == "note":
        note = docs_repo.get_note(ctx.conn, int(item["origin_ref"]))
        html = note["html"] if note else ""
        return lambda: parse_mod.html_to_text(_strip_ai_sections(html))[1]

    def unknown():
        raise ParseError("不支持的来源")
    return unknown


def _parse_file(filename: str, data: bytes) -> list:
    return parse_mod.parse(parse_mod.detect_type(filename, data), data)


def _dataset_blocks(payload: str, digest: str) -> list:
    try:
        rows = json.loads(payload)
    except ValueError:
        raise ParseError("缓存数据无法解析") from None
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        title, when = _row_key(row)
        if title and _row_hash(title, when) == digest:
            parts = [title]
            content = str(row.get("content") or "").strip()
            if content:
                parts.append(content)
            return [parse_mod.Block("\n".join(parts), None, None, "text", False)]
    raise ParseError("原始数据已不在缓存中")


def _text_source(chunks: list[dict]) -> str:
    flags = {bool(c["ocr"]) for c in chunks}
    if flags == {True}:
        return "ocr"
    return "mixed" if True in flags else "native"


def _remap_facts(conn, item_id: int, facts: list[dict], ids: list[int],
                 chunks: list[dict]) -> None:
    """Re-insert snapshotted facts, pointing each at a new chunk whose body contains its
    quote: one on the fact's old page if any, else the first match (chunk NULL and old
    page kept when none does)."""
    for f in facts:
        cid, page = None, f["page"]
        hits = [(i, ch.get("page")) for i, ch in zip(ids, chunks)
                if f["quote"] and f["quote"] in ch["body"]]
        if hits:  # prefer a chunk on the fact's old page, else the first match
            cid, page = next((h for h in hits if h[1] == f["page"]), hits[0])
        conn.execute(
            "INSERT INTO library_facts (item_id, chunk_id, metric, value, unit, period, "
            "subject, quote, page, model, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (item_id, cid, f["metric"], f["value"], f["unit"], f["period"], f["subject"],
             f["quote"], page, f["model"], f["created_at"]),
        )


def _reprocess(ctx, ws: str, item_id: int) -> str:
    """Re-chunk + re-embed an indexed item, keeping its facts; no LLM, no attempts.
    A failure leaves the old chunks and status. -> "indexed" | "failed" | "skipped" | "stopped"."""
    try:
        with ctx.lock:
            if not _same(ctx, ws):
                return "stopped"
            item = lib.get_item(ctx.conn, item_id)
            if item is None or item["status"] != "indexed":
                return "skipped"
            load = _loader(ctx, ws, item)
        blocks = load()
        chunks = chunk_mod.chunk(blocks, title=item["title"])
        if not chunks:
            raise ParseError("未提取到文字")
        embedder = embed.get_embedder()
        model = embedder.model_id
        vecs = []
        for i in range(0, len(chunks), EMBED_SLICE):
            with ctx.lock:
                if not _same(ctx, ws):
                    return "stopped"
            part = chunks[i:i + EMBED_SLICE]
            vecs.extend(embedder.embed([c["header"] + "\n" + c["body"] for c in part]))
        with ctx.lock:
            if not _same(ctx, ws):
                log.info("library reprocess write discarded: workspace changed item=%s", item_id)
                return "stopped"
            now = lib.get_item(ctx.conn, item_id)
            if now is None or now["status"] != "indexed":
                return "skipped"  # deleted / requeued while we parsed: leave it alone
            try:  # chunks, vectors and facts are swapped in one transaction
                facts = [dict(r) for r in ctx.conn.execute(
                    "SELECT * FROM library_facts WHERE item_id=? ORDER BY id", (item_id,))]
                extracted = now["extracted_at"]
                ids = lib.replace_chunks(ctx.conn, item_id, chunks, commit=False)
                lib.put_vectors(ctx.conn, model,
                                [(c, embed.to_blob(v)) for c, v in zip(ids, vecs)], commit=False)
                _remap_facts(ctx.conn, item_id, facts, ids, chunks)
                ctx.conn.execute(
                    "UPDATE library_items SET text_source=?, extracted_at=? WHERE id=?",
                    (_text_source(chunks), extracted, item_id),
                )
                ctx.conn.commit()
            except Exception:
                ctx.conn.rollback()
                raise
    except Exception as e:  # noqa: BLE001 - one bad item never stops the queue
        log.info("library reprocess failed item=%s error=%s", item_id, type(e).__name__)
        return "failed"
    log.info("library reprocess done item=%s chunks=%s facts=%s", item_id, len(ids), len(facts))
    return "indexed"


def _process(ctx, ws: str, item_id: int) -> str:
    """-> "indexed" | "failed" | "skipped" | "stopped"."""
    with ctx.lock:
        if not _same(ctx, ws):
            return "stopped"
        item = lib.get_item(ctx.conn, item_id)
        if item is None or item["status"] != "pending":
            return "skipped"
        attempts = ctx.conn.execute(
            "SELECT attempts FROM library_items WHERE id=?", (item_id,)).fetchone()[0]
        if attempts >= MAX_ATTEMPTS:
            log.info("library ingest gave up item=%s attempts=%s", item_id, attempts)
            lib.set_status(ctx.conn, item_id, "failed", "多次处理失败，请重试")
            return "failed"
        # Durable before any parsing: a native crash still leaves the count on disk.
        ctx.conn.execute(
            "UPDATE library_items SET attempts=attempts+1 WHERE id=?", (item_id,))
        ctx.conn.commit()
    try:
        with ctx.lock:
            if not _same(ctx, ws):
                return "stopped"
            load = _loader(ctx, ws, item)
        blocks = load()
        chunks = chunk_mod.chunk(blocks, title=item["title"])
        if not chunks:
            raise ParseError("未提取到文字")
        embedder = embed.get_embedder()
        model = embedder.model_id  # vectors are labelled with the model that produced them
        vecs = []
        for i in range(0, len(chunks), EMBED_SLICE):
            with ctx.lock:
                if not _same(ctx, ws):
                    return "stopped"
            part = chunks[i:i + EMBED_SLICE]
            vecs.extend(embedder.embed([c["header"] + "\n" + c["body"] for c in part]))
        with ctx.lock:
            if not _same(ctx, ws):
                log.info("library ingest write discarded: workspace changed item=%s", item_id)
                return "stopped"
            ids = lib.replace_chunks(ctx.conn, item_id, chunks)
            lib.put_vectors(ctx.conn, model, [(c, embed.to_blob(v)) for c, v in zip(ids, vecs)])
            ctx.conn.execute(
                "UPDATE library_items SET text_source=?, attempts=0 WHERE id=?",
                (_text_source(chunks), item_id)
            )
            lib.set_status(ctx.conn, item_id, "indexed")
    except Exception as e:  # noqa: BLE001 - one bad item never stops the queue
        log.info("library ingest failed item=%s error=%s", item_id, type(e).__name__)
        with ctx.lock:
            if not _same(ctx, ws):
                return "stopped"
            lib.set_status(ctx.conn, item_id, "failed", _reason(e))
        return "failed"
    try:
        _extract(ctx, item_id)
    except Exception as e:  # noqa: BLE001 - extraction never fails an indexed item
        log.info("library extract failed item=%s error=%s", item_id, type(e).__name__)
    return "indexed"
