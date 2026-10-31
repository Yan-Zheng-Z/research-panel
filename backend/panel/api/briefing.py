"""Briefing API: history, manual trigger/status, strip/restore and the template."""

import logging
from datetime import date

from fastapi import APIRouter, Request

from panel import clock
from panel.ai import guard
from panel.briefing import repo, service
from panel.errors import ApiError
from panel.market.calendar import load_calendar

log = logging.getLogger("panel.briefing")

router = APIRouter()


def _record(ctx, day: str) -> dict:
    with ctx.lock:
        record = repo.get(ctx.conn, day)
    if record is None:
        raise ApiError(404, "当天没有晨报")
    return record


def _save(ctx, day: str, record: dict) -> dict:
    with ctx.lock:
        if ctx.conn is None:
            raise ApiError(404, "当天没有晨报")
        repo.save(ctx.conn, day, record, archive=False)
    return record


def _checks(raw) -> list[guard.NumberCheck]:
    """Rebuild the stored check dicts as the dataclasses :func:`strip_unverified` reads."""
    out = []
    for check in raw or []:
        if isinstance(check, guard.NumberCheck):
            out.append(check)
        elif isinstance(check, dict):
            out.append(
                guard.NumberCheck(
                    start=check["start"],
                    end=check["end"],
                    raw=check["raw"],
                    value=check["value"],
                    unit=check["unit"],
                    cited=list(check.get("cited") or []),
                    status=check["status"],
                    reason=check.get("reason"),
                )
            )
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
    content["stripped"] = True


def _apply_restore(content: dict) -> None:
    highlights = content.get("highlights") or {}
    for item in highlights.get("items") or []:
        item.pop("stripped_text", None)
    for holding in content.get("holdings") or []:
        for news in holding.get("news") or []:
            news.pop("stripped_text", None)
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
    with ctx.lock:
        calendar = load_calendar(ctx.conn)
    if not calendar.is_trading_day(date.fromisoformat(day)):
        raise ApiError(422, "今天不是交易日")
    return {"started": service.generate_in_background(ctx, day, "manual")}


@router.get("/api/briefings/{day}/status")
def generate_status(day: str, request: Request):
    return service.status(request.app.state.ctx, day)


@router.post("/api/briefings/{day}/strip-unverified")
def strip_unverified(day: str, request: Request):
    ctx = request.app.state.ctx
    record = _record(ctx, day)
    _apply_strip(record["content"])
    return _save(ctx, day, record)


@router.post("/api/briefings/{day}/restore")
def restore(day: str, request: Request):
    ctx = request.app.state.ctx
    record = _record(ctx, day)
    _apply_restore(record["content"])
    return _save(ctx, day, record)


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
