"""Tencent realtime quotes and minute chart (plain HTTP, no AKShare).

Quote responses are GBK text, one `v_<symbol>="a~b~c...";` line per symbol. The minute
endpoint returns UTF-8 JSON with cumulative volume (lots) and amount (yuan) per minute.
"""

import json
import re

import httpx
import pandas as pd

QUOTE_URL = "http://qt.gtimg.cn/q="
MINUTE_URL = "https://web.ifzq.gtimg.cn/appstock/app/minute/query"
BATCH = 50

QUOTE_COLS = [
    "symbol", "name", "price", "prev_close", "open", "high", "low", "change", "pct",
    "volume", "amount", "turnover_pct", "pe_ttm", "total_mv", "pb", "time", "bids", "asks",
]
MINUTE_COLS = ["time", "price", "volume", "amount"]

_LINE = re.compile(r'v_(\w+)="([^"]*)"')
_BID_IDX = [(9, 10), (11, 12), (13, 14), (15, 16), (17, 18)]
_ASK_IDX = [(19, 20), (21, 22), (23, 24), (25, 26), (27, 28)]


def _num(parts: list[str], i: int) -> float | None:
    if i >= len(parts):
        return None
    s = parts[i].strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _depth(parts: list[str], idx: list[tuple[int, int]]) -> list[list[float | None]]:
    return [[_num(parts, p), _num(parts, v)] for p, v in idx]


def _parse_row(symbol: str, parts: list[str]) -> dict:
    price = _num(parts, 3)
    suspended = not price  # None or 0
    row = {
        "symbol": symbol,
        "name": parts[1] if len(parts) > 1 else "",
        "price": None if suspended else price,
        "prev_close": _num(parts, 4),
        "open": _num(parts, 5),
        "high": _num(parts, 33),
        "low": _num(parts, 34),
        "change": _num(parts, 31),
        "pct": _num(parts, 32),
        "volume": _num(parts, 36),
        "amount": _num(parts, 37),
        "turnover_pct": _num(parts, 38),
        "pe_ttm": _num(parts, 39),
        "total_mv": _num(parts, 45),
        "pb": _num(parts, 46),
        "time": parts[30].strip() if len(parts) > 30 else "",
        "bids": _depth(parts, _BID_IDX),
        "asks": _depth(parts, _ASK_IDX),
    }
    if suspended:
        for k in ("open", "high", "low", "change", "pct"):
            if not row[k]:
                row[k] = None
    return row


def parse_quotes(text: str) -> list[dict]:
    rows = []
    for symbol, body in _LINE.findall(text):
        parts = body.split("~")
        if len(parts) < 5 or not parts[1]:
            continue  # unknown symbol: Tencent answers `v_pv_none_match="1"`
        rows.append(_parse_row(symbol, parts))
    return rows


def fetch_quotes(symbols: list[str], client: httpx.Client) -> pd.DataFrame:
    rows: list[dict] = []
    for i in range(0, len(symbols), BATCH):
        chunk = symbols[i : i + BATCH]
        resp = client.get(QUOTE_URL + ",".join(chunk))
        resp.raise_for_status()
        rows.extend(parse_quotes(resp.content.decode("gbk", errors="replace")))
    return pd.DataFrame(rows, columns=QUOTE_COLS)


def fetch_minutes(symbol: str, client: httpx.Client) -> pd.DataFrame:
    """Per-minute rows for the latest trading day; volume/amount are differenced from
    Tencent's cumulative series. Frame `attrs["date"]` = "YYYY-MM-DD"."""
    resp = client.get(MINUTE_URL, params={"code": symbol})
    resp.raise_for_status()
    body = json.loads(resp.content.decode("utf-8", errors="replace"))
    node = (body.get("data") or {}).get(symbol) or {}
    inner = node.get("data") or {}
    lines = inner.get("data") or []
    out, prev_v, prev_a = [], 0.0, 0.0
    for line in lines:
        f = line.split()
        if len(f) < 4:
            continue
        hhmm = f[0].zfill(4)
        cum_v, cum_a = float(f[2]), float(f[3])
        out.append(
            {
                "time": f"{hhmm[:2]}:{hhmm[2:]}",
                "price": float(f[1]),
                "volume": max(cum_v - prev_v, 0.0),
                "amount": max(cum_a - prev_a, 0.0),
            }
        )
        prev_v, prev_a = cum_v, cum_a
    df = pd.DataFrame(out, columns=MINUTE_COLS)
    d = str(inner.get("date") or "")
    if len(d) == 8:
        df.attrs["date"] = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    return df
