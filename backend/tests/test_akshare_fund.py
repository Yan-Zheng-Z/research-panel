from datetime import date
from pathlib import Path

import akshare
import pandas as pd
import pytest

from panel.data import akshare_fund

FX = Path(__file__).parent / "fixtures" / "akshare"

_FUNCS = {
    "fund_etf_fund_info_em": "etf_nav.csv",
    "fund_etf_hist_em": "etf_kline.csv",
    "fund_etf_hist_sina": "etf_kline_sina.csv",
    "fund_overview_em": "fund_overview.csv",
    "fund_individual_achievement_xq": "fund_ranking.csv",
    "fund_portfolio_hold_em": "fund_holdings.csv",
    "fund_portfolio_industry_allocation_em": "fund_industry.csv",
    "fund_manager_em": "fund_manager.csv",
    "fund_announcement_report_em": "fund_announcement_report.csv",
    "fund_announcement_personnel_em": "fund_announcement_personnel.csv",
    "fund_value_estimation_em": "fund_estimates.csv",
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

    def open_fund(symbol, indicator):
        calls["fund_open_fund_info_em"] = {"symbol": symbol, "indicator": indicator}
        name = "fund_nav_unit.csv" if indicator == "单位净值走势" else "fund_nav_acc.csv"
        return pd.read_csv(FX / name, dtype=str)

    monkeypatch.setattr(akshare, "fund_open_fund_info_em", open_fund)


def test_fund_nav_merges_unit_and_acc(patch_ak):
    df = akshare_fund.fetch_fund_nav("110022")
    assert list(df.columns) == ["date", "unit", "acc", "daily_pct"] and df["acc"].notna().any()
    assert df["unit"].dtype == "float64" and df["date"].iloc[0].count("-") == 2
    assert list(df["date"]) == sorted(df["date"])


def test_etf_nav_columns(patch_ak):
    df = akshare_fund.fetch_etf_nav("510300")
    assert list(df.columns) == ["date", "unit", "acc", "daily_pct"]
    assert df["unit"].dtype == "float64" and df["acc"].notna().all()


def test_etf_kline_eastmoney(patch_ak):
    df = akshare_fund.fetch_etf_kline("510300", "20260901", "20261030")
    assert list(df.columns) == ["date", "open", "high", "low", "close", "volume", "amount", "turnover"]
    assert df.attrs["source"] == "eastmoney" and df["close"].iloc[0] > 0


def test_etf_kline_falls_back_to_sina(patch_ak, monkeypatch, calls):
    monkeypatch.setattr(akshare, "fund_etf_hist_em", _raise(ConnectionError()))
    df = akshare_fund.fetch_etf_kline("510300", "20261020", "20261030")
    assert df.attrs["source"] == "sina" and df["date"].min() >= "2026-10-20"
    assert df["date"].max() <= "2026-10-30" and len(df) > 0
    assert calls["fund_etf_hist_sina"]["symbol"] == "sh510300"
    assert df["turnover"].isna().all()


def test_etf_kline_both_fail_raises(patch_ak, monkeypatch):
    monkeypatch.setattr(akshare, "fund_etf_hist_em", _raise(ConnectionError()))
    monkeypatch.setattr(akshare, "fund_etf_hist_sina", _raise(TimeoutError()))
    with pytest.raises(TimeoutError):
        akshare_fund.fetch_etf_kline("510300", "20261020", "20261030")


def test_overview_columns(patch_ak):
    df = akshare_fund.fetch_overview("110022")
    assert list(df.columns) == [
        "full_name", "fund_type", "issue_date", "inception", "net_assets", "shares",
        "company", "custodian", "managers", "dividends", "mgmt_fee", "custody_fee",
        "sales_fee", "max_subscribe_fee", "benchmark", "tracking",
    ]
    assert len(df) == 1 and df.iloc[0]["company"] == "易方达基金"


def test_ranking_columns_and_rank_string(patch_ak):
    df = akshare_fund.fetch_ranking("110022")
    assert list(df.columns) == ["kind", "period", "return_pct", "max_drawdown_pct", "rank"]
    assert df["return_pct"].dtype == "float64"
    row = df[df["period"] == "近1年"].iloc[0]
    assert "/" in row["rank"] and isinstance(row["rank"], str)


def test_holdings_keep_latest_quarter(patch_ak, calls):
    df = akshare_fund.fetch_holdings("110022", date(2025, 11, 5))
    assert list(df.columns) == ["stock_code", "stock_name", "weight_pct", "shares", "market_value", "quarter"]
    assert df["quarter"].nunique() == 1 and df["weight_pct"].dtype == "float64"
    assert calls["fund_portfolio_hold_em"]["date"] == "2025"


def test_holdings_falls_back_to_previous_year_and_keeps_latest_quarter(patch_ak, monkeypatch):
    full = pd.read_csv(FX / "fund_holdings.csv", dtype=str)

    def fake(symbol, date):
        return full.iloc[0:0] if date == "2026" else full

    monkeypatch.setattr(akshare, "fund_portfolio_hold_em", fake)
    df = akshare_fund.fetch_holdings("110022", date(2026, 1, 5))
    assert df["quarter"].nunique() == 1 and len(df) > 0


def test_holdings_previous_year_after_failure(patch_ak, monkeypatch):
    full = pd.read_csv(FX / "fund_holdings.csv", dtype=str)

    def fake(symbol, date):
        if date == "2026":
            raise ConnectionError()
        return full

    monkeypatch.setattr(akshare, "fund_portfolio_hold_em", fake)
    assert len(akshare_fund.fetch_holdings("110022", date(2026, 1, 5))) > 0


def test_holdings_both_empty_returns_empty(patch_ak, monkeypatch):
    monkeypatch.setattr(akshare, "fund_portfolio_hold_em", lambda symbol, date: pd.DataFrame())
    df = akshare_fund.fetch_holdings("110022", date(2026, 1, 5))
    assert df.empty and "quarter" in df.columns


def test_holdings_all_fail_raises(patch_ak, monkeypatch):
    monkeypatch.setattr(akshare, "fund_portfolio_hold_em", _raise(ConnectionError()))
    with pytest.raises(ConnectionError):
        akshare_fund.fetch_holdings("110022", date(2026, 1, 5))


def test_industry_latest_as_of(patch_ak):
    df = akshare_fund.fetch_industry("110022", date(2026, 1, 5))
    assert list(df.columns) == ["industry", "weight_pct", "market_value", "as_of"]
    assert df["as_of"].nunique() == 1 and df["as_of"].iloc[0] == "2025-12-31"
    assert df["weight_pct"].dtype == "float64"


def test_manager_table_columns(patch_ak):
    df = akshare_fund.fetch_manager_table()
    assert list(df.columns) == ["name", "company", "fund_code", "fund_name", "tenure", "aum", "best_return"]
    assert "110022" in set(df["fund_code"]) and df["aum"].dtype == "float64"


def test_announcements_merged_and_categorized(patch_ak):
    df = akshare_fund.fetch_announcements("110022")
    assert list(df.columns) == ["title", "date", "report_id", "category"]
    assert set(df["category"]) == {"定期报告", "人事公告"}
    assert list(df["date"]) == sorted(df["date"], reverse=True) and len(df) <= 100


def test_announcements_keep_other_when_one_fails(patch_ak, monkeypatch):
    monkeypatch.setattr(akshare, "fund_announcement_personnel_em", _raise(ConnectionError()))
    df = akshare_fund.fetch_announcements("110022")
    assert set(df["category"]) == {"定期报告"}


def test_announcements_both_fail_raises_and_both_empty_is_empty(patch_ak, monkeypatch):
    monkeypatch.setattr(akshare, "fund_announcement_personnel_em", _raise(ConnectionError()))
    monkeypatch.setattr(akshare, "fund_announcement_report_em", _raise(TimeoutError()))
    with pytest.raises(ConnectionError):
        akshare_fund.fetch_announcements("110022")
    monkeypatch.setattr(akshare, "fund_announcement_personnel_em", lambda symbol: pd.DataFrame())
    monkeypatch.setattr(akshare, "fund_announcement_report_em", lambda symbol: pd.DataFrame())
    df = akshare_fund.fetch_announcements("110022")
    assert df.empty and list(df.columns) == ["title", "date", "report_id", "category"]


def test_estimates_match_columns_by_suffix(patch_ak):
    df = akshare_fund.fetch_estimates()
    assert {"code", "estimate", "estimate_pct", "as_of"} <= set(df.columns)
    assert df["as_of"].iloc[0].count("-") == 2
    assert df["estimate_pct"].dtype == "float64" and df["estimate"].notna().any()
    assert df["code"].iloc[0] == "000008"
