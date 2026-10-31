from fastapi import APIRouter, Request

from panel import clock, settings_store
from panel.llm import service

router = APIRouter()


@router.get("/api/llm/usage")
def llm_usage(request: Request):
    """Token usage for the current Beijing-time day and month."""
    ctx = request.app.state.ctx
    with ctx.lock:
        ctx.ensure_connection()
        settings = settings_store.get_all(ctx.conn)
        today = clock.today_cn()
        return {
            "today": service.usage_totals(ctx.conn, today.isoformat()),
            "month": service.usage_totals(ctx.conn, today.strftime("%Y-%m")),
            "cap": int(settings.get("llm.daily_token_cap", 0)),
        }
