from datetime import date
from pathlib import Path

import akshare
import httpx
import pandas as pd
import pytest

from panel.data import briefing_sources

FX = Path(__file__).parent / "fixtures" / "akshare"
TENCENT = Path(__file__).parent / "fixtures" / "tencent"

_FUNCS = {
    "futures_foreign_hist": "briefing_a50.csv",
    "futures_foreign_commodity_realtime": "briefing_commodities.csv",
    "bond_zh_us_rate": "briefing_us10y.csv",
    "news_economic_baidu": "briefing_macro_calendar.csv",
    "stock_info_global_cls": "briefing_flash_news_cls.csv",
    "stock_info_global_em": "briefing_flash_news_em.csv",
}


def _frame(name):
    return pd.read_csv(FX / name, dtype=str)


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def calls():
    return {}


@pytest.fixture
def patch_ak(monkeypatch, calls):
    def fake_index(symbol=None, **kw):
        calls["index_us_stock_sina"] = kw
        df = _frame("briefing_us_indices.csv")
        return df[df["symbol"] == symbol].drop(columns=["symbol"]).reset_index(drop=True)

    monkeypatch.setattr(akshare, "index_us_stock_sina", fake_index)
    for func, fixture in _FUNCS.items():

        def fake(_f=func, _fx=fixture, **kw):
            calls[_f] = kw
            return _frame(_fx)

        monkeypatch.setattr(akshare, func, fake)


@pytest.fixture
def fake_http():
    def make():
        content = (TENCENT / "fx_usdcny.txt").read_bytes()
        return _client(lambda req: httpx.Response(200, content=content))

    return make


def test_us_indices_columns_and_rows(patch_ak):
    df = briefing_sources.fetch_us_indices()
    assert list(df.columns) == ["name", "symbol", "date", "close", "change", "pct"]
    assert len(df) == 3
    assert list(df["name"]) == ["道琼斯", "纳斯达克", "标普 500"]
    assert list(df["symbol"]) == [".DJI", ".IXIC", ".INX"]
    assert df["close"].dtype == "float64" and df["pct"].dtype == "float64"
    assert all(d.count("-") == 2 for d in df["date"])


def test_us_indices_change_from_last_two_rows(patch_ak):
    raw = _frame("briefing_us_indices.csv")
    df = briefing_sources.fetch_us_indices()
    for symbol, name in ((".DJI", "道琼斯"), (".IXIC", "纳斯达克"), (".INX", "标普 500")):
        rows = raw[raw["symbol"] == symbol]
        prev, last = float(rows["close"].iloc[-2]), float(rows["close"].iloc[-1])
        row = df[df["symbol"] == symbol].iloc[0]
        assert row["name"] == name
        assert row["date"] == rows["date"].iloc[-1]
        assert row["close"] == pytest.approx(last)
        assert row["change"] == pytest.approx(last - prev, abs=0.01)
        assert row["pct"] == pytest.approx((last / prev - 1) * 100, abs=0.01)


def test_a50_columns_and_last_two_rows(patch_ak):
    raw = _frame("briefing_a50.csv")
    df = briefing_sources.fetch_a50()
    assert list(df.columns) == ["name", "date", "close", "change", "pct"]
    assert len(df) == 1
    row = df.iloc[0]
    prev, last = float(raw["close"].iloc[-2]), float(raw["close"].iloc[-1])
    assert row["name"] == "富时中国A50期货"
    assert row["date"] == raw["date"].iloc[-1]
    assert row["close"] == pytest.approx(last)
    assert row["change"] == pytest.approx(last - prev, abs=0.01)
    assert row["pct"] == pytest.approx((last / prev - 1) * 100, abs=0.01)
    assert df["close"].dtype == "float64"


def test_commodities_columns_and_fields(patch_ak):
    df = briefing_sources.fetch_commodities()
    assert list(df.columns) == ["name", "price", "change", "pct", "time"]
    assert list(df["name"]) == ["COMEX黄金", "NYMEX原油"]
    assert df["price"].dtype == "float64" and df["pct"].dtype == "float64"
    gold = df.iloc[0]
    assert gold["price"] == pytest.approx(3884.284)
    assert gold["change"] == pytest.approx(-147.116, abs=0.01)
    assert gold["time"] == "2026-10-31 04:59"


def test_us10y_columns_and_change_bp(patch_ak):
    raw = _frame("briefing_us10y.csv")
    values = pd.to_numeric(raw["美国国债收益率10年"], errors="coerce").dropna()
    df = briefing_sources.fetch_us10y()
    assert list(df.columns) == ["name", "date", "value", "change_bp"]
    row = df.iloc[0]
    assert row["name"] == "10年期美债收益率"
    assert row["date"] == raw.loc[values.index[-1], "日期"]
    assert row["value"] == pytest.approx(float(values.iloc[-1]))
    assert row["change_bp"] == pytest.approx(
        (float(values.iloc[-1]) - float(values.iloc[-2])) * 100, abs=0.01
    )
    assert df["value"].dtype == "float64"


def test_usdcny_parse_fields(fake_http):
    df = briefing_sources.fetch_usdcny(fake_http())
    assert list(df.columns) == ["name", "price", "change", "pct", "time"]
    row = df.iloc[0]
    assert row["name"] == "美元兑人民币"
    assert row["price"] == pytest.approx(6.6540)
    assert row["change"] == pytest.approx(-0.0070)
    assert row["pct"] == pytest.approx(-0.11)
    assert row["time"] == "2026-10-31 02:59"
    assert df["price"].dtype == "float64"


def test_macro_calendar_columns_and_values(patch_ak):
    df = briefing_sources.fetch_macro_calendar(date(2026, 10, 30))
    assert list(df.columns) == [
        "time", "region", "event", "actual", "forecast", "previous", "importance",
    ]
    assert len(df) == 156
    first = df.iloc[0]
    assert first["time"] == "2026-10-30 01:00" and first["region"] == "美国"
    assert all(t.startswith("2026-10-30 ") and len(t) == 16 for t in df["time"])
    assert first["event"] == "美国10月29日7年期国债竞拍-投标倍数(倍)"
    assert first["actual"] == "2.46"
    assert first["forecast"] is None and first["previous"] == "2.42"


def test_macro_calendar_importance_int(patch_ak):
    df = briefing_sources.fetch_macro_calendar(date(2026, 10, 30))
    assert df["importance"].dtype == object
    assert all(isinstance(v, int) and 1 <= v <= 3 for v in df["importance"])


def test_macro_calendar_converts_date(patch_ak, calls):
    briefing_sources.fetch_macro_calendar(date(2026, 10, 30))
    assert calls["news_economic_baidu"]["date"] == "20261030"


def test_macro_calendar_importance_mapping(patch_ak, monkeypatch):
    raw = pd.DataFrame(
        {
            "日期": ["2026-10-30"] * 4,
            "时间": ["09:00", "09:00", "", "10:30"],
            "地区": ["中国"] * 4,
            "事件": ["a", "b", "c", "d"],
            "公布": ["1", "", None, "4"],
            "预期": ["", "2", "3", ""],
            "前值": ["0", "1", "2", "3"],
            "重要性": ["高", "中", "低", ""],
        }
    )
    monkeypatch.setattr(akshare, "news_economic_baidu", lambda **kw: raw)
    df = briefing_sources.fetch_macro_calendar(date(2026, 10, 30))
    assert list(df["importance"]) == [3, 2, 1, None]
    assert list(df["time"]) == [
        "2026-10-30 09:00", "2026-10-30 09:00", "", "2026-10-30 10:30",
    ]
    assert list(df["actual"]) == ["1", None, None, "4"]


def test_flash_news_columns_and_sources(patch_ak):
    df = briefing_sources.fetch_flash_news()
    assert list(df.columns) == ["title", "content", "time", "source", "url"]
    assert set(df["source"]) == {"财联社", "东方财富"}
    assert len(df) == 206  # 220 raw rows, 14 titles appear in both sources
    assert df["title"].is_unique
    assert all(t.count("-") == 2 for t in df["time"])
    assert df.loc[df["source"] == "财联社", "url"].isna().all()
    assert df.loc[df["source"] == "东方财富", "url"].notna().all()


def test_flash_news_dedup_by_title_and_sorted(patch_ak, monkeypatch):
    em = _frame("briefing_flash_news_em.csv")
    cls = _frame("briefing_flash_news_cls.csv")
    cls_titles = set(cls["标题"])
    title = next(t for t in em["标题"] if t not in cls_titles)
    duplicate = pd.DataFrame(
        [
            {
                "标题": title,
                "内容": "重复的财联社快讯",
                "发布日期": "2026-10-31",
                "发布时间": "20:00:00",
            }
        ]
    )
    monkeypatch.setattr(
        akshare,
        "stock_info_global_cls",
        lambda **kw: pd.concat([cls, duplicate], ignore_index=True),
    )
    df = briefing_sources.fetch_flash_news()
    assert df["title"].is_unique
    assert (df["title"] == title).sum() == 1
    assert df.loc[df["title"] == title, "source"].iloc[0] == "东方财富"
    assert list(df["time"]) == sorted(df["time"], reverse=True)
