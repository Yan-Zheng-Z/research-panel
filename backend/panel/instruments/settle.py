"""交易规则标签：T+0 / T+1 / 场外确认日（用户 2026-11-03 确认的规则）。

- A 股股票：T+1。
- 场内 ETF：跨境 / QDII、债券、黄金及商品、货币类为 T+0，其余（股票类）为 T+1。
  基金类型取不到、名称也看不出时显示 T+?，不猜。
- 场外基金：不能日内交易，标申赎确认日；QDII 为 T+2，其余 T+1。
"""

from panel.data.store import get_block

# 基金类型里出现这些字样的 ETF 是 T+0
_T0_TYPE_KEYS = ("海外", "QDII", "债券", "固收", "商品", "货币")
# 东方财富可能把港股 / 海外 ETF 标成"指数型-股票"，名称兜底
_T0_NAME_KEYS = (
    "恒生", "港股", "纳指", "纳斯达克", "标普", "日经", "德国", "法国", "中概",
    "黄金", "债", "货币",
)

_HINT_STOCK = "A 股：当天买入，下一交易日才能卖出"
_HINT_T0 = "跨境 / 债券 / 商品 / 货币类 ETF：当天买入当天可卖，可以做日内交易"
_HINT_T1 = "股票类 ETF：当天买入，下一交易日才能卖出"
_HINT_UNKNOWN_ETF = "暂未取到基金类型，无法判断是 T+0 还是 T+1"
_HINT_OTC = "场外基金：不能日内交易；申购 / 赎回在 T+{n} 日确认"
_HINT_OTC_UNKNOWN = "场外基金：不能日内交易；暂未取到基金类型，确认日未知"


def _has(text: str | None, keys: tuple[str, ...]) -> bool:
    return bool(text) and any(k in text for k in keys)


def settle(kind: str, name: str, fund_type: str | None) -> dict:
    """Return ``{"label", "t0", "hint"}`` for one instrument."""
    if kind == "stock":
        return {"label": "T+1", "t0": False, "hint": _HINT_STOCK}
    if kind == "etf":
        if _has(fund_type, _T0_TYPE_KEYS) or _has(name, _T0_NAME_KEYS):
            return {"label": "T+0", "t0": True, "hint": _HINT_T0}
        if fund_type:
            return {"label": "T+1", "t0": False, "hint": _HINT_T1}
        return {"label": "T+?", "t0": False, "hint": _HINT_UNKNOWN_ETF}
    # 场外基金
    if _has(fund_type, ("QDII",)) or _has(name, ("QDII",)):
        return {"label": "场外·T+2 确认", "t0": False, "hint": _HINT_OTC.format(n=2)}
    if fund_type:
        return {"label": "场外·T+1 确认", "t0": False, "hint": _HINT_OTC.format(n=1)}
    return {"label": "场外", "t0": False, "hint": _HINT_OTC_UNKNOWN}


def fund_type_of(conn, kind: str, code: str) -> str | None:
    """基金类型：先查代码表附带的类型，再查档案里缓存的基金概况。"""
    if kind == "stock":
        return None
    row = conn.execute("SELECT fund_type FROM fund_types WHERE code=?", (code,)).fetchone()
    if row and row[0]:
        return row[0]
    block = get_block(conn, kind, code, "overview")
    if block and isinstance(block.data, list) and block.data:
        value = block.data[0].get("fund_type") if isinstance(block.data[0], dict) else None
        if value:
            return str(value)
    return None


def settle_for(conn, inst) -> dict:
    """Tag for an instrument row/dict with ``kind``, ``code``, ``name``. Caller holds the lock."""
    return settle(inst["kind"], inst["name"], fund_type_of(conn, inst["kind"], inst["code"]))
