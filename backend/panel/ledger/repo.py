from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from panel.clock import stamp
from panel.ledger.positions import Position, Tx, compute_position


@dataclass
class PositionRow:
    instrument: dict
    account: dict
    position: Position


_ORDER = "ORDER BY (trade_date IS NOT NULL), trade_date, id"
_QTY_TYPES = ("INITIAL", "BUY", "SELL", "DIVIDEND_REINVEST")


def _dec(s) -> Decimal:
    return Decimal(s) if s is not None else Decimal(0)


def _row_to_tx(r) -> Tx:
    return Tx(
        type=r["type"],
        trade_date=date.fromisoformat(r["trade_date"]) if r["trade_date"] else None,
        quantity=_dec(r["quantity"]),
        price=_dec(r["price"]),
        amount=_dec(r["amount"]),
        fee=_dec(r["fee"]),
        ratio=Decimal(r["ratio"]) if r["ratio"] is not None else None,
        is_dca=bool(r["is_dca"]),
    )


def _pair_txs(conn, instrument_id: int, account_id: int, skip_id: int | None = None):
    rows = conn.execute(
        "SELECT * FROM transactions WHERE instrument_id=? AND account_id=? " + _ORDER,
        (instrument_id, account_id),
    ).fetchall()
    return [_row_to_tx(r) for r in rows if r["id"] != skip_id]


def add_tx(conn, instrument_id: int, account_id: int, tx: Tx, note: str = "") -> int:
    # validate the whole ledger of this (instrument, account) before writing
    compute_position(_pair_txs(conn, instrument_id, account_id) + [tx])
    has_qty = tx.type in _QTY_TYPES
    if has_qty:
        amount = tx.quantity * tx.price
    elif tx.type == "DIVIDEND_CASH":
        amount = tx.amount
    else:
        amount = None
    cur = conn.execute(
        "INSERT INTO transactions (instrument_id, account_id, type, trade_date,"
        " quantity, price, amount, fee, ratio, note, created_at, is_dca)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            instrument_id,
            account_id,
            tx.type,
            tx.trade_date.isoformat() if tx.trade_date else None,
            str(tx.quantity) if has_qty else None,
            str(tx.price) if has_qty else None,
            None if amount is None else str(amount),
            str(tx.fee) if tx.type in ("BUY", "SELL") else None,
            str(tx.ratio) if tx.type == "SPLIT" else None,
            note,
            stamp(),
            1 if tx.is_dca else 0,
        ),
    )
    conn.commit()
    return cur.lastrowid


def get_tx(conn, tx_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
    return dict(r) if r else None


def list_tx(conn, instrument_id: int | None = None, account_id: int | None = None):
    where, args = [], []
    if instrument_id is not None:
        where.append("instrument_id=?")
        args.append(instrument_id)
    if account_id is not None:
        where.append("account_id=?")
        args.append(account_id)
    sql = "SELECT * FROM transactions"
    if where:
        sql += " WHERE " + " AND ".join(where)
    return [dict(r) for r in conn.execute(sql + " " + _ORDER, args).fetchall()]


def delete_tx(conn, tx_id: int) -> bool:
    """Delete a transaction; raises LedgerError if the remaining ledger is invalid."""
    row = conn.execute(
        "SELECT instrument_id, account_id FROM transactions WHERE id=?", (tx_id,)
    ).fetchone()
    if row is None:
        return False
    compute_position(
        _pair_txs(conn, row["instrument_id"], row["account_id"], skip_id=tx_id)
    )
    conn.execute("DELETE FROM transactions WHERE id=?", (tx_id,))
    conn.commit()
    return True


def delete_position(conn, instrument_id: int, account_id: int) -> int:
    """Delete every transaction of one instrument in one account; returns the count."""
    cur = conn.execute(
        "DELETE FROM transactions WHERE instrument_id=? AND account_id=?",
        (instrument_id, account_id),
    )
    conn.commit()
    return cur.rowcount


def positions(conn) -> list[PositionRow]:
    pairs = conn.execute(
        "SELECT DISTINCT t.account_id, i.code, i.id AS instrument_id"
        " FROM transactions t JOIN instruments i ON i.id = t.instrument_id"
        " ORDER BY t.account_id, i.code, i.id"
    ).fetchall()
    out = []
    for p in pairs:
        inst = conn.execute(
            "SELECT id, kind, code, name, exchange FROM instruments WHERE id=?",
            (p["instrument_id"],),
        ).fetchone()
        acc = conn.execute(
            "SELECT id, name FROM accounts WHERE id=?", (p["account_id"],)
        ).fetchone()
        txs = _pair_txs(conn, p["instrument_id"], p["account_id"])
        out.append(PositionRow(dict(inst), dict(acc), compute_position(txs)))
    return out


def list_accounts(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT id, name FROM accounts ORDER BY id")]


def account_exists(conn, account_id: int) -> bool:
    return conn.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone() is not None


def add_account(conn, name: str) -> dict | None:
    if conn.execute("SELECT 1 FROM accounts WHERE name=?", (name,)).fetchone():
        return None
    cur = conn.execute("INSERT INTO accounts (name) VALUES (?)", (name,))
    conn.commit()
    return {"id": cur.lastrowid, "name": name}
