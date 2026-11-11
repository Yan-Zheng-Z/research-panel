"""Notes, attachments and research-report PDF download."""

from urllib.parse import quote, urlsplit

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from panel import net, settings_store
from panel.docs import repo as docs
from panel.errors import ApiError
from panel.instruments import repo as instruments
from panel.workspaces import workspace_dir

router = APIRouter()


class NoteBody(BaseModel):
    html: str


class ResearchBody(BaseModel):
    url: str
    title: str
    date: str


def _files_dir(ctx):
    return workspace_dir(ctx.data_root, ctx.workspace_id) / "files"


def _require_instrument(conn, iid: int) -> None:
    if instruments.get_instrument(conn, iid) is None:
        raise ApiError(404, "标的不存在")


@router.get("/api/instruments/{iid}/note")
def get_note(iid: int, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        _require_instrument(ctx.conn, iid)
        return docs.get_note(ctx.conn, iid) or {"html": "", "updated_at": None}


@router.put("/api/instruments/{iid}/note")
def put_note(iid: int, body: NoteBody, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        _require_instrument(ctx.conn, iid)
        return docs.save_note(ctx.conn, iid, body.html)


@router.get("/api/instruments/{iid}/files")
def list_files(iid: int, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        _require_instrument(ctx.conn, iid)
        return {"items": docs.list_files(ctx.conn, iid)}


@router.post("/api/instruments/{iid}/files")
def upload(iid: int, request: Request, file: UploadFile = File(...)):
    ctx = request.app.state.ctx
    data = file.file.read(docs.MAX_FILE_BYTES + 1)
    if len(data) > docs.MAX_FILE_BYTES:
        raise ApiError(422, "文件过大（上限 200 MB）", field="file")
    with ctx.lock:
        _require_instrument(ctx.conn, iid)
        return docs.save_file(
            ctx.conn, _files_dir(ctx), iid, "attachment", "",
            file.filename or "file", data,
        )


@router.get("/api/files/{doc_id}")
def download(doc_id: int, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        doc = docs.get_file(ctx.conn, doc_id)
        path = docs.file_path(_files_dir(ctx), doc) if doc else None
    if doc is None:
        raise ApiError(404, "文件不存在")
    if not path.is_file():
        raise ApiError(404, "文件已丢失")
    name = doc["filename"]
    ascii_name = "".join(
        c if c.isascii() and c.isprintable() and c != '"' else "_" for c in name
    )
    disp = (
        f'attachment; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(name, safe='')}"
    )
    return FileResponse(path, headers={"Content-Disposition": disp})


@router.delete("/api/files/{doc_id}")
def delete(doc_id: int, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        if not docs.delete_file(ctx.conn, _files_dir(ctx), doc_id):
            raise ApiError(404, "文件不存在")
    return {"ok": True}


_ALLOWED_SUFFIXES = (".eastmoney.com", ".dfcfw.com")


def _check_url(url: str) -> None:
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        raise ApiError(422, "研报链接不合法", field="url")
    if parts.scheme != "https" or not host.endswith(_ALLOWED_SUFFIXES):
        raise ApiError(
            422, "仅支持 eastmoney.com / dfcfw.com 的 https 研报链接", field="url"
        )


def _download(settings: dict, url: str) -> bytes:
    import httpx

    buf = bytearray()
    try:
        with net.httpx_client(settings) as client:
            with client.stream("GET", url, follow_redirects=False) as resp:
                if resp.status_code != 200:
                    raise ApiError(422, f"研报下载失败（HTTP {resp.status_code}）")
                for chunk in resp.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > docs.MAX_FILE_BYTES:
                        raise ApiError(422, "文件过大（上限 200 MB）")
    except httpx.HTTPError:
        raise ApiError(502, "研报下载失败，请检查网络")
    return bytes(buf)


def download_report(settings: dict, url: str) -> bytes:
    """Whitelist check + download of a research-report URL (same rules as the endpoint)."""
    _check_url(url)
    return _download(settings, url)


@router.post("/api/archive/{iid}/research/download")
def research_download(iid: int, body: ResearchBody, request: Request):
    ctx = request.app.state.ctx
    _check_url(body.url)
    with ctx.lock:
        _require_instrument(ctx.conn, iid)
        settings = settings_store.get_all(ctx.conn)
        ws = ctx.workspace_id
        files_dir = _files_dir(ctx)
    if not net.akshare_allowed(settings):
        raise ApiError(422, "联网取数已关闭，无法下载研报")
    data = _download(settings, body.url)
    if not data.startswith(b"%PDF"):
        raise ApiError(422, "下载内容不是 PDF 文件")
    title = f"{body.date} {body.title}".strip()
    with ctx.lock:
        # the download ran outside the lock: if the user switched workspace meanwhile,
        # `iid` and files_dir belong to the old one -- write nothing (save_file writes
        # file and row together and removes the file if the row fails)
        if ctx.workspace_id != ws:
            raise ApiError(409, "工作空间已切换，研报未保存")
        _require_instrument(ctx.conn, iid)
        return docs.save_file(
            ctx.conn, files_dir, iid, "research", title,
            f"{title}.pdf", data, source_url=body.url,
        )
