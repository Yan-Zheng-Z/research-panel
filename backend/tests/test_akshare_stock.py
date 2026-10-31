from pathlib import Path

import akshare
import pandas as pd
import pytest

from panel.data import akshare_stock

FX = Path(__file__).parent / "fixtures" / "akshare"

_MINUTE_FILES = {"sh600519": "stock_minute_60.csv", "sh510300": "etf_minute_5.csv"}

_FUNCS = {
    "stock_zh_a_daily": "stock_kline.csv",
    "stock_zh_a_hist_tx": "stock_kline_tx.csv",
    "stock_profile_cninfo": "stock_profile.csv",
    "stock_value_em": "stock_valuation.csv",
    "stock_financial_abstract": "stock_financials.csv",
    "stock_news_em": "stock_news.csv",
    "stock_individual_notice_report": "stock_notices.csv",
    "stock_research_report_em": "stock_research.csv",
    "stock_zh_index_daily": "index_kline.csv",
    "stock_zh_index_daily_tx": "index_kline_tx.csv",
}


def _raise(exc):
    def fn(**kw):
        raise exc

    return fn


@pytest.fixture
def calls():
    return {}


@pytest.fixture
def patch_ak(monkeypatch, calls):
    for func, fixture in _FUNCS.items():

        def fake(_f=func, _fx=fixture, **kw):
            calls[_f] = kw
            return pd.read_csv(FX / _fx, dtype=str)

        monkeypatch.setattr(akshare, func, fake)

    def fake_minute(*, symbol, period, adjust):
        calls["stock_zh_a_minute"] = {"symbol": symbol, "period": period, "adjust": adjust}
        return pd.read_csv(FX / _MINUTE_FILES[symbol], dtype=str)

    monkeypatch.setattr(akshare, "stock_zh_a_minute", fake_minute)


def test_fetch_minute_kline_normalizes(patch_ak, calls):
    df = akshare_stock.fetch_minute_kline("600519", "stock", "60")
    assert list(df.columns) == [
        "date", "open", "high", "low", "close", "volume", "amount", "turnover"
    ]
    assert df.attrs["source"] == "sina"
    assert calls["stock_zh_a_minute"] == {
        "symbol": "sh600519", "period": "60", "adjust": "qfq"
    }
    assert len(df) == 300
    assert df["date"].str.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}").all()
    assert df["turnover"].isna().all()
    assert df["close"].dtype == "float64" and df["close"].iloc[0] > 0

    etf = akshare_stock.fetch_minute_kline("510300", "etf", "5")
    assert calls["stock_zh_a_minute"] == {
        "symbol": "sh510300", "period": "5", "adjust": ""
    }
    assert len(etf) == 300 and etf["date"].str.fullmatch(
        r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}"
    ).all()


def test_kline_normalizes_sina(patch_ak):
    df = akshare_stock.fetch_kline("600519", "20261020", "20261030")
    assert list(df.columns) == ["date", "open", "high", "low", "close", "volume", "amount", "turnover"]
    assert df.attrs["source"] == "sina" and df["date"].iloc[0].count("-") == 2
    assert df["close"].dtype == "float64" and df["close"].iloc[0] > 0


def test_kline_falls_back_to_tencent(patch_ak, monkeypatch):
    monkeypatch.setattr(akshare, "stock_zh_a_daily", _raise(ConnectionError("blocked")))
    df = akshare_stock.fetch_kline("600519", "20261020", "20261030")
    assert df.attrs["source"] == "tencent" and df["volume"].isna().all()
    assert df["close"].iloc[0] > 0 and df["date"].iloc[0].count("-") == 2


def test_kline_both_fail_raises_last(patch_ak, monkeypatch):
    monkeypatch.setattr(akshare, "stock_zh_a_daily", _raise(ConnectionError("a")))
    monkeypatch.setattr(akshare, "stock_zh_a_hist_tx", _raise(TimeoutError("b")))
    with pytest.raises(TimeoutError):
        akshare_stock.fetch_kline("600519", "20261020", "20261030")


def test_kline_uses_sz_prefix_for_shenzhen(patch_ak, calls):
    akshare_stock.fetch_kline("000001", "20261020", "20261030")
    assert calls["stock_zh_a_daily"]["symbol"] == "sz000001"


def test_kline_rejects_unknown_code(patch_ak):
    with pytest.raises(ValueError):
        akshare_stock.fetch_kline("510300", "20261020", "20261030")


def test_financials_long_format(patch_ak):
    df = akshare_stock.fetch_financials("600519")
    assert list(df.columns) == ["category", "indicator", "period", "value"]
    row = df[(df.indicator == "营业总收入") & (df.period == "2025-12-31")]
    assert len(row) >= 1 and row["value"].iloc[0] > 0
    assert df["value"].notna().all()


def test_profile_fields(patch_ak):
    df = akshare_stock.fetch_profile("600519")
    assert list(df.columns) == ["company", "industry", "market", "listed_date", "main_business", "indices"]
    assert df.iloc[0]["industry"] == "酒、饮料和精制茶制造业"
    assert df.iloc[0]["listed_date"].count("-") == 2


def test_research_limited_and_sorted(patch_ak):
    df = akshare_stock.fetch_research("600519")
    assert len(df) <= 50 and list(df["date"]) == sorted(df["date"], reverse=True)
    assert list(df.columns) == ["title", "rating", "org", "date", "pdf_url", "industry"]


def test_valuation_columns(patch_ak):
    df = akshare_stock.fetch_valuation("600519")
    assert list(df.columns) == ["date", "close", "pct", "total_mv", "float_mv", "pe_ttm", "pe_static", "pb"]
    assert df["pe_ttm"].dtype == "float64"


def test_news_columns_and_order(patch_ak):
    df = akshare_stock.fetch_news("600519")
    assert list(df.columns) == ["title", "content", "published_at", "source", "url"]
    assert list(df["published_at"]) == sorted(df["published_at"], reverse=True)


def test_notices_columns(patch_ak, calls):
    df = akshare_stock.fetch_notices("600519", "20260101", "20261030")
    assert list(df.columns) == ["title", "type", "date", "url"]
    assert calls["stock_individual_notice_report"]["security"] == "600519"


def test_notices_empty_window_returns_empty(monkeypatch):
    monkeypatch.setattr(akshare, "stock_individual_notice_report", _raise(KeyError("代码")))
    df = akshare_stock.fetch_notices("600519", "20261001", "20261002")
    assert df.empty and list(df.columns) == ["title", "type", "date", "url"]


def test_index_kline_columns(patch_ak):
    df = akshare_stock.fetch_index_kline()
    assert list(df.columns) == ["date", "close"] and df.attrs["source"] == "sina"


def test_index_kline_falls_back_to_tencent(patch_ak, monkeypatch):
    monkeypatch.setattr(akshare, "stock_zh_index_daily", _raise(ConnectionError("x")))
    df = akshare_stock.fetch_index_kline("sh000300")
    assert list(df.columns) == ["date", "close"] and df.attrs["source"] == "tencent"
