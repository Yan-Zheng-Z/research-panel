"""Monitor API: 组合监控数据，统一用数据块格式返回（只读本地缓存，不联网）。"""

from fastapi import APIRouter, Request

from panel.clock import stamp, today_cn
from panel.monitor import exposure, portfolio

router = APIRouter()


def _iso(o):
    if isinstance(o, dict):
        return {k: _iso(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_iso(v) for v in o]
    return o.isoformat() if hasattr(o, "isoformat") else o


def _block(data) -> dict:
    now = stamp()
    return {
        "status": "ok",
        "data": _iso(data),
        "fetched_at": now,
        "source": "本地缓存",
        "error": None,
        "last_success_at": now,
        "stale": False,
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
    return _block(data)


@router.get("/api/monitor/exposure")
def get_exposure(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        data = exposure.industry_exposure(ctx.conn, today_cn())
    return _block(data)
