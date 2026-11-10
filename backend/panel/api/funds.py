"""Fund screening / schemes / comparison API."""

from fastapi import APIRouter, Request
from pydantic import BaseModel

from panel.errors import ApiError
from panel.funds import screen, universe
from panel.monitor import repo

router = APIRouter()


class Criteria(BaseModel):
    types: list[str] | None = None
    scale_min: float | None = None
    scale_max: float | None = None
    inception_years_min: float | None = None
    ret_1y_min: float | None = None
    ann_ret_3y_min: float | None = None
    max_dd_max: float | None = None
    sharpe_min: float | None = None
    tenure_years_min: float | None = None

    def clean(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if v not in (None, [])}


class SchemeBody(BaseModel):
    name: str
    criteria: Criteria


class CompareBody(BaseModel):
    codes: list[str]


@router.post("/api/funds/screen")
def post_screen(body: Criteria, request: Request):
    res = screen.screen(request.app.state.ctx, body.clean())
    res.pop("empty", None)
    return res


@router.get("/api/funds/refresh/status")
def get_status(request: Request):
    ctx = request.app.state.ctx
    return {**universe.refresh_status(ctx), **screen.market_status(ctx)}


@router.post("/api/funds/refresh")
def post_refresh(request: Request):
    ctx = request.app.state.ctx
    started = screen.start_market_refresh(ctx)
    return {"started": started, **screen.market_status(ctx)}


@router.get("/api/funds/schemes")
def get_schemes(request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        return repo.list_schemes(ctx.conn)


@router.post("/api/funds/schemes")
def post_scheme(body: SchemeBody, request: Request):
    name = body.name.strip()
    if not name:
        raise ApiError(422, "方案名称不能为空", "name")
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        sid = repo.save_scheme(ctx.conn, name, body.criteria.clean())
        return repo.get_scheme(ctx.conn, sid)


@router.delete("/api/funds/schemes/{scheme_id}")
def delete_scheme(scheme_id: int, request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        if repo.get_scheme(ctx.conn, scheme_id) is None:
            raise ApiError(404, "方案不存在")
        repo.delete_scheme(ctx.conn, scheme_id)
    return {"ok": True}


@router.post("/api/funds/schemes/{scheme_id}/run")
def run_scheme(scheme_id: int, request: Request):
    return screen.run_scheme(request.app.state.ctx, scheme_id)


@router.post("/api/funds/compare")
def post_compare(body: CompareBody, request: Request):
    return screen.compare(request.app.state.ctx, body.codes)
