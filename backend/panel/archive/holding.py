"""Holding metrics per account: market value, floating P&L, holding days."""

from datetime import date
from decimal import Decimal

from panel.data import store
from panel.ledger import repo as ledger_repo

_CENT = Decimal("0.01")


def _last(rows: list[dict], date_key: str, value_key: str) -> tuple[Decimal, str] | None:
    best = None
    for r in rows or []:
        if r.get(value_key) is None or not r.get(date_key):
            continue
        if best is None or r[date_key] > best[date_key]:
            best = r
    return None if best is None else (Decimal(str(best[value_key])), str(best[date_key]))


def _price(conn, inst: dict, today: date) -> tuple[Decimal | None, str | None, str | None]:
    """(price, price_kind, price_as_of) by the priority for the instrument kind."""
    kind, code, iso = inst["kind"], inst["code"], today.isoformat()
    if kind == "fund":
        blk = store.get_block(conn, kind, code, "estimate")
        d = blk.data if blk else None
        if d and d.get("estimate") is not None and str(d.get("as_of") or "")[:10] == iso:
            return Decimal(str(d["estimate"])), "estimate", str(d["as_of"])
        blk = store.get_block(conn, kind, code, "nav")
        last = _last(blk.data, "date", "unit") if blk else None
        return (last[0], "nav", last[1]) if last else (None, None, None)
    blk = store.get_block(conn, kind, code, "quote")
    d = blk.data if blk else None
    if d and d.get("price") is not None and d.get("trade_date") == iso:
        return Decimal(str(d["price"])), "realtime", str(d.get("time") or iso)
    blk = store.get_block(conn, kind, code, "kline")
    last = _last(blk.data, "date", "close") if blk else None
    return (last[0], "close", last[1]) if last else (None, None, None)


def _s(v: Decimal | None, q: Decimal | None = None) -> str | None:
    if v is None:
        return None
    return str(v.quantize(q)) if q is not None else str(v)


def compute(conn, instrument_id: int, today: date) -> list[dict]:
    out = []
    price = kind = as_of = None
    priced = False
    for pr in ledger_repo.positions(conn):
        if pr.instrument["id"] != instrument_id:
            continue
        if not priced:
            price, kind, as_of = _price(conn, pr.instrument, today)
            priced = True
        pos = pr.position
        mv = pnl = pct = None
        if pos.quantity > 0 and price is not None:
            mv = pos.quantity * price
            pnl = mv - pos.diluted_total
            if pos.diluted_total > 0:
                pct = pnl / pos.diluted_total * 100
        out.append(
            {
                "account": pr.account,
                "quantity": _s(pos.quantity),
                "diluted_unit": _s(pos.diluted_unit),
                "avg_unit": _s(pos.avg_unit),
                "price": _s(price),
                "price_kind": kind,
                "price_as_of": as_of,
                "market_value": _s(mv, _CENT),
                "floating_pnl": _s(pnl, _CENT),
                "floating_pnl_pct": _s(pct, _CENT),
                "holding_days": (today - pos.first_date).days if pos.first_date else None,
            }
        )
    return out
