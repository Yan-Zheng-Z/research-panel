from fastapi import APIRouter, Request

from panel.clock import now_cn_aware
from panel.market.calendar import load_calendar

router = APIRouter()


@router.get("/api/market/status")
def market_status(request: Request):
    ctx = request.app.state.ctx
    cal = load_calendar(ctx.conn, ctx.lock)
    now = now_cn_aware()
    return {
        "trading_day": cal.is_trading_day(now.date()),
        "session": cal.session(now),
        "now": now.isoformat(timespec="seconds"),
        "next_open": cal.next_open(now).isoformat(timespec="seconds"),
        "calendar": "fallback" if cal.days is None else "ok",
    }
