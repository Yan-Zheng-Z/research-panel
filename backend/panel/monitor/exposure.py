"""穿透后的行业暴露：股票按自身行业，基金 / ETF 按披露的行业配置比例分摊市值。

纯计算，不联网；调用方负责持有 ctx.lock。行业名称原样使用来源的叫法，不强行合并。
"""

from datetime import date

from panel.data import store
from panel.monitor import portfolio

OTHER = "其他/未披露"


def _stock_industry(conn, code: str) -> str | None:
    blk = store.get_block(conn, "stock", code, "profile")
    data = blk.data if blk else None
    if isinstance(data, list):
        data = data[0] if data else None
    name = data.get("industry") if isinstance(data, dict) else None
    name = str(name).strip() if name is not None else ""
    return name or None


def _fund_weights(conn, kind: str, code: str):
    """[(行业, 占净值比例%)] 与披露日期；只取最新一期，没有缓存返回 None。"""
    blk = store.get_block(conn, kind, code, "industry")
    rows = [r for r in (blk.data if blk and isinstance(blk.data, list) else []) if isinstance(r, dict)]
    rows = [r for r in rows if r.get("industry") and portfolio._num(r.get("weight_pct")) is not None]
    if not rows:
        return None, None
    latest = max(str(r.get("as_of") or "")[:10] for r in rows)
    picked = [r for r in rows if str(r.get("as_of") or "")[:10] == latest]
    return [(str(r["industry"]), portfolio._num(r["weight_pct"])) for r in picked], latest


def industry_exposure(conn, today: date, cur: list[dict] | None = None) -> dict:
    """cur：已算好的 portfolio.current_values（省略时现算）；没有基金披露日时 as_of 为 None。"""
    if cur is None:
        cur = portfolio.current_values(conn, today)
    total = sum(c["value"] for c in cur)
    agg: dict[str, float] = {}
    no_data: list[str] = []
    unknown = 0.0
    as_ofs: list[str] = []

    def add(name: str, v: float) -> None:
        agg[name] = agg.get(name, 0.0) + v

    # 同一标的跨账户合并
    held: dict[int, dict] = {}
    for c in cur:
        h = held.setdefault(c["instrument"]["id"], {"instrument": c["instrument"], "value": 0.0})
        h["value"] += c["value"]

    for h in held.values():
        inst, value = h["instrument"], h["value"]
        if inst["kind"] == "stock":
            name = _stock_industry(conn, inst["code"])
            if name:
                add(name, value)
                continue
        else:
            weights, as_of = _fund_weights(conn, inst["kind"], inst["code"])
            if weights:
                used = sum(w for _, w in weights)
                scale = 100.0 / used if used > 100 else 1.0  # 合计超过 100% 时等比缩到 100%
                for name, w in weights:
                    add(name, value * w * scale / 100)
                rest = max(0.0, 100.0 - used)
                if rest:
                    add(OTHER, value * rest / 100)
                if as_of:
                    as_ofs.append(as_of)
                continue
        no_data.append(inst["name"])
        unknown += value

    rows = [
        {"industry": n, "value": round(v, 2), "pct": round(v / total, 4) if total else 0.0}
        for n, v in agg.items()
    ]
    rows.sort(key=lambda r: -r["value"])
    return {
        "rows": rows,
        "unknown_value": round(unknown, 2),
        "no_data": no_data,
        "as_of": min(as_ofs) if as_ofs else None,
    }
