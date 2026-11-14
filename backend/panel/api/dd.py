"""Due-diligence endpoints: subjects, materials, generation, NAV table columns, export."""

import logging
import os
from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel

from panel.dd import nav_table, render, repo, service
from panel.dd.public import BENCHMARKS
from panel.dd.sources import latest_item
from panel.errors import ApiError
from panel.instruments import repo as instruments
from panel.library import export
from panel.library import repo as lib
from panel.workspaces import workspace_dir

log = logging.getLogger("panel.dd")
router = APIRouter()

NO_SUBJECT = "尽调对象不存在"
NO_REPORT = "尽调报告不存在"
PREVIEW_ROWS = 15


class CreateBody(BaseModel):
    kind: str
    name: str | None = None
    instrument_id: int | None = None
    parent_id: int | None = None
    benchmark: str | None = None
    note: str | None = None


class PatchBody(BaseModel):
    name: str | None = None
    note: str | None = None
    benchmark: str | None = None


class GenerateBody(BaseModel):
    confirmed: bool = False


class NavColumnsBody(BaseModel):
    item_id: int
    header_row: int
    date: int
    value: int


class ExportBody(BaseModel):
    format: str
    dest: str
    overwrite: bool = False


def _check_benchmark(value) -> None:
    if value is not None and value not in BENCHMARKS:
        raise ApiError(422, "基准只能是：" + "、".join(BENCHMARKS), field="benchmark")


def _subject(ctx, sid: int) -> dict:
    ctx.ensure_connection()
    with ctx.lock:
        subject = repo.get_subject(ctx.conn, sid)
    if subject is None:
        raise ApiError(404, NO_SUBJECT)
    return subject


# ------------------------------------------------------------------ subjects

@router.get("/api/dd/subjects")
def list_subjects(request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        return repo.list_subjects(ctx.conn)


@router.post("/api/dd/subjects")
def create_subject(body: CreateBody, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    _check_benchmark(body.benchmark)
    name = (body.name or "").strip()
    with ctx.lock:
        if body.kind == "public":
            inst = (instruments.get_instrument(ctx.conn, body.instrument_id)
                    if body.instrument_id is not None else None)
            if body.instrument_id is not None and inst is None:
                raise ApiError(404, "标的不存在", field="instrument_id")
            if inst is not None and inst["kind"] != "fund":
                raise ApiError(422, "只有基金可以做公募尽调", field="instrument_id")
            name = inst["name"] if inst is not None else name
        elif body.kind in ("manager", "product") and not name:
            raise ApiError(422, "请填写名称", field="name")
        try:
            subject = repo.create_subject(
                ctx.conn, kind=body.kind, name=name, instrument_id=body.instrument_id,
                parent_id=body.parent_id, benchmark=body.benchmark, note=body.note)
        except ValueError as e:
            raise ApiError(422, str(e)) from None
    log.info("dd subject created id=%s kind=%s", subject["id"], subject["kind"])
    return subject


@router.patch("/api/dd/subjects/{sid}")
def patch_subject(sid: int, body: PatchBody, request: Request):
    ctx = request.app.state.ctx
    fields = body.model_dump(exclude_unset=True)
    if "name" in fields:
        fields["name"] = (fields["name"] or "").strip()
        if not fields["name"]:
            raise ApiError(422, "名称不能为空", field="name")
    if "benchmark" in fields:
        _check_benchmark(fields["benchmark"])
    ctx.ensure_connection()
    with ctx.lock:
        if repo.get_subject(ctx.conn, sid) is None:
            raise ApiError(404, NO_SUBJECT)
        return repo.update_subject(ctx.conn, sid, **fields)


@router.delete("/api/dd/subjects/{sid}")
def delete_subject(sid: int, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        if repo.get_subject(ctx.conn, sid) is None:
            raise ApiError(404, NO_SUBJECT)
        try:
            repo.delete_subject(ctx.conn, sid)
        except repo.SubjectInUse:
            raise ApiError(409, "请先删除或移走名下的产品") from None
    log.info("dd subject deleted id=%s", sid)
    return {"ok": True}


@router.get("/api/dd/subjects/{sid}")
def subject_detail(sid: int, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        subject = repo.get_subject(ctx.conn, sid)
        if subject is None:
            raise ApiError(404, NO_SUBJECT)
        items = lib.list_items(ctx.conn, dd_subject_ids=[sid], limit=1000)
        if subject["kind"] == "public" and subject["instrument_id"] is not None:
            items += lib.list_items(ctx.conn, instrument_id=subject["instrument_id"], limit=1000)
        children = repo.children(ctx.conn, sid)
        reports = repo.list_reports(ctx.conn, sid)
    seen: dict[int, dict] = {}
    for item in items:
        seen.setdefault(item["id"], item)
    materials = sorted(
        seen.values(),
        key=lambda i: (i.get("doc_date") or i.get("added_at") or "", i["id"]),
        reverse=True,
    )
    return {"subject": subject, "children": children, "materials": materials,
            "reports": reports, "status": service.status(ctx, sid)}


# ------------------------------------------------------------------ generation

@router.get("/api/dd/subjects/{sid}/estimate")
def get_estimate(sid: int, request: Request):
    ctx = request.app.state.ctx
    _subject(ctx, sid)
    return service.estimate(ctx, sid)


@router.post("/api/dd/subjects/{sid}/generate")
def generate(sid: int, body: GenerateBody, request: Request):
    ctx = request.app.state.ctx
    _subject(ctx, sid)
    try:
        rid = service.generate_in_background(ctx, sid, confirmed=body.confirmed)
    except service.Unavailable as e:
        raise ApiError(409, str(e)) from None
    except service.NeedsConfirm:
        raise ApiError(409, "本次预计用量超过每日上限的一半，请确认", field="confirmed") from None
    except KeyError:
        raise ApiError(404, NO_SUBJECT) from None
    if rid is None:
        raise ApiError(409, "正在生成")
    log.info("dd generation started sid=%s rid=%s", sid, rid)
    return {"report_id": rid}


@router.get("/api/dd/subjects/{sid}/status")
def get_status(sid: int, request: Request):
    ctx = request.app.state.ctx
    _subject(ctx, sid)
    return service.status(ctx, sid)


@router.get("/api/dd/reports/{rid}")
def get_report(rid: int, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        record = repo.get_report(ctx.conn, rid)
    if record is None:
        raise ApiError(404, NO_REPORT)
    return record


# ------------------------------------------------------------------ NAV table

def _read_nav(ctx, item: dict, ws: str) -> list[list[str]]:
    """Rows of the NAV file; ``ws`` is the workspace read under the lock with ``item``."""
    ws_dir = workspace_dir(ctx.data_root, ws)
    try:
        path = lib.raw_path(ws_dir, item["sha256"], item["ext"] or "bin")
        return nav_table.read_rows(path.read_bytes(), item["ext"] or "")
    except (nav_table.TableError, OSError) as e:
        log.info("nav table unreadable: %s", type(e).__name__)
        raise ApiError(422, "净值表未能识别") from None


@router.get("/api/dd/subjects/{sid}/nav-preview")
def nav_preview(sid: int, request: Request):
    ctx = request.app.state.ctx
    subject = _subject(ctx, sid)
    with ctx.lock:
        ws = ctx.workspace_id
        item = latest_item(lib.list_items(ctx.conn, dd_subject_ids=[sid], dd_role="nav", limit=1000))
    if item is None:
        raise ApiError(404, "尚未上传净值表")
    rows = _read_nav(ctx, item, ws)
    saved = subject.get("nav_columns")
    detected = nav_table.detect_columns(rows)
    if detected is not None and len(nav_table.series(rows, detected)) < 2:
        detected = None  # a detection that yields no usable series must let the user pick
    return {"item_id": item["id"], "rows": rows[:PREVIEW_ROWS],
            "detected": detected,
            "saved": saved if saved and saved.get("item_id") == item["id"] else None}


@router.put("/api/dd/subjects/{sid}/nav-columns")
def put_nav_columns(sid: int, body: NavColumnsBody, request: Request):
    ctx = request.app.state.ctx
    _subject(ctx, sid)
    with ctx.lock:
        ws = ctx.workspace_id
        item = lib.get_item(ctx.conn, body.item_id)
    if item is None or item.get("dd_subject_id") != sid or item.get("dd_role") != "nav":
        raise ApiError(404, "净值表不存在")
    rows = _read_nav(ctx, item, ws)
    if not 0 <= body.header_row < len(rows):
        raise ApiError(422, "表头行超出范围", field="header_row")
    width = len(rows[body.header_row])
    if not 0 <= body.date < width:
        raise ApiError(422, "日期列超出范围", field="date")
    if not 0 <= body.value < width:
        raise ApiError(422, "净值列超出范围", field="value")
    cols = {"item_id": body.item_id, "header_row": body.header_row,
            "date": body.date, "value": body.value}
    with ctx.lock:
        if ctx.workspace_id != ws or ctx.conn is None:
            raise ApiError(409, "工作空间已切换，请重试")
        if repo.get_subject(ctx.conn, sid) is None:
            raise ApiError(404, NO_SUBJECT)
        repo.update_subject(ctx.conn, sid, nav_columns=cols)
    return cols


# ------------------------------------------------------------------ export

@router.post("/api/dd/reports/{rid}/export")
def export_report(rid: int, body: ExportBody, request: Request):
    ctx = request.app.state.ctx
    fmt = body.format.strip().lower()
    if fmt not in ("docx", "pdf"):
        raise ApiError(422, "导出格式只能是 docx 或 pdf", field="format")
    dest = Path(body.dest.strip()) if body.dest.strip() else None
    if dest is not None and (str(dest).startswith(("\\\\", "//")) or dest.drive.startswith(("\\\\", "//"))):
        raise ApiError(422, "不能保存到网络路径，请选择本机文件夹", field="dest")
    if dest is None or not dest.is_absolute():
        raise ApiError(422, "请选择导出文件的保存位置", field="dest")
    if dest.suffix.lower() != f".{fmt}":
        raise ApiError(422, f"文件扩展名应为 .{fmt}", field="dest")
    if not dest.parent.is_dir():
        raise ApiError(422, "保存位置不存在", field="dest")
    if dest.exists() and not body.overwrite:
        raise ApiError(409, "文件已存在，确认后覆盖", field="dest")
    ctx.ensure_connection()
    with ctx.lock:
        record = repo.get_report(ctx.conn, rid)
        subject = repo.get_subject(ctx.conn, record["subject_id"]) if record else None
    if record is None or subject is None:
        raise ApiError(404, NO_REPORT)
    if record["status"] != "done":
        raise ApiError(409, "报告尚未生成完成，不能导出")
    text, citations = render.report_text(subject, record)
    renderer = export.to_docx if fmt == "docx" else export.to_pdf
    data = renderer(f"{subject['name']} 尽调报告", text, citations)  # raises 422 without a CJK font
    part = dest.with_name(f"{dest.name}.{os.getpid()}.part")
    try:
        part.write_bytes(data)
        os.replace(part, dest)
    except OSError as e:
        part.unlink(missing_ok=True)
        raise ApiError(422, f"无法写入文件：{e.strerror or e}", field="dest") from None
    log.info("dd report exported rid=%s format=%s", rid, fmt)
    return {"path": str(dest)}
