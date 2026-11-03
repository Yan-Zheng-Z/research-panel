from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Request
from pydantic import BaseModel

from panel.errors import ApiError
from panel.instruments import repo as instruments_repo
from panel.instruments.settle import settle_for
from panel.ledger import repo
from panel.ledger.positions import LedgerError, Tx

router = APIRouter()

Num = str | int | float | None
TYPES = ("INITIAL", "BUY", "SELL", "DIVIDEND_CASH", "DIVIDEND_REINVEST", "SPLIT")


class AccountBody(BaseModel):
    name: str


class TxBody(BaseModel):
    instrument_id: int
    account_id: int
    type: str
    trade_date: str | None = None
    quantity: Num = None
    price: Num = None
    amount: Num = None
    fee: Num = None
    ratio: Num = None
    is_dca: bool = False
    note: str = ""


def _num(v: Num, field: str, label: str) -> Decimal | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        raise ApiError(422, f"{label}不是有效数字", field=field) from None
    if not d.is_finite():
        raise ApiError(422, f"{label}不是有效数字", field=field)
    return d


def _req(v: Decimal | None, field: str, label: str, positive: bool) -> Decimal:
    if v is None:
        raise ApiError(422, f"{label}不能为空", field=field)
    if positive and v <= 0:
        raise ApiError(422, f"{label}必须大于 0", field=field)
    if not positive and v < 0:
        raise ApiError(422, f"{label}不能为负数", field=field)
    return v


_PRICE_Q = Decimal("0.00000001")


def _price_from_amount(t: str, qty: Decimal, amount: Decimal, fee: Decimal) -> Decimal:
    """场外基金按金额 + 份额录入时换算成交价（每笔单独算）。

    买入金额含手续费：成本 = 份额 × 价格 + 手续费 = 金额。
    卖出金额是到账金额：到账 = 份额 × 价格 − 手续费 = 金额。
    """
    if t == "BUY":
        if amount <= fee:
            raise ApiError(422, "金额必须大于手续费", field="amount")
        return ((amount - fee) / qty).quantize(_PRICE_Q)
    return ((amount + fee) / qty).quantize(_PRICE_Q)


def _to_tx(b: TxBody) -> Tx:
    t = b.type
    if t not in TYPES:
        raise ApiError(422, "流水类型不合法", field="type")
    d = None
    if b.trade_date:
        try:
            d = date.fromisoformat(b.trade_date)
        except ValueError:
            raise ApiError(422, "日期格式应为 YYYY-MM-DD", field="trade_date") from None
    if d is None and t != "INITIAL":
        raise ApiError(422, "交易日期不能为空", field="trade_date")
    q = _num(b.quantity, "quantity", "数量")
    p = _num(b.price, "price", "价格")
    a = _num(b.amount, "amount", "金额")
    f = _num(b.fee, "fee", "手续费")
    r = _num(b.ratio, "ratio", "拆分比例")
    qty = price = amount = fee = Decimal(0)
    ratio = None
    if t in ("INITIAL", "BUY", "SELL", "DIVIDEND_REINVEST"):
        qty = _req(q, "quantity", "数量", True)
        if t in ("BUY", "SELL") and f is not None:
            fee = _req(f, "fee", "手续费", False)
        if t in ("BUY", "SELL") and p is None and a is not None:
            price = _price_from_amount(t, qty, _req(a, "amount", "金额", True), fee)
        else:
            price = _req(p, "price", "价格", False)
    elif t == "DIVIDEND_CASH":
        amount = _req(a, "amount", "金额", True)
    else:
        ratio = _req(r, "ratio", "拆分比例", True)
    return Tx(t, d, qty, price, amount, fee, ratio, b.is_dca)


def _fmt(row: dict) -> dict:
    return {**row, "is_dca": bool(row["is_dca"])}


def _str(v: Decimal | None) -> str | None:
    return None if v is None else str(v)


@router.get("/api/accounts")
def accounts(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        return repo.list_accounts(ctx.conn)


@router.post("/api/accounts")
def account_add(body: AccountBody, request: Request):
    ctx = request.app.state.ctx
    name = body.name.strip()
    if not name:
        raise ApiError(422, "账户名称不能为空", field="name")
    with ctx.lock:
        acc = repo.add_account(ctx.conn, name)
    if acc is None:
        raise ApiError(409, "账户已存在", field="name")
    return acc


@router.get("/api/transactions")
def tx_list(
    request: Request, instrument_id: int | None = None, account_id: int | None = None
):
    ctx = request.app.state.ctx
    with ctx.lock:
        return [_fmt(r) for r in repo.list_tx(ctx.conn, instrument_id, account_id)]


@router.post("/api/transactions")
def tx_add(body: TxBody, request: Request):
    ctx = request.app.state.ctx
    tx = _to_tx(body)
    with ctx.lock:
        if instruments_repo.get_instrument(ctx.conn, body.instrument_id) is None:
            raise ApiError(404, "标的不存在", field="instrument_id")
        if not repo.account_exists(ctx.conn, body.account_id):
            raise ApiError(404, "账户不存在", field="account_id")
        try:
            tid = repo.add_tx(
                ctx.conn, body.instrument_id, body.account_id, tx, body.note
            )
        except LedgerError as e:
            raise ApiError(422, str(e)) from None
        return _fmt(repo.get_tx(ctx.conn, tid))


@router.delete("/api/transactions/{tx_id}")
def tx_delete(tx_id: int, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        try:
            ok = repo.delete_tx(ctx.conn, tx_id)
        except LedgerError as e:
            raise ApiError(422, f"删除后流水不合法：{e}") from None
    if not ok:
        raise ApiError(404, "流水不存在")
    return {"ok": True}


@router.delete("/api/positions/{instrument_id}")
def position_remove(instrument_id: int, account_id: int, request: Request):
    """从持仓里移除：删除该标的在该账户下的全部流水。"""
    ctx = request.app.state.ctx
    with ctx.lock:
        n = repo.delete_position(ctx.conn, instrument_id, account_id)
    if n == 0:
        raise ApiError(404, "该账户下没有这个标的的流水")
    return {"ok": True, "deleted": n}


@router.get("/api/positions")
def positions(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        rows = repo.positions(ctx.conn)
        settles = {r.instrument["id"]: settle_for(ctx.conn, r.instrument) for r in rows}
    return [
        {
            "instrument": r.instrument,
            "account": r.account,
            "quantity": _str(r.position.quantity),
            "diluted_total": _str(r.position.diluted_total),
            "diluted_unit": _str(r.position.diluted_unit),
            "avg_total": _str(r.position.avg_total),
            "avg_unit": _str(r.position.avg_unit),
            "realized_pnl": _str(r.position.realized_pnl),
            "first_date": (
                r.position.first_date.isoformat() if r.position.first_date else None
            ),
            "closed": r.position.quantity == 0,
            "settle": settles[r.instrument["id"]],
        }
        for r in rows
    ]
