"""Archive API: cached dataset blocks plus derived blocks computed from them."""

import json
import logging
from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, Request

from panel.archive import datasets, metrics, service, snapshots
from panel.archive.datasets import Instrument, market_instrument
from panel.errors import ApiError
from panel.instruments import repo
from panel.instruments.settle import settle_for

log = logging.getLogger("panel.archive")

router = APIRouter()

Period = Literal["day", "week", "month", "60m", "30m", "15m", "5m"]

_MINUTE_DATASETS = {
    "60m": "kline_60m",
    "30m": "kline_30m",
    "15m": "kline_15m",
    "5m": "kline_5m",
}

_INDEX = ("market", "index_kline")
_MANAGERS = ("market", "managers")


def _metrics(inst: Instrument, blocks: list[dict]) -> dict:
    rows = blocks[0]["data"] or []
    if inst["kind"] == "stock":
        field, based_on = "close", "kline.close"
    else:
        field, based_on = "acc", "nav.acc"
    rows = sorted((r for r in rows if r.get(field) is not None), key=lambda r: r["date"])
    values = [r[field] for r in rows]
    return {
        "returns": metrics.returns(
            [{"date": r["date"], "value": r[field]} for r in rows], datasets.today()
        ),
        "max_drawdown": metrics.max_drawdown(values),
        "volatility": metrics.annual_volatility(values),
        "sharpe": metrics.sharpe(values),
        "based_on": based_on,
    }


def _premium(inst: Instrument, blocks: list[dict]) -> dict | None:
    return metrics.etf_premium(blocks[0]["data"] or [], blocks[1]["data"] or [])


def _fin_summary(inst: Instrument, blocks: list[dict]) -> dict:
    return metrics.financial_summary(blocks[0]["data"] or [])


def _managers(inst: Instrument, blocks: list[dict]) -> list[dict]:
    """Managers currently running this fund, each with all funds they run now."""
    rows = blocks[0]["data"] or []
    funds: dict[tuple, list[dict]] = {}
    for r in rows:
        funds.setdefault((r.get("name"), r.get("company")), []).append(
            {"fund_code": r.get("fund_code"), "fund_name": r.get("fund_name")}
        )
    out, seen = [], set()
    for r in rows:
        who = (r.get("name"), r.get("company"))
        if r.get("fund_code") != inst["code"] or who in seen:
            continue
        seen.add(who)
        out.append(
            {
                "name": r.get("name"),
                "company": r.get("company"),
                "tenure": r.get("tenure"),
                "aum": r.get("aum"),
                "best_return": r.get("best_return"),
                "funds": funds[who],
            }
        )
    return out


def _identity(inst: Instrument, blocks: list[dict]) -> Any:
    return blocks[0]["data"]


# name -> (dependencies, transform); a dependency is a dataset of the instrument itself
# ("self", name) or a market-level dataset ("market", name).
Derived = tuple[tuple[tuple[str, str], ...], Callable[[Instrument, list[dict]], Any]]
DERIVED: dict[str, dict[str, Derived]] = {
    "stock": {
        "metrics": ((("self", "kline"),), _metrics),
        "fin_summary": ((("self", "financials"),), _fin_summary),
        "index": ((_INDEX,), _identity),
    },
    "etf": {
        "metrics": ((("self", "nav"),), _metrics),
        "premium": ((("self", "kline"), ("self", "nav")), _premium),
        "managers": ((_MANAGERS,), _managers),
        "index": ((_INDEX,), _identity),
    },
    "fund": {
        "metrics": ((("self", "nav"),), _metrics),
        "managers": ((_MANAGERS,), _managers),
        "index": ((_INDEX,), _identity),
    },
}


def _dep_instrument(inst: Instrument, scope: str, name: str) -> Instrument:
    if scope == "self":
        return inst
    return market_instrument(datasets.MARKET_CODES[name])


def _combine(blocks: list[dict]) -> dict:
    """Status of a derived block from its inputs: ok only when all inputs are."""
    if all(b["status"] == "ok" for b in blocks):
        status = "ok"
    elif any(b["status"] == "loading" for b in blocks):
        status = "loading"
    else:
        status = "error"
    fetched = [b["fetched_at"] for b in blocks if b["fetched_at"]]
    successes = [b["last_success_at"] for b in blocks if b["last_success_at"]]
    sources = list(dict.fromkeys(b["source"] for b in blocks if b["source"]))
    return {
        "status": status,
        "data": None,
        "fetched_at": min(fetched) if status == "ok" and fetched else None,
        "source": ",".join(sources) if status == "ok" and sources else None,
        "error": next((b["error"] for b in blocks if b["error"]), None),
        "last_success_at": min(successes) if len(successes) == len(blocks) else None,
        "stale": status == "ok" and any(b["stale"] for b in blocks),
    }


def _instrument(ctx, instrument_id: int) -> Instrument:
    with ctx.lock:
        row = repo.get_instrument(ctx.conn, instrument_id)
    if row is None:
        raise ApiError(404, "标的不存在")
    return dict(row)


def _check_name(inst: Instrument, name: str) -> None:
    if datasets.spec_for(inst["kind"], name) is None and name not in DERIVED.get(inst["kind"], {}):
        raise ApiError(404, "该标的没有此数据")


def _transformed(result: dict, name: str, fn: Callable[[], Any]) -> dict:
    """Apply a transform; a failure fails only this block (spec 7.1), never a 500."""
    try:
        result["data"] = fn()
    except Exception as e:  # noqa: BLE001
        log.exception("archive transform %s failed", name)
        result.update(status="error", data=None, stale=False, error=f"数据处理失败：{e!r}")
    return result


def _block(ctx, inst: Instrument, name: str, period: str, refresh: bool) -> dict:
    get = service.refresh_block if refresh else service.read_block
    minute_name = _MINUTE_DATASETS.get(period) if name == "kline" else None
    if minute_name is not None:
        result = get(ctx, inst, minute_name)
        if result["data"] is not None:
            data = result["data"]
            return _transformed(result, minute_name, lambda: metrics.macd(data))
        return result
    if datasets.spec_for(inst["kind"], name) is not None:
        result = get(ctx, inst, name)
        if name == "kline" and result["data"] is not None:
            data = result["data"]
            return _transformed(
                result, name, lambda: metrics.macd(metrics.resample(data, period))
            )
        return result
    deps, transform = DERIVED[inst["kind"]][name]
    blocks = [get(ctx, _dep_instrument(inst, scope, n), n) for scope, n in deps]
    result = _combine(blocks)
    if result["status"] == "ok":
        return _transformed(result, name, lambda: transform(inst, blocks))
    return result


@router.get("/api/archive/{instrument_id}")
def archive(instrument_id: int, request: Request):
    ctx = request.app.state.ctx
    inst = _instrument(ctx, instrument_id)
    blocks = {}
    for spec in datasets.SPECS[inst["kind"]]:
        b = service.read_block(ctx, inst, spec.name)
        blocks[spec.name] = {k: b[k] for k in ("status", "fetched_at", "stale", "error")}
    with ctx.lock:
        settle = settle_for(ctx.conn, inst)
    return {"instrument": inst, "blocks": blocks, "settle": settle}


@router.get("/api/archive/{instrument_id}/blocks/{name}")
def block(instrument_id: int, name: str, request: Request, period: Period = "day"):
    ctx = request.app.state.ctx
    inst = _instrument(ctx, instrument_id)
    _check_name(inst, name)
    return _block(ctx, inst, name, period, refresh=False)


@router.post("/api/archive/{instrument_id}/blocks/{name}/refresh")
def refresh_one(instrument_id: int, name: str, request: Request, period: Period = "day"):
    ctx = request.app.state.ctx
    inst = _instrument(ctx, instrument_id)
    _check_name(inst, name)
    return _block(ctx, inst, name, period, refresh=True)


@router.get("/api/archive/{instrument_id}/snapshots/{dataset}")
def snapshots_for(
    instrument_id: int, dataset: str, request: Request, limit: int = 250
):
    """Append-only daily snapshots of a current-value dataset, newest day first."""
    ctx = request.app.state.ctx
    inst = _instrument(ctx, instrument_id)
    if dataset not in snapshots.SNAPSHOT_DATASETS.get(inst["kind"], ()):
        raise ApiError(404, "该标的没有此数据")
    n = max(1, min(250, limit))
    with ctx.lock:
        rows = ctx.conn.execute(
            "SELECT day, payload_json, source FROM snapshots"
            " WHERE kind=? AND code=? AND dataset=? ORDER BY day DESC LIMIT ?",
            (inst["kind"], inst["code"], dataset, n),
        ).fetchall()
    return [
        {"day": r["day"], "data": json.loads(r["payload_json"]), "source": r["source"]}
        for r in rows
    ]


@router.post("/api/archive/{instrument_id}/refresh")
def refresh_all(instrument_id: int, request: Request):
    ctx = request.app.state.ctx
    inst = _instrument(ctx, instrument_id)
    for spec in datasets.SPECS[inst["kind"]]:
        service.refresh_in_background(ctx, inst, spec.name)
    market = {
        n for deps, _ in DERIVED[inst["kind"]].values() for scope, n in deps if scope == "market"
    }
    for n in sorted(market):
        service.refresh_in_background(ctx, _dep_instrument(inst, "market", n), n)
    return {"ok": True}

