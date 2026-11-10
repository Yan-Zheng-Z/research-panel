"""Monitor API: 组合监控数据，统一用数据块格式返回（只读本地缓存，不联网）。"""

from fastapi import APIRouter, Request
from pydantic import BaseModel

from datetime import datetime, timedelta

from panel.clock import now_cn, today_cn
from panel.data import store
from panel.monitor import alerts, exposure, portfolio, repo

router = APIRouter()


def _iso(o):
    if isinstance(o, dict):
        return {k: _iso(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_iso(v) for v in o]
    return o.isoformat() if hasattr(o, "isoformat") else o


_PRICE_SETS = {"stock": ("quote", "kline"), "etf": ("quote", "kline"), "fund": ("nav", "estimate")}
_STALE_DAYS = 3


def _oldest(conn, datasets_for) -> str | None:
    """持仓用到的缓存数据块里最早的 fetched_at；datasets_for(kind) 给出该类标的用到的数据集。"""
    times = []
    for c in portfolio.current_values(conn, today_cn()):
        inst = c["instrument"]
        for ds in datasets_for(inst["kind"]):
            blk = store.get_block(conn, inst["kind"], inst["code"], ds)
            if blk and blk.fetched_at:
                times.append(blk.fetched_at)
    return min(times) if times else None


def _block(data, fetched_at: str | None, check_stale: bool) -> dict:
    stale = False
    if check_stale and fetched_at:
        try:
            stale = now_cn() - datetime.fromisoformat(fetched_at) > timedelta(days=_STALE_DAYS)
        except ValueError:
            pass
    return {
        "status": "ok",
        "data": _iso(data),
        "fetched_at": fetched_at,
        "source": "本地缓存",
        "error": None,
        "last_success_at": fetched_at,
        "stale": stale,
    }


@router.get("/api/monitor/portfolio")
def get_portfolio(request: Request):
    ctx = request.app.state.ctx
    today = today_cn()
    with ctx.lock:
        data = {
            "summary": portfolio.summary(ctx.conn, today),
            "series": portfolio.daily_series(ctx.conn, today),
            "allocation": portfolio.allocation(ctx.conn, today),
        }
        fetched = _oldest(ctx.conn, lambda k: _PRICE_SETS.get(k, ()))
    return _block(data, fetched, True)


@router.get("/api/monitor/exposure")
def get_exposure(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        data = exposure.industry_exposure(ctx.conn, today_cn())
        fetched = _oldest(ctx.conn, lambda k: ("profile",) if k == "stock" else ("industry",))
    return _block(data, fetched, False)


class ReadBody(BaseModel):
    ids: list[int] | None = None  # 省略 = 全部未读


@router.get("/api/monitor/alerts")
def get_alerts(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        rows = repo.list_alerts(ctx.conn)
    for r in rows:
        if r["instrument_id"] == alerts.NO_INSTRUMENT:
            r["instrument_id"] = None
    return _block({"items": rows, "unread": sum(1 for r in rows if r["read_at"] is None)}, None, False)


@router.post("/api/monitor/alerts/read")
def post_alerts_read(body: ReadBody, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        ids = body.ids
        if ids is None:
            ids = [r["id"] for r in repo.list_alerts(ctx.conn, 1000) if r["read_at"] is None]
        repo.mark_read(ctx.conn, ids)
    return {"ok": True, "count": len(ids)}
