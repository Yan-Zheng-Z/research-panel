"""Industry research endpoints: detail, generation, report, export, industry mapping."""

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from panel import clock
from panel.data.source import DataUnavailable
from panel.errors import ApiError
from panel.industry import service as industry_service
from panel.industry_research import render, repo, resolve, service
from panel.instruments import repo as instruments
from panel.library import export

log = logging.getLogger("panel.industry_research")
router = APIRouter()

NO_REPORT = "行业研究报告不存在"
NO_TARGET = "标的不存在"
BAD_KIND = "对象类型无效"
PREFIX = "/api/industry-research"


class GenerateBody(BaseModel):
    kind: str
    target: str
    confirmed: bool = False


class ExportBody(BaseModel):
    format: str
    dest: str
    overwrite: bool = False


class StockIndustryBody(BaseModel):
    instrument_id: int
    industry: str


def _check_target(ctx, kind: str, target: str) -> str:
    """Validate kind / target; returns the normalised target text."""
    if kind not in ("industry", "stock", "fund"):
        raise ApiError(422, BAD_KIND, field="kind")
    target = str(target)
    if kind == "industry":
        if not target.strip():
            raise ApiError(422, "请选择行业", field="target")
        return target
    ctx.ensure_connection()
    inst = None
    if target.isdigit():
        with ctx.lock:
            inst = instruments.get_instrument(ctx.conn, int(target))
    if inst is None or inst["kind"] != kind:
        raise ApiError(422, NO_TARGET, field="target")
    return target


def _instrument(ctx, instrument_id: int, kind: str) -> dict:
    ctx.ensure_connection()
    with ctx.lock:
        inst = instruments.get_instrument(ctx.conn, instrument_id)
    if inst is None or inst["kind"] != kind:
        raise ApiError(422, NO_TARGET, field="instrument_id")
    return inst


def _error_block(source: str, reason: str, last_success_at=None) -> dict:
    return {"status": "error", "data": None, "fetched_at": None, "source": source,
            "error": reason, "last_success_at": last_success_at, "stale": False}


def _library_counts(conn, industry: str) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) AS items, COALESCE(SUM(status='indexed'), 0) AS ready"
        " FROM library_items WHERE industry=? AND dd_role IS NULL", (industry,)).fetchone()
    return {"items": int(row["items"]), "ready": int(row["ready"])}


def _code(conn, target: str) -> str:
    return instruments.get_instrument(conn, int(target))["code"]


@router.get(PREFIX + "/detail")
def detail(kind: str, target: str, request: Request):
    ctx = request.app.state.ctx
    target = _check_target(ctx, kind, target)
    status = service.status(ctx, kind, target)
    with ctx.lock:
        subject = service.subject_of(ctx.conn, kind, target)
        reports = repo.list_reports(ctx.conn, kind, target)
        industry = target if kind == "industry" else None
        if kind == "stock":
            remembered = repo.get_stock_industry(ctx.conn, _code(ctx.conn, target))
            industry = remembered["industry"] if remembered else None
        library = _library_counts(ctx.conn, industry) if industry else None
    return {"subject": subject, "reports": reports, "status": status, "library": library}


@router.get(PREFIX + "/estimate")
def get_estimate(kind: str, target: str, request: Request):
    ctx = request.app.state.ctx
    target = _check_target(ctx, kind, target)
    return service.estimate(ctx, kind, target)


@router.post(PREFIX + "/generate")
def generate(body: GenerateBody, request: Request):
    ctx = request.app.state.ctx
    target = _check_target(ctx, body.kind, body.target)
    if body.kind == "stock":
        with ctx.lock:
            remembered = repo.get_stock_industry(ctx.conn, _code(ctx.conn, target))
        if remembered is None:
            raise ApiError(409, service.NO_INDUSTRY)
    try:
        rid = service.generate_in_background(ctx, body.kind, target, confirmed=body.confirmed)
    except service.Unavailable as e:
        raise ApiError(409, str(e)) from None
    except service.NeedsConfirm:
        est = service.estimate(ctx, body.kind, target)
        return JSONResponse(status_code=409, content={
            "message": "本次预计用量超过每日上限的一半，请确认",
            "field": "confirmed", "estimate": est})
    if rid is None:
        raise ApiError(409, "正在生成中")
    log.info("industry generation started kind=%s rid=%s", body.kind, rid)
    return {"report_id": rid}


@router.get(PREFIX + "/status")
def get_status(kind: str, target: str, request: Request):
    ctx = request.app.state.ctx
    target = _check_target(ctx, kind, target)
    return service.status(ctx, kind, target)


@router.get(PREFIX + "/reports/{rid}")
def get_report(rid: int, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        record = repo.get_report(ctx.conn, rid)
    if record is None:
        raise ApiError(404, NO_REPORT)
    return record


@router.post(PREFIX + "/reports/{rid}/export")
def export_report(rid: int, body: ExportBody, request: Request):
    ctx = request.app.state.ctx
    fmt, dest = export.check_dest(body.format, body.dest, body.overwrite)
    ctx.ensure_connection()
    with ctx.lock:
        record = repo.get_report(ctx.conn, rid)
        subject = (service.subject_of(ctx.conn, record["target_kind"], record["target"])
                   if record else None)
    if record is None or subject is None:
        raise ApiError(404, NO_REPORT)
    if record["status"] != "done":
        raise ApiError(409, "报告尚未生成完成，不能导出")
    text, citations = render.report_text(subject, record)
    data = export.render(fmt, f"{subject['name']} 行业研究", text, citations)
    export.write_file(dest, data)
    log.info("industry report exported rid=%s format=%s", rid, fmt)
    return {"path": str(dest)}


@router.get(PREFIX + "/stock-industry")
def get_stock_industry(instrument_id: int, request: Request):
    ctx = request.app.state.ctx
    inst = _instrument(ctx, instrument_id, "stock")
    ctx.ensure_connection()
    with ctx.lock:
        remembered = repo.get_stock_industry(ctx.conn, inst["code"])
    try:
        names = industry_service.industry_names(ctx)
    except DataUnavailable as e:
        if remembered is None:
            return _error_block(e.source, e.reason, e.last_success_at)
        return {"industry": remembered["industry"], "origin": remembered["origin"],
                "source_name": remembered["source_name"], "candidates": [],
                "names": [], "names_error": e.reason}
    return {**resolve.stock_industry(ctx, inst["code"], names=names), "names": names}


@router.put(PREFIX + "/stock-industry")
def put_stock_industry(body: StockIndustryBody, request: Request):
    ctx = request.app.state.ctx
    inst = _instrument(ctx, body.instrument_id, "stock")
    try:
        names = industry_service.industry_names(ctx)
    except DataUnavailable as e:
        raise ApiError(409, e.reason) from None
    try:
        return resolve.choose(ctx, inst["code"], body.industry, names=names)
    except ValueError as e:
        raise ApiError(422, str(e), field="industry") from None


@router.get(PREFIX + "/fund-industries")
def get_fund_industries(instrument_id: int, request: Request):
    ctx = request.app.state.ctx
    inst = _instrument(ctx, instrument_id, "fund")
    try:
        names = industry_service.industry_names(ctx)
        data = resolve.fund_industries(ctx, inst["code"], names=names, today=clock.today_cn())
    except DataUnavailable as e:
        return _error_block(e.source, e.reason, e.last_success_at)
    stamp = clock.stamp()
    return {"status": "ok", "data": data, "fetched_at": stamp, "source": "基金持仓",
            "error": None, "last_success_at": stamp, "stale": False}


@router.get(PREFIX + "/industry-stocks")
def industry_stocks(industry: str, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        return repo.stocks_for_industry(ctx.conn, industry)
