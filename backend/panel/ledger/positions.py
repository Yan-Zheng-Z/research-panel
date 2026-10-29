from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

TxType = Literal[
    "INITIAL", "BUY", "SELL", "DIVIDEND_CASH", "DIVIDEND_REINVEST", "SPLIT"
]

ZERO = Decimal(0)
_Q4 = Decimal("0.0001")


class LedgerError(ValueError):
    pass


@dataclass
class Tx:
    type: TxType
    trade_date: date | None = None
    quantity: Decimal = ZERO
    price: Decimal = ZERO
    amount: Decimal = ZERO
    fee: Decimal = ZERO
    ratio: Decimal | None = None
    is_dca: bool = False


@dataclass
class Position:
    quantity: Decimal
    diluted_total: Decimal
    diluted_unit: Decimal | None
    avg_total: Decimal
    avg_unit: Decimal | None
    realized_pnl: Decimal
    first_date: date | None  # earliest dated INITIAL / BUY / DIVIDEND_REINVEST


def _q(v: Decimal) -> Decimal:
    return v.quantize(_Q4)


def _sort_key(t: Tx):
    # undated INITIAL first; sorted() is stable so equal dates keep input order
    return (t.trade_date is not None, t.trade_date or date.min)


def compute_position(txs: list[Tx]) -> Position:
    qty = diluted = avg = realized = ZERO
    first: date | None = None
    for t in sorted(txs, key=_sort_key):
        if t.type in ("INITIAL", "BUY", "DIVIDEND_REINVEST") and t.trade_date:
            first = t.trade_date if first is None else min(first, t.trade_date)
        if t.type == "INITIAL":
            qty += t.quantity
            diluted += t.quantity * t.price
            avg += t.quantity * t.price
        elif t.type == "BUY":
            cost = t.quantity * t.price + t.fee
            qty += t.quantity
            diluted += cost
            avg += cost
        elif t.type == "SELL":
            if t.quantity > qty:
                raise LedgerError("卖出数量超过持有数量")
            proceeds = t.quantity * t.price - t.fee
            avg_cost = avg * t.quantity / qty  # avg_unit * q, unit not pre-rounded
            diluted -= proceeds
            realized += proceeds - avg_cost
            avg -= avg_cost
            qty -= t.quantity
        elif t.type == "DIVIDEND_CASH":
            diluted -= t.amount
            realized += t.amount
        elif t.type == "DIVIDEND_REINVEST":
            value = t.quantity * t.price
            qty += t.quantity
            avg += value
            realized += value
        elif t.type == "SPLIT":
            qty *= t.ratio
        else:  # pragma: no cover
            raise LedgerError(f"未知流水类型：{t.type}")
    if qty == 0:
        avg = ZERO  # no rounding residue on a closed position
    return Position(
        quantity=_q(qty),
        diluted_total=_q(diluted),
        diluted_unit=_q(diluted / qty) if qty else None,
        avg_total=_q(avg),
        avg_unit=_q(avg / qty) if qty else None,
        realized_pnl=_q(realized),
        first_date=first,
    )
