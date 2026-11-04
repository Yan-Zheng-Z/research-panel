"""Midday report (午报) and close review (复盘) API: history, manual trigger/status, delete, archive."""

from fastapi import APIRouter, Request

from panel import clock, net, settings_store
from panel.briefing import archive as briefing_archive
from panel.briefing import clean, report_service, reports_repo
from panel.errors import ApiError
from panel.market.calendar import load_calendar

router = APIRouter()


def _check_kind(kind: str) -> str:
    if kind not in reports_repo.KINDS:
        raise ApiError(404, "没有这类报告")
    return kind


def _guarded(ctx, fn):
    """Run ``fn(conn)`` under the lock unless the workspace switched meanwhile."""
    ctx.ensure_connection()
    with ctx.lock:
        if ctx.conn is None:
            raise ApiError(409, "工作空间已切换")
        try:
            return fn(ctx.conn)
        except briefing_archive.ArchiveError as e:
            raise ApiError(e.status, e.message) from None


@router.get("/api/reports")
def list_reports(request: Request, kind: str):
    _check_kind(kind)
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        days = []
        for row in reports_repo.list_days(ctx.conn, kind):
            record = reports_repo.get(ctx.conn, row["day"], kind)
            content = clean.clean_record(record)["content"] if record else {}
            verification = content.get("verification") if isinstance(content, dict) else None
            days.append(
                {
                    "day": row["day"],
                    "status": row["status"],
                    "created_at": row["created_at"],
                    "verification": verification,
                }
            )
    return {"days": days}


@router.get("/api/reports/{kind}/{day}")
def get_report(kind: str, day: str, request: Request):
    _check_kind(kind)
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        record = reports_repo.get(ctx.conn, day, kind)
    if record is None:
        raise ApiError(404, f"当天没有{reports_repo.NAMES[kind]}")
    return clean.clean_record(record)


@router.post("/api/reports/{kind}/{day}/generate", status_code=202)
def generate(kind: str, day: str, request: Request):
    _check_kind(kind)
    ctx = request.app.state.ctx
    today = clock.today_cn()
    if day != today.isoformat():
        raise ApiError(422, "只能生成今天的报告")
    ctx.ensure_connection()
    with ctx.lock:
        settings = settings_store.get_all(ctx.conn)
        calendar = load_calendar(ctx.conn)
    if not calendar.is_trading_day(today):
        raise ApiError(422, "今天休市")
    if not net.akshare_allowed(settings):
        raise ApiError(422, "联网取数已在设置中关闭")
    return {"started": report_service.generate_in_background(ctx, day, kind, "manual")}


@router.get("/api/reports/{kind}/{day}/status")
def generate_status(kind: str, day: str, request: Request):
    _check_kind(kind)
    return report_service.status(request.app.state.ctx, day, kind)


@router.delete("/api/reports/{kind}/{day}")
def delete_report(kind: str, day: str, request: Request):
    """彻底删除某天的午报/复盘（连同历史版本），不可恢复。"""
    _check_kind(kind)
    ctx = request.app.state.ctx
    name = reports_repo.NAMES[kind]
    ctx.ensure_connection()
    with ctx.lock:
        workspace_id = ctx.workspace_id
    if report_service.is_running(workspace_id, day, kind):
        raise ApiError(409, f"{name}正在生成，请稍后再删除")

    def run(conn):
        if not reports_repo.delete(conn, day, kind):
            raise ApiError(404, f"当天没有{name}")
        report_service.mark_deleted(workspace_id, day, kind)
        return {"ok": True}

    return _guarded(ctx, run)


@router.post("/api/reports/{kind}/{day}/archive")
def archive_report(kind: str, day: str, request: Request):
    """移入资料库归档区；归档前去掉所有未核实数字。"""
    _check_kind(kind)
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        workspace_id = ctx.workspace_id
    if report_service.is_running(workspace_id, day, kind):
        raise ApiError(409, f"{reports_repo.NAMES[kind]}正在生成，请稍后再归档")
    return _guarded(ctx, lambda conn: briefing_archive.archive_report(conn, day, kind))
