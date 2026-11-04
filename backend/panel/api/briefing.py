"""Briefing API: history, manual trigger/status, strip/restore and the template."""

from fastapi import APIRouter, Request

from panel import clock, net, settings_store
from panel.ai import guard
from panel.briefing import archive as briefing_archive
from panel.briefing import repo, service
from panel.errors import ApiError

router = APIRouter()


def _record(ctx, day: str) -> dict:
    with ctx.lock:
        record = repo.get(ctx.conn, day)
    if record is None:
        raise ApiError(404, "当天没有晨报")
    return record


def _mutate(ctx, day: str, change) -> dict:
    """Load, edit and save one record under a single lock with a workspace guard."""
    ctx.ensure_connection()
    with ctx.lock:
        workspace_id = ctx.workspace_id
        record = repo.get(ctx.conn, day)
        if record is None:
            raise ApiError(404, "当天没有晨报")
        change(record["content"])
        if ctx.workspace_id != workspace_id or ctx.conn is None:
            # The workspace switched while we were editing: never write ws-A data
            # into ws-B.
            raise ApiError(409, "工作空间已切换，晨报未保存")
        repo.save(ctx.conn, day, record, archive=False)
        return record


def _checks(raw) -> list[guard.NumberCheck]:
    """Rebuild the stored check dicts as the dataclasses :func:`strip_unverified` reads."""
    out = []
    for check in raw or []:
        if isinstance(check, guard.NumberCheck):
            out.append(check)
            continue
        if not isinstance(check, dict):
            continue
        try:
            out.append(
                guard.NumberCheck(
                    start=int(check["start"]),
                    end=int(check["end"]),
                    raw=str(check["raw"]),
                    value=float(check["value"]),
                    unit=str(check["unit"]),
                    cited=list(check.get("cited") or []),
                    status=check["status"],
                    reason=check.get("reason"),
                )
            )
        except (KeyError, TypeError, ValueError):
            # A malformed stored check should simply not be stripped, not fail the API.
            continue
    return out


def _strip_item(item: dict, key: str) -> None:
    value = item.get(key)
    if isinstance(value, str):
        item["stripped_text"] = guard.strip_unverified(value, _checks(item.get("checks")))


def _apply_strip(content: dict) -> None:
    highlights = content.get("highlights") or {}
    for item in highlights.get("items") or []:
        _strip_item(item, "text")
    for holding in content.get("holdings") or []:
        for news in holding.get("news") or []:
            _strip_item(news, "impact")
        if isinstance(holding.get("summary"), dict):
            _strip_item(holding["summary"], "text")
    content["stripped"] = True


def _apply_restore(content: dict) -> None:
    highlights = content.get("highlights") or {}
    for item in highlights.get("items") or []:
        item.pop("stripped_text", None)
    for holding in content.get("holdings") or []:
        for news in holding.get("news") or []:
            news.pop("stripped_text", None)
        if isinstance(holding.get("summary"), dict):
            holding["summary"].pop("stripped_text", None)
    content.pop("stripped", None)


@router.get("/api/briefings")
def list_briefings(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        days = []
        for row in repo.list_days(ctx.conn):
            record = repo.get(ctx.conn, row["day"])
            content = (record or {}).get("content") or {}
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


@router.get("/api/briefings/{day}")
def get_briefing(day: str, request: Request):
    return _record(request.app.state.ctx, day)


@router.post("/api/briefings/{day}/generate", status_code=202)
def generate(day: str, request: Request):
    ctx = request.app.state.ctx
    if day != clock.today_cn().isoformat():
        raise ApiError(422, "只能生成今天的晨报")
    # 非交易日也允许生成（用户决定 2026-11-01）；新闻窗口仍从上一交易日 15:00 起。
    with ctx.lock:
        settings = settings_store.get_all(ctx.conn)
    if not net.akshare_allowed(settings):
        raise ApiError(422, "联网取数已在设置中关闭")
    return {"started": service.generate_in_background(ctx, day, "manual")}


@router.get("/api/briefings/{day}/status")
def generate_status(day: str, request: Request):
    return service.status(request.app.state.ctx, day)


@router.post("/api/briefings/{day}/strip-unverified")
def strip_unverified(day: str, request: Request):
    return _mutate(request.app.state.ctx, day, _apply_strip)


@router.post("/api/briefings/{day}/restore")
def restore(day: str, request: Request):
    return _mutate(request.app.state.ctx, day, _apply_restore)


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


@router.delete("/api/briefings/{day}")
def delete_briefing(day: str, request: Request):
    """彻底删除某天的晨报（连同历史版本），不可恢复。"""
    ctx = request.app.state.ctx
    with ctx.lock:
        workspace_id = ctx.workspace_id
    if service.is_running(workspace_id, day):
        raise ApiError(409, "晨报正在生成，请稍后再删除")

    def run(conn):
        if not repo.delete(conn, day):
            raise ApiError(404, "当天没有晨报")
        service.mark_deleted(workspace_id, day)
        return {"ok": True}

    return _guarded(ctx, run)


@router.post("/api/briefings/{day}/archive")
def archive_briefing(day: str, request: Request):
    """移入资料库归档区；归档前去掉所有未核实数字（硬性要求）。"""
    ctx = request.app.state.ctx
    with ctx.lock:
        workspace_id = ctx.workspace_id
    if service.is_running(workspace_id, day):
        raise ApiError(409, "晨报正在生成，请稍后再归档")
    return _guarded(ctx, lambda conn: briefing_archive.archive(conn, day))


@router.get("/api/library/archive")
def list_archive(request: Request, kind: str | None = None):
    return _guarded(request.app.state.ctx, lambda conn: briefing_archive.list_items(conn, kind))


@router.get("/api/library/archive/{item_id}")
def get_archive_item(item_id: int, request: Request):
    return _guarded(request.app.state.ctx, lambda conn: briefing_archive.get_item(conn, item_id))


@router.post("/api/library/archive/{item_id}/restore")
def restore_archive_item(item_id: int, request: Request):
    return _guarded(request.app.state.ctx, lambda conn: briefing_archive.restore(conn, item_id))


@router.delete("/api/library/archive/{item_id}")
def delete_archive_item(item_id: int, request: Request):
    def run(conn):
        briefing_archive.remove(conn, item_id)
        return {"ok": True}

    return _guarded(request.app.state.ctx, run)


@router.get("/api/templates/briefing")
def get_template(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        return repo.get_template(ctx.conn)


@router.put("/api/templates/briefing")
def put_template(body: dict, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        try:
            return repo.save_template(ctx.conn, body)
        except repo.TemplateError as e:
            raise ApiError(422, str(e), field=e.field)


@router.post("/api/templates/briefing/reset")
def reset_template(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        return repo.reset_template(ctx.conn)
