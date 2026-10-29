from datetime import date
from decimal import Decimal as D

import pytest

from panel.ledger.positions import LedgerError, Tx, compute_position


def tx(type, d=None, q="0", price="0", fee="0", amount="0", ratio=None):
    return Tx(
        type=type,
        trade_date=date.fromisoformat(d) if d else None,
        quantity=D(q),
        price=D(price),
        amount=D(amount),
        fee=D(fee),
        ratio=D(ratio) if ratio is not None else None,
    )


def test_initial_then_buy():
    p = compute_position(
        [
            tx("INITIAL", q="1000", price="12.5"),
            tx("BUY", "2026-01-05", q="500", price="10", fee="5"),
        ]
    )
    assert p.quantity == D("1500") and p.diluted_total == D("17505")
    assert p.diluted_unit == D("11.67")  # 11.67 exactly: 17505/1500
    assert p.first_date == date(2026, 1, 5)


def test_undated_initial_sorts_first_regardless_of_input_order():
    p = compute_position(
        [
            tx("SELL", "2026-01-02", q="100", price="2"),
            tx("INITIAL", q="100", price="1"),
        ]
    )
    assert p.quantity == 0


def test_sell_reduces_diluted_cost_and_realizes_avg():
    p = compute_position(
        [
            tx("BUY", "2026-01-01", q="100", price="10"),
            tx("SELL", "2026-02-01", q="50", price="12"),
        ]
    )
    assert p.quantity == D("50") and p.diluted_total == D("400")
    assert p.avg_unit == D("10") and p.realized_pnl == D("100")


def test_sell_fee_reduces_proceeds():
    p = compute_position(
        [
            tx("BUY", "2026-01-01", q="100", price="10"),
            tx("SELL", "2026-02-01", q="50", price="12", fee="5"),
        ]
    )
    assert p.realized_pnl == D("95") and p.diluted_total == D("405")


def test_cash_dividend_lowers_diluted_only():
    p = compute_position(
        [
            tx("BUY", "2026-01-01", q="100", price="10"),
            tx("DIVIDEND_CASH", "2026-06-01", amount="20"),
        ]
    )
    assert p.diluted_total == D("980") and p.avg_total == D("1000")
    assert p.realized_pnl == D("20")


def test_reinvest_adds_quantity_and_avg_cost_not_diluted():
    p = compute_position(
        [
            tx("BUY", "2026-01-01", q="100", price="10"),
            tx("DIVIDEND_REINVEST", "2026-06-01", q="10", price="5"),
        ]
    )
    assert p.quantity == D("110") and p.diluted_total == D("1000")
    assert p.avg_total == D("1050") and p.realized_pnl == D("50")


def test_split_scales_quantity():
    p = compute_position(
        [
            tx("BUY", "2026-01-01", q="100", price="13"),
            tx("SPLIT", "2026-05-01", ratio="1.3"),
        ]
    )
    assert p.quantity == D("130") and p.diluted_unit == D("10")
    assert p.avg_unit == D("10")


def test_sell_more_than_held_rejected():
    with pytest.raises(LedgerError, match="卖出数量超过持有数量"):
        compute_position(
            [
                tx("BUY", "2026-01-01", q="10", price="1"),
                tx("SELL", "2026-01-02", q="11", price="1"),
            ]
        )


def test_closed_position_has_no_unit_cost():
    p = compute_position(
        [
            tx("BUY", "2026-01-01", q="10", price="1"),
            tx("SELL", "2026-01-02", q="10", price="2"),
        ]
    )
    assert p.quantity == 0 and p.diluted_unit is None and p.avg_unit is None
    assert p.realized_pnl == D("10") and p.avg_total == 0


def test_same_day_ties_keep_input_order():
    ok = [
        tx("BUY", "2026-01-01", q="10", price="1"),
        tx("SELL", "2026-01-01", q="10", price="1"),
    ]
    assert compute_position(ok).quantity == 0
    with pytest.raises(LedgerError):
        compute_position(list(reversed(ok)))
