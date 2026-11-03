import re
from dataclasses import asdict

from fastapi import APIRouter, Request
from pydantic import BaseModel

from panel import settings_store
from panel.data import selfcheck
from panel.errors import ApiError
from panel.instruments import classify, repo
from panel.instruments.settle import settle_for

router = APIRouter()


class InstrumentBody(BaseModel):
    kind: classify.Kind
    code: str
    name: str


class WatchBody(BaseModel):
    instrument_id: int | None = None
    kind: classify.Kind | None = None
    code: str | None = None
    name: str | None = None
    note: str = ""


def _validated(kind: str, code: str, name: str) -> tuple[str, str, str | None]:
    code, name = code.strip(), name.strip()
    if not re.fullmatch(r"\d{6}", code):
        raise ApiError(422, "代码必须是 6 位数字", field="code")
    if not name:
        raise ApiError(422, "名称不能为空", field="name")
    if kind == "stock":
        exchange = classify.stock_exchange(code)
        if exchange is None:
            raise ApiError(422, "仅支持沪深 A 股", field="code")
    elif kind == "etf":
        exchange = classify.fund_exchange(code)
    else:
        exchange = None
    return code, name, exchange


@router.get("/api/instruments/search")
def search(q: str, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        conn = ctx.conn
        settings = settings_store.get_all(conn)
    r = repo.search(conn, settings, q, lock=ctx.lock)  # network outside the lock
    return {
        "items": [asdict(h) for h in r.items],
        "source_status": r.source_status,
        "message": r.message,
    }


@router.post("/api/instruments")
def add(body: InstrumentBody, request: Request):
    ctx = request.app.state.ctx
    code, name, exchange = _validated(body.kind, body.code, body.name)
    with ctx.lock:
        iid = repo.add_instrument(ctx.conn, body.kind, code, name, exchange)
        return dict(repo.get_instrument(ctx.conn, iid))


@router.get("/api/watchlist")
def watch_list(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        return [
            {**w, "settle": settle_for(ctx.conn, w)} for w in repo.list_watch(ctx.conn)
        ]


@router.post("/api/watchlist")
def watch_add(body: WatchBody, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        if body.instrument_id is not None:
            if repo.get_instrument(ctx.conn, body.instrument_id) is None:
                raise ApiError(404, "标的不存在", field="instrument_id")
            iid = body.instrument_id
        else:
            if body.kind is None or body.code is None or body.name is None:
                raise ApiError(
                    422, "需要 instrument_id，或 kind、code、name", field="instrument_id"
                )
            code, name, exchange = _validated(body.kind, body.code, body.name)
            iid = repo.add_instrument(ctx.conn, body.kind, code, name, exchange)
        repo.add_watch(ctx.conn, iid, body.note)
        w = next(w for w in repo.list_watch(ctx.conn) if w["id"] == iid)
        return {**w, "settle": settle_for(ctx.conn, w)}


@router.delete("/api/watchlist/{instrument_id}")
def watch_remove(instrument_id: int, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        if not repo.remove_watch(ctx.conn, instrument_id):
            raise ApiError(404, "不在关注列表中")
        return {"ok": True}


@router.post("/api/system/selfcheck")
def run_selfcheck(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        conn = ctx.conn
        settings = settings_store.get_all(conn)
    return [asdict(r) for r in selfcheck.run(conn, settings, lock=ctx.lock)]
