from pathlib import Path

import httpx
import pytest

from panel.data import http_quotes

FIX = Path(__file__).parent / "fixtures" / "tencent"


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def fake_http():
    def make(name):
        content = (FIX / name).read_bytes()
        return _client(lambda req: httpx.Response(200, content=content))

    return make


def test_parse_quote_fields(fake_http):
    df = http_quotes.fetch_quotes(["sh600519"], client=fake_http("quote.txt"))
    assert list(df.columns) == http_quotes.QUOTE_COLS
    r = df[df["symbol"] == "sh600519"].iloc[0]
    assert r["name"] == "贵州茅台" and r["price"] > 0
    assert len(r["bids"]) == 5 and len(r["asks"]) == 5
    assert r["bids"][0] == [1371.17, 2.0] and r["asks"][0] == [1371.86, 1.0]
    assert r["prev_close"] == 1354.0 and r["high"] == 1376.0 and r["low"] == 1352.98
    assert r["time"] == "20261030112925" and r["pb"] == 6.83 and r["pe_ttm"] == 21.06
    assert len(df) == 3


def test_suspended_quote_has_no_price():
    parts = ["1", "停牌股", "600000", "0.00", "10.00"] + [""] * 60
    parts[30] = "20261030091500"
    text = 'v_sh600000="' + "~".join(parts) + '";'
    client = _client(lambda req: httpx.Response(200, content=text.encode("gbk")))
    df = http_quotes.fetch_quotes(["sh600000"], client)
    assert df.iloc[0]["price"] is None and df.iloc[0]["prev_close"] == 10.0


def test_quotes_batched_by_50():
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(200, content=b"")

    df = http_quotes.fetch_quotes([f"sh{600000 + i}" for i in range(120)], _client(handler))
    assert len(calls) == 3 and df.empty
    assert calls[0].count(",") == 49 and calls[2].count(",") == 19


def test_minutes_diff_cumulative_volume(fake_http):
    df = http_quotes.fetch_minutes("sh600519", client=fake_http("minute.json"))
    assert df["time"].iloc[0] == "09:30" and (df["volume"] >= 0).all()
    assert df["volume"].iloc[0] == 1534 and df["volume"].iloc[1] == 2280 - 1534
    assert df["amount"].iloc[1] == pytest.approx(310310499.05 - 209084200.00)
    assert df.attrs["date"] == "2026-10-30"
