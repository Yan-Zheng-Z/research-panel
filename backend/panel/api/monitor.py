"""Monitor API: 组合监控数据，统一用数据块格式返回（只读本地缓存，不联网）。"""

from fastapi import APIRouter, Request
from pydantic import BaseModel

from datetime import datetime, timedelta

from panel.clock import now_cn_aware, to_cn, today_cn
from panel.data import store
from panel.monitor import alerts, exposure, portfolio, repo

router = APIRouter()


def _iso(o):
    if isinstance(o, dict):
        return {k: _iso(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_iso(v) for v in o]
    return o.isoformat() if hasattr(o, "isoformat") else o


# 基金只看净值：盘中估值每几分钟刷新一次，不代表底层数据的更新时间
_PRICE_SETS = {"stock": ("quote", "kline"), "etf": ("quote", "kline"), "fund": ("nav",)}
_STALE_DAYS = 3


def _parse(ts: str):
    """Aware Beijing datetime of a stamp (naive = Beijing); None when unparsable."""
    try:
        return to_cn(datetime.fromisoformat(ts))
    except (TypeError, ValueError):
        return None


def _oldest(conn, cur: list[dict], datasets_for) -> str | None:
    """持仓用到的缓存数据块里最早的 fetched_at；datasets_for(kind) 给出该类标的用到的数据集。
    按时间比较（带时区的写法也行），返回原样的字符串。"""
    times = []
    for c in cur:
        inst = c["instrument"]
        for ds in datasets_for(inst["kind"]):
            blk = store.get_block(conn, inst["kind"], inst["code"], ds)
            when = _parse(blk.fetched_at) if blk and blk.fetched_at else None
            if when is not None:
                times.append((when, blk.fetched_at))
    return min(times)[1] if times else None


def _block(data, fetched_at: str | None, check_stale: bool) -> dict:
    stale = False
    when = _parse(fetched_at) if check_stale and fetched_at else None
    if when is not None:
        stale = now_cn_aware() - when > timedelta(days=_STALE_DAYS)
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
        cur = portfolio.current_values(ctx.conn, today)
        series = portfolio.daily_series(ctx.conn, today, cur, include_live=True)
        data = {
            "summary": portfolio.summary(ctx.conn, today, cur, series),
            "series": series,
            "allocation": portfolio.allocation(ctx.conn, today, cur),
        }
        fetched = _oldest(ctx.conn, cur, lambda k: _PRICE_SETS.get(k, ()))
    return _block(data, fetched, True)


@router.get("/api/monitor/exposure")
def get_exposure(request: Request):
    ctx = request.app.state.ctx
    today = today_cn()
    with ctx.lock:
        cur = portfolio.current_values(ctx.conn, today)
        data = exposure.industry_exposure(ctx.conn, today, cur)
        fetched = _oldest(ctx.conn, cur, lambda k: ("profile",) if k == "stock" else ("industry",))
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
