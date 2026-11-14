"""Hybrid library search: vector dot product + FTS5 trigram / LIKE, merged with RRF.

Only searchable items are ever read: ``repo.searchable_clause()`` (not AI-generated) and
``status='indexed'`` (a failed item may still hold old chunks). ``library_archive`` is a
separate table and never involved.

Locking: ``search`` runs on a connection the caller already holds the lock for, so the
query vector must be computed before taking it. Task 9 / Task 10 should call
``search_ctx(ctx, query, **filters)``, which reads the index model under the lock, embeds
the query outside it, then searches under the lock. ``search(..., query_vec=...)`` is the
lower-level form for callers that already have the vector.
"""

import re

import numpy as np

from panel import settings_store
from panel.library import embed
from panel.library import repo as lib

RRF_K = 60
PATH_TOP = 30
MAX_FACTS = 20


def index_model(conn) -> str:
    """Which model's vectors search reads (setting ``library.index_model``; empty = built-in)."""
    return settings_store.get_all(conn)["library.index_model"] or embed.MODEL_ID


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _fts_phrase(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def _filters(instrument_id, industry, kinds, date_from, date_to,
             dd_subject_ids=None, exclude_dd_roles=None) -> tuple[str, list]:
    where = [f"i.{lib.searchable_clause()}", "i.status='indexed'"]
    args: list = []
    if instrument_id is not None:
        where.append("i.instrument_id=?")
        args.append(instrument_id)
    if industry:
        where.append("i.industry=?")
        args.append(industry)
    if kinds:
        where.append(f"i.kind IN ({','.join('?' * len(kinds))})")
        args += list(kinds)
    if date_from:
        where.append("i.doc_date>=?")
        args.append(date_from)
    if date_to:
        where.append("i.doc_date<=?")
        args.append(date_to)
    if dd_subject_ids:
        where.append(f"i.dd_subject_id IN ({','.join('?' * len(dd_subject_ids))})")
        args += [int(x) for x in dd_subject_ids]
    if exclude_dd_roles:
        where.append(f"(i.dd_role IS NULL OR i.dd_role NOT IN ({','.join('?' * len(exclude_dd_roles))}))")
        args += list(exclude_dd_roles)
    return " AND ".join(where), args


def _vector_path(conn, model, query_vec, where, args) -> list[int]:
    rows = conn.execute(
        "SELECT v.chunk_id, v.vec FROM library_vectors v "
        "JOIN library_chunks c ON c.id=v.chunk_id JOIN library_items i ON i.id=c.item_id "
        f"WHERE v.model=? AND {where} ORDER BY v.chunk_id",
        [model, *args],
    ).fetchall()
    if not rows or query_vec is None:
        return []
    q = np.asarray(query_vec, dtype=np.float32)
    ids, vecs = [], []
    for r in rows:
        v = np.frombuffer(r[1], dtype=np.float32)
        if v.shape == q.shape:  # a vector of another dimension is from another model
            ids.append(r[0])
            vecs.append(v)
    if not ids:
        return []
    scores = np.vstack(vecs) @ q
    order = np.argsort(-scores, kind="stable")[:PATH_TOP]
    return [ids[i] for i in order]


# Split on whitespace / punctuation (\W covers Chinese punctuation too) and on common
# question words, so a chat question becomes searchable terms.
_SPLIT = re.compile(
    r"[\W_]+|请问|是多少|多少|是什么|什么|怎么样|怎么|如何|哪些|为什么|的|是|吗|呢|吧|了")
MAX_TERMS = 12


def _terms(query: str) -> list[str]:
    """Search terms of at least 2 characters, in order, without duplicates."""
    out: list[str] = []
    for t in _SPLIT.split(query or ""):
        if len(t) >= 2 and t not in out:
            out.append(t)
    return out[:MAX_TERMS]


def _keyword_path(conn, query, where, args) -> list[int]:
    """Terms of >= 3 chars OR-ed as FTS5 trigram phrases (ranked by bm25), 2-char terms
    OR-ed via LIKE (ranked by how many match). With no usable term the whole query is
    searched as before."""
    join = "JOIN library_chunks c ON c.id={rid} JOIN library_items i ON i.id=c.item_id"
    terms = _terms(query)
    if not terms:
        terms = [query]
    long_terms = [t for t in terms if len(t) >= 3]
    short_terms = [t for t in terms if len(t) < 3]
    ids: list[int] = []
    if long_terms:
        rows = conn.execute(
            "SELECT c.id FROM library_fts " + join.format(rid="library_fts.rowid")
            + f" WHERE library_fts MATCH ? AND {where} ORDER BY library_fts.rank LIMIT ?",
            [" OR ".join(_fts_phrase(t) for t in long_terms), *args, PATH_TOP],
        ).fetchall()
        ids += [r[0] for r in rows]
    if short_terms and len(ids) < PATH_TOP:
        like = "c.body LIKE ? ESCAPE '\\'"
        pats = [f"%{_escape_like(t)}%" for t in short_terms]
        rows = conn.execute(
            "SELECT c.id FROM library_chunks c JOIN library_items i ON i.id=c.item_id "
            f"WHERE ({' OR '.join([like] * len(pats))}) AND {where} "
            f"ORDER BY ({' + '.join([like] * len(pats))}) DESC, c.id LIMIT ?",
            [*pats, *args, *pats, PATH_TOP],
        ).fetchall()
        ids += [r[0] for r in rows if r[0] not in ids]
    return ids[:PATH_TOP]


def search(
    conn, query: str, *, instrument_id=None, industry=None, kinds=None, date_from=None,
    date_to=None, dd_subject_ids=None, exclude_dd_roles=None, model: str, limit=12, query_vec=None,
) -> dict:
    """-> {"facts": [...], "chunks": [...]}. ``query_vec`` must be computed outside the lock;
    if omitted it is embedded here (only do that when no lock is held)."""
    query = (query or "").strip()
    if not query:
        return {"facts": [], "chunks": []}
    where, args = _filters(instrument_id, industry, kinds, date_from, date_to, dd_subject_ids,
                          exclude_dd_roles)
    if query_vec is None:
        query_vec = embed.embed_query(query)
    paths = (_vector_path(conn, model, query_vec, where, args),
             _keyword_path(conn, query, where, args))
    score: dict[int, float] = {}
    for ranked in paths:
        for rank, cid in enumerate(ranked, start=1):
            score[cid] = score.get(cid, 0.0) + 1.0 / (RRF_K + rank)
    top = sorted(score, key=lambda c: (-score[c], c))[: int(limit)]
    if not top:
        return {"facts": [], "chunks": []}
    marks = ",".join("?" * len(top))
    rows = {
        r["chunk_id"]: dict(r) for r in conn.execute(
            "SELECT c.id AS chunk_id, c.item_id, i.title, c.header, c.body, c.page, i.kind, "
            f"i.doc_date, c.ocr FROM library_chunks c JOIN library_items i ON i.id=c.item_id "
            f"WHERE c.id IN ({marks})", top).fetchall()
    }
    chunks = []
    for cid in top:
        if cid in rows:
            row = rows[cid]
            row["ocr"] = bool(row["ocr"])
            row["score"] = score[cid]
            chunks.append(row)
    item_ids = list(dict.fromkeys(c["item_id"] for c in chunks))
    by_item: dict[int, list[dict]] = {}
    for f in lib.facts_for(conn, item_ids):
        by_item.setdefault(f["item_id"], []).append(f)
    facts = [f for iid in item_ids for f in by_item.get(iid, [])][:MAX_FACTS]
    return {"facts": facts, "chunks": chunks}


def search_ctx(ctx, query: str, **filters) -> dict:
    """Embed the query outside the lock, then search under it. The entry point for the API
    and for chat context building. ``filters``: instrument_id, industry, kinds, date_from,
    date_to, dd_subject_ids, exclude_dd_roles, limit."""
    ctx.ensure_connection()
    with ctx.lock:
        model = index_model(ctx.conn)
    qv = embed.embed_query(query.strip()) if query and query.strip() else None
    with ctx.lock:
        return search(ctx.conn, query, model=model, query_vec=qv, **filters)
