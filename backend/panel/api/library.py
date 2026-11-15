"""Library endpoints: ingest, items, original file, hybrid search, check / repair / rebuild."""

import mimetypes

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from panel.dd import repo as dd_repo
from panel.docs import repo as docs
from panel.errors import ApiError
from panel.instruments import repo as instruments
from panel.library import check, embed, ingest, search
from panel.library import parse as parse_mod
from panel.library import repo as lib
from panel.workspaces import workspace_dir

router = APIRouter()

_TYPES = {"pdf": "application/pdf", "txt": "text/plain; charset=utf-8",
          "md": "text/plain; charset=utf-8", "csv": "text/plain; charset=utf-8"}


class UrlBody(BaseModel):
    url: str
    instrument_id: int | None = None
    industry: str | None = None
    dd_subject_id: int | None = None
    dd_role: str | None = None


class ResearchBody(BaseModel):
    pdf_url: str
    title: str
    date: str
    instrument_id: int | None = None
    industry: str | None = None


class RebuildBody(BaseModel):
    model: str | None = None


class SyncBody(BaseModel):
    instrument_id: int | None = None


def _ws_dir(ctx):
    return workspace_dir(ctx.data_root, ctx.workspace_id)


def _require_instrument(ctx, iid: int | None) -> None:
    if iid is None:
        return
    ctx.ensure_connection()
    with ctx.lock:
        if instruments.get_instrument(ctx.conn, iid) is None:
            raise ApiError(404, "标的不存在")


def _require_dd(ctx, subject_id: int | None, role: str | None) -> str | None:
    """Validate the due-diligence link; returns the normalised role (empty -> None)."""
    role = (role or "").strip() or None
    if role is not None and role not in ("nav", "custody"):
        raise ApiError(422, "资料用途只能是净值表或托管估值表", field="dd_role")
    if subject_id is None:
        if role is not None:
            raise ApiError(422, "指定资料用途时必须同时指定尽调对象", field="dd_role")
        return None
    ctx.ensure_connection()
    with ctx.lock:
        if dd_repo.get_subject(ctx.conn, subject_id) is None:
            raise ApiError(404, "尽调对象不存在", field="dd_subject_id")
    return role


def _model_missing(e: embed.ModelMissing) -> ApiError:
    return ApiError(503, str(e)[:100] or "向量模型文件缺失，请重新安装")


@router.post("/api/library/files")
def upload(
    request: Request, file: UploadFile = File(...),
    instrument_id: int | None = Form(None), industry: str | None = Form(None),
    dd_subject_id: int | None = Form(None), dd_role: str | None = Form(None),
):
    ctx = request.app.state.ctx
    limit = ingest.MAX_FILE_BYTES
    data = file.file.read(limit + 1)  # the upload is spooled to disk; read at most limit+1
    if len(data) > limit:
        raise ApiError(422, "文件过大（上限 50 MB）", field="file")
    name = file.filename or "file"
    try:
        parse_mod.detect_type(name, data)
    except parse_mod.ParseError as e:
        raise ApiError(422, str(e) or "不支持的文件类型", field="file") from None
    _require_instrument(ctx, instrument_id)
    role = _require_dd(ctx, dd_subject_id, dd_role)
    return ingest.add_file(ctx, name, data, instrument_id=instrument_id,
                           industry=industry or None, dd_subject_id=dd_subject_id,
                           dd_role=role)


@router.post("/api/library/url")
def add_url(body: UrlBody, request: Request):
    ctx = request.app.state.ctx
    _require_instrument(ctx, body.instrument_id)
    role = _require_dd(ctx, body.dd_subject_id, body.dd_role)
    return ingest.add_url(ctx, body.url, instrument_id=body.instrument_id,
                          industry=body.industry or None, dd_subject_id=body.dd_subject_id,
                          dd_role=role)


@router.post("/api/library/research")
def add_research(body: ResearchBody, request: Request):
    ctx = request.app.state.ctx
    _require_instrument(ctx, body.instrument_id)
    return ingest.add_research(
        ctx, pdf_url=body.pdf_url, title=body.title, date=body.date,
        instrument_id=body.instrument_id, industry=body.industry or None)


@router.post("/api/library/sync")
def sync(request: Request, body: SyncBody | None = None):
    ctx = request.app.state.ctx
    iid = body.instrument_id if body else None
    _require_instrument(ctx, iid)
    return {"queued": ingest.sync_existing(ctx, iid)}


@router.get("/api/library/items")
def list_items(
    request: Request, instrument_id: int | None = None, kind: str | None = None,
    date_from: str | None = None, date_to: str | None = None, q: str | None = None,
    dd_subject_id: int | None = None,
):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        items = lib.list_items(
            ctx.conn, instrument_id=instrument_id, kind=kind or None,
            date_from=date_from or None, date_to=date_to or None,
            q_title=(q or "").strip() or None,
            dd_subject_ids=[dd_subject_id] if dd_subject_id is not None else None)
    return {"items": items}


@router.get("/api/library/items/{item_id}")
def get_item(item_id: int, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        item = lib.get_item(ctx.conn, item_id)
        if item is None:
            raise ApiError(404, "条目不存在")
        item["chunk_count"] = ctx.conn.execute(
            "SELECT COUNT(*) FROM library_chunks WHERE item_id=?", (item_id,)).fetchone()[0]
        item["fact_count"] = ctx.conn.execute(
            "SELECT COUNT(*) FROM library_facts WHERE item_id=?", (item_id,)).fetchone()[0]
    # "parsing" is not persisted: the item the worker holds right now is the processing one
    item["processing"] = ingest.status(ctx)["current"] == item_id
    return item


@router.delete("/api/library/items/{item_id}")
def delete_item(item_id: int, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    if ingest.status(ctx)["current"] == item_id:
        raise ApiError(409, "这份资料正在处理，请稍后再删除")
    with ctx.lock:
        if not lib.delete_item(ctx.conn, _ws_dir(ctx), item_id):
            raise ApiError(404, "条目不存在")
    return {"ok": True}


@router.post("/api/library/items/{item_id}/retry")
def retry_item(item_id: int, request: Request):
    return ingest.retry(request.app.state.ctx, item_id)


def _original_path(ctx, item: dict):
    ws_dir = _ws_dir(ctx)
    if item["origin"] == "document":
        with ctx.lock:
            doc = docs.get_file(ctx.conn, int(item["origin_ref"]))
        return docs.file_path(ws_dir / "files", doc) if doc else None
    if item["origin"] == "raw" and item["sha256"]:
        return lib.raw_path(ws_dir, item["sha256"], item["ext"] or "")
    return None


@router.get("/api/library/items/{item_id}/original")
def original(item_id: int, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        item = lib.get_item(ctx.conn, item_id)
    if item is None:
        raise ApiError(404, "条目不存在")
    origin = item["origin"]
    if origin == "note":
        tab = "notes"
    elif origin == "dataset":
        tab = item["origin_ref"].split(":", 3)[2] if item["origin_ref"].count(":") >= 3 else None
    else:
        tab = None
    if tab is not None:
        return {"redirect": {"module": "archive", "instrument_id": item["instrument_id"],
                             "tab": tab}}
    path = _original_path(ctx, item)
    if path is None or not path.is_file():
        raise ApiError(404, "原文件缺失")
    ext = (item["ext"] or path.suffix.lstrip(".")).lower()
    headers = {"X-Content-Type-Options": "nosniff"}
    if ext in ("html", "htm"):
        # stored page of unknown encoding: no charset so the page's own <meta> decides;
        # sandbox (no allow-scripts) keeps scripts from running
        headers["Content-Security-Policy"] = "sandbox"
        return Response(path.read_bytes(), headers={**headers, "Content-Type": "text/html"})
    media = _TYPES.get(ext) or mimetypes.guess_type(f"x.{ext}")[0] or "application/octet-stream"
    return FileResponse(path, media_type=media, headers=headers)


@router.get("/api/library/search")
def search_library(
    request: Request, q: str = "", instrument_id: int | None = None,
    industry: str | None = None, kind: str | None = None,
    date_from: str | None = None, date_to: str | None = None,
    dd_subject_id: int | None = None,
):
    ctx = request.app.state.ctx
    try:
        return search.search_ctx(
            ctx, q, instrument_id=instrument_id, industry=industry or None,
            kinds=[kind] if kind else None, date_from=date_from or None,
            date_to=date_to or None,
            dd_subject_ids=[dd_subject_id] if dd_subject_id is not None else None)
    except embed.ModelMissing as e:
        raise _model_missing(e) from None


@router.get("/api/library/status")
def status(request: Request):
    return ingest.status(request.app.state.ctx)


@router.get("/api/library/check")
def consistency(request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        return check.check(ctx.conn, _ws_dir(ctx), search.index_model(ctx.conn))


@router.post("/api/library/repair")
def repair(request: Request):
    try:
        return check.repair(request.app.state.ctx)
    except embed.ModelMissing as e:
        raise _model_missing(e) from None


@router.post("/api/library/rebuild")
def rebuild(request: Request, body: RebuildBody | None = None):
    model = body.model if body else None
    try:
        return check.rebuild_vectors(request.app.state.ctx, model)
    except embed.ModelMissing as e:
        raise _model_missing(e) from None


@router.post("/api/library/reprocess-pdfs")
def reprocess_pdfs(request: Request):
    try:
        return ingest.reprocess_pdfs(request.app.state.ctx)
    except embed.ModelMissing as e:
        raise _model_missing(e) from None


@router.get("/api/library/rebuild/status")
def rebuild_status(request: Request):
    return check.rebuild_status(request.app.state.ctx)
