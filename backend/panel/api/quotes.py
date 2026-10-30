"""Quotes API: cached realtime quote / intraday / estimate blocks and holding metrics."""

from fastapi import APIRouter, Request

from panel.archive import holding
from panel.data import store
from panel.errors import ApiError
from panel.instruments import repo
from panel.quotes import service

router = APIRouter()


def _inst(conn, instrument_id: int) -> dict:
    row = repo.get_instrument(conn, instrument_id)
    if row is None:
        raise ApiError(404, "标的不存在")
    return dict(row)


@router.get("/api/quotes")
def list_quotes(request: Request):
    ctx = request.app.state.ctx
    out = []
    with ctx.lock:
        for inst in service.tracked(ctx.conn, ("stock", "etf", "fund")):
            kind, code = inst["kind"], inst["code"]
            if kind == "fund":
                b = store.get_block(ctx.conn, kind, code, "estimate")
                if b is None:
                    continue
                d = b.data
                price, pct, change, t, pk = (
                    d.get("estimate"), d.get("estimate_pct"), None, d.get("as_of"), "estimate",
                )
            else:
                b = store.get_block(ctx.conn, kind, code, "quote")
                if b is None:
                    continue
                d = b.data
                price, pct, change, t, pk = (
                    d.get("price"), d.get("pct"), d.get("change"), d.get("time"), "realtime",
                )
            out.append(
                {
                    "instrument_id": inst["id"], "kind": kind, "code": code,
                    "price": price, "pct": pct, "change": change, "time": t,
                    "fetched_at": b.fetched_at, "price_kind": pk,
                }
            )
    return out


@router.post("/api/quotes/refresh")
def refresh(request: Request):
    ctx = request.app.state.ctx
    return {"quotes": service.refresh_quotes(ctx), "estimates": service.refresh_estimates(ctx)}


def _block(request: Request, instrument_id: int, name: str):
    ctx = request.app.state.ctx
    with ctx.lock:
        inst = _inst(ctx.conn, instrument_id)
        b = store.get_block(ctx.conn, inst["kind"], inst["code"], name)
    if b is None:
        raise ApiError(404, "暂无行情数据")
    return b.data


@router.get("/api/quotes/{instrument_id}")
def get_quote(instrument_id: int, request: Request):
    return _block(request, instrument_id, "quote")


@router.get("/api/quotes/{instrument_id}/intraday")
def get_intraday(instrument_id: int, request: Request):
    return _block(request, instrument_id, "intraday")


@router.get("/api/archive/{instrument_id}/holding")
def get_holding(instrument_id: int, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        _inst(ctx.conn, instrument_id)
        return holding.compute(ctx.conn, instrument_id, service.beijing_today())
