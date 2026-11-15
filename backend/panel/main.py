import logging
import secrets
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from panel import logsafe, net, settings_store, workspaces
from panel.api import archive as archive_api
from panel.api import briefing as briefing_api
from panel.api import chat as chat_api
from panel.api import dd as dd_api
from panel.api import industry_research as industry_research_api
from panel.api import docs as docs_api
from panel.api import funds as funds_api
from panel.api import instruments as instruments_api
from panel.api import ledger as ledger_api
from panel.api import library as library_api
from panel.api import llm as llm_api
from panel.api import market as market_api
from panel.api import industry as industry_api
from panel.api import monitor as monitor_api
from panel.api import quotes as quotes_api
from panel.api import reports as reports_api
from panel.api import settings as settings_api
from panel.api import system as system_api
from panel.api import templates as templates_api
from panel.api import workspaces as workspaces_api
from panel.context import AppContext
from panel.errors import ApiError
from panel.library import ingest


def create_app(ctx: AppContext, static_dir: Path | None = None) -> FastAPI:
    app = FastAPI()
    app.state.ctx = ctx
    workspaces.list_workspaces(ctx.data_root)  # lazily initialise the root
    ctx.ensure_connection()
    logsafe.install(logging.getLogger("panel"))
    with ctx.lock:
        net.apply(settings_store.get_all(ctx.conn))
    ingest.resume_pending(ctx)  # pending items left by the last run (queues are memory-only)
    app.include_router(workspaces_api.router)
    app.include_router(settings_api.router)
    app.include_router(instruments_api.router)
    app.include_router(ledger_api.router)
    app.include_router(market_api.router)
    app.include_router(monitor_api.router)
    app.include_router(industry_api.router)
    app.include_router(funds_api.router)
    app.include_router(archive_api.router)
    app.include_router(briefing_api.router)
    app.include_router(templates_api.router)
    app.include_router(reports_api.router)
    app.include_router(docs_api.router)
    app.include_router(library_api.router)
    app.include_router(chat_api.router)
    app.include_router(dd_api.router)
    app.include_router(industry_research_api.router)
    app.include_router(quotes_api.router)
    app.include_router(llm_api.router)
    app.include_router(system_api.router)

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        return JSONResponse(exc.body(), status_code=exc.status)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        logging.getLogger("panel").error(
            "unhandled error on %s", request.url.path, exc_info=exc
        )
        return JSONResponse({"message": "内部错误"}, status_code=500)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        return JSONResponse(
            {"message": str(exc.detail)},
            status_code=exc.status_code,
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        loc = ".".join(str(p) for p in exc.errors()[0]["loc"])
        return JSONResponse(
            {"message": f"参数不合法：{loc}", "field": loc}, status_code=422
        )

    @app.middleware("http")
    async def _token_guard(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            given = request.headers.get("X-Panel-Token", "")
            if not secrets.compare_digest(
                given.encode("utf-8"), ctx.token.encode("utf-8")
            ):
                return JSONResponse({"message": "未授权"}, status_code=401)
        return await call_next(request)

    @app.get("/api/health")
    def health():
        return {"ok": True, "workspace": ctx.workspace_id}

    if static_dir is not None:
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

    return app
