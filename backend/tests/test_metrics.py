from datetime import date
from pathlib import Path

import akshare
import pandas as pd
import pytest

from panel.archive import metrics
from panel.data import akshare_stock

FX = Path(__file__).parent / "fixtures" / "akshare"


def test_max_drawdown():
    assert metrics.max_drawdown([1, 1.2, 0.9, 1.1]) == pytest.approx(-0.25)


def test_drawdown_too_short():
    assert metrics.max_drawdown([1]) is None


def test_drawdown_skips_none():
    assert metrics.max_drawdown([1, None, 0.5]) == pytest.approx(-0.5)


def test_volatility_flat_is_zero():
    assert metrics.annual_volatility([1.0] * 30) == 0


def test_volatility_too_short():
    assert metrics.annual_volatility([1.0, 1.1]) is None


def test_sharpe_needs_20_points():
    assert metrics.sharpe([1 + i / 100 for i in range(10)]) is None


def test_sharpe_value():
    values = [1.0]
    for i in range(40):
        values.append(values[-1] * (1.01 if i % 2 else 0.995))
    s = metrics.sharpe(values)
    rets = pd.Series(values).pct_change().dropna()
    expected = (rets.mean() * 250 - 0.015) / (rets.std() * 250**0.5)
    assert s == pytest.approx(expected)


def test_sharpe_flat_is_none():
    assert metrics.sharpe([1.0] * 30) is None


def test_macd_known_values():
    rows = [{"date": f"d{i}", "close": c} for i, c in enumerate([10, 11, 12, 11, 13])]
    out = metrics.macd(rows)
    assert len(out) == len(rows)
    assert out[0]["dif"] == 0 and out[0]["dea"] == 0 and out[0]["macd"] == 0
    # 手算：EMA12_1 = 10 + 2/13*(11-10) = 10.153846；EMA26_1 = 10 + 2/27*1 = 10.074074
    assert out[1]["dif"] == pytest.approx(0.0798, abs=1e-4)


def test_macd_skips_missing_close():
    rows = [{"close": 10}, {"close": None}, {"close": 11}]
    out = metrics.macd(rows)
    assert out[1]["dif"] is None and out[1]["dea"] is None and out[1]["macd"] is None
    assert out[2]["dif"] is not None


def test_macd_short_series():
    rows = [{"close": 10}, {"close": 10.5}, {"close": 11}]
    out = metrics.macd(rows)
    assert len(out) == 3
    assert out[0]["dif"] == 0
    assert out[-1]["dif"] is not None and out[-1]["dea"] is not None


def test_resample_week():
    days = [
        {"date": "2026-10-26", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 10, "amount": 100},
        {"date": "2026-10-30", "open": 1.5, "high": 3, "low": 1, "close": 2, "volume": 5, "amount": 50},
    ]
    assert metrics.resample(days, "week") == [
        {"date": "2026-10-30", "open": 1, "high": 3, "low": 0.5, "close": 2, "volume": 15, "amount": 150}
    ]


def test_resample_month_tolerates_missing_volume():
    days = [
        {"date": "2026-09-30", "open": 1, "high": 1, "low": 1, "close": 1, "volume": None, "amount": None},
        {"date": "2026-10-08", "open": 2, "high": 2, "low": 2, "close": 2, "volume": None, "amount": 7},
        {"date": "2026-10-09", "open": 3, "high": 4, "low": 1.5, "close": 3, "volume": None, "amount": None},
    ]
    out = metrics.resample(days, "month")
    assert [r["date"] for r in out] == ["2026-09-30", "2026-10-09"]
    assert out[1] == {"date": "2026-10-09", "open": 2, "high": 4, "low": 1.5, "close": 3,
                      "volume": None, "amount": 7}


def test_resample_day_is_identity():
    days = [{"date": "2026-10-26", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 10, "amount": 100}]
    assert metrics.resample(days, "day") == days


def test_returns_missing_start_is_none():
    s = [{"date": "2026-10-01", "value": 1.0}, {"date": "2026-10-30", "value": 1.1}]
    r = metrics.returns(s, date(2026, 10, 30))
    assert r["1m"] == pytest.approx(0.1) and r["1y"] is None
    assert r["since_inception"] == pytest.approx(0.1)


def test_returns_start_within_7_days_only():
    # 1m target 2026-09-30; first observation on/after it is 10-08 (8 days) -> None
    s = [{"date": "2026-09-01", "value": 1.0}, {"date": "2026-10-08", "value": 1.2},
         {"date": "2026-10-30", "value": 1.5}]
    r = metrics.returns(s, date(2026, 10, 30))
    assert r["1m"] is None
    assert r["3m"] is None  # target 07-30, first obs 09-01 is > 7 days later
    assert r["since_inception"] == pytest.approx(0.5)


def test_returns_month_end_clamped():
    s = [{"date": "2026-02-28", "value": 2.0}, {"date": "2026-03-31", "value": 3.0}]
    r = metrics.returns(s, date(2026, 3, 31))
    assert r["1m"] == pytest.approx(0.5)


def test_returns_empty():
    r = metrics.returns([], date(2026, 10, 30))
    assert r == {"1m": None, "3m": None, "1y": None, "3y": None, "since_inception": None}


def test_etf_premium():
    p = metrics.etf_premium([{"date": "2026-10-29", "close": 4.11}], [{"date": "2026-10-29", "unit": 4.10}])
    assert p["premium_pct"] == pytest.approx(0.2439, abs=1e-3)
    assert p["date"] == "2026-10-29" and p["close"] == 4.11 and p["nav"] == 4.10


def test_etf_premium_uses_latest_common_date():
    kline = [{"date": "2026-10-28", "close": 4.0}, {"date": "2026-10-30", "close": 4.2}]
    nav = [{"date": "2026-10-28", "unit": 4.0}, {"date": "2026-10-29", "unit": 4.1}]
    p = metrics.etf_premium(kline, nav)
    assert p["date"] == "2026-10-28" and p["premium_pct"] == pytest.approx(0)


def test_etf_premium_none_without_overlap():
    assert metrics.etf_premium([{"date": "2026-10-28", "close": 4.0}], []) is None


@pytest.fixture
def fin_rows(monkeypatch):
    monkeypatch.setattr(
        akshare,
        "stock_financial_abstract",
        lambda **kw: pd.read_csv(FX / "stock_financials.csv", dtype=str),
    )
    df = akshare_stock.fetch_financials("600519")
    return df.to_dict(orient="records")


def test_financial_summary_annual_only(fin_rows):
    s = metrics.financial_summary(fin_rows)
    years = [a["year"] for a in s["annual"]]
    assert years == sorted(years) and 0 < len(years) <= 5
    assert all(isinstance(y, int) for y in years)
    periods = {r["period"] for r in fin_rows if r["category"] == "常用指标"}
    assert {f"{y}-12-31" for y in years} <= periods
    a2025 = next(a for a in s["annual"] if a["year"] == 2025)
    assert a2025["revenue"] == pytest.approx(172054171890.91)
    assert a2025["net_profit"] == pytest.approx(82320067101.68)
    latest = s["latest"]
    assert latest["period"] == max(periods)
    assert latest["roe"] is not None and latest["gross_margin"] is not None
    assert latest["debt_ratio"] is not None


def test_financial_summary_limits_years():
    rows = [
        {"category": "常用指标", "indicator": "营业总收入", "period": f"{y}-12-31", "value": float(y)}
        for y in range(2015, 2026)
    ] + [
        {"category": "常用指标", "indicator": "营业总收入", "period": "2026-06-30", "value": 1.0},
        {"category": "盈利能力", "indicator": "营业总收入", "period": "2026-12-31", "value": 9.0},
    ]
    s = metrics.financial_summary(rows, years=5)
    assert [a["year"] for a in s["annual"]] == [2021, 2022, 2023, 2024, 2025]
    assert s["annual"][0] == {"year": 2021, "revenue": 2021.0, "net_profit": None}
    assert s["latest"]["period"] == "2026-06-30" and s["latest"]["roe"] is None


def test_financial_summary_empty():
    assert metrics.financial_summary([]) == {"annual": [], "latest": None}
