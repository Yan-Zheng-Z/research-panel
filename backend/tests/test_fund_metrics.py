from datetime import date, timedelta

import numpy as np
import pytest

from panel.funds import metrics as m


def S(pairs):
    return [{"date": d, "value": v} for d, v in pairs]


def test_drawdown_recovery_days():
    s = S([("2024-01-01", 1.0), ("2024-01-02", 2.0), ("2024-01-05", 1.0),
           ("2024-01-10", 1.5), ("2024-01-20", 2.0), ("2024-01-21", 2.5)])
    r = m.drawdown_recovery(s)
    assert r["max_dd"] == pytest.approx(-0.5)
    assert r["peak_date"] == "2024-01-02"
    assert r["trough_date"] == "2024-01-05"
    assert r["recover_date"] == "2024-01-20"
    assert r["recover_days"] == 15  # trough -> recovery, calendar days


def test_drawdown_not_recovered():
    s = S([("2024-01-03", 1.8), ("2024-01-01", 2.0), ("2024-01-02", None), ("2024-01-05", 1.0)])
    r = m.drawdown_recovery(s)
    assert r["max_dd"] == pytest.approx(-0.5)
    assert r["peak_date"] == "2024-01-01"
    assert r["trough_date"] == "2024-01-05"
    assert r["recover_date"] is None and r["recover_days"] is None


def test_annualized():
    end = date(2026, 1, 1)
    s = S([(date(2023, 1, 1), 1.0), (date(2024, 6, 1), 1.2), (end, 1.331)])
    # 3 calendar years (1096 days incl. leap day) growth 1.331 -> ~10 %/yr
    assert m.annualized(s, years=3) == pytest.approx(1.331 ** (365 / 1096) - 1)
    assert m.annualized(S([(date(2025, 6, 1), 1.0), (end, 1.1)]), years=3) is None
    assert m.annualized([], years=3) is None


def test_yearly_excess():
    f = S([("2022-12-30", 1.0), ("2023-12-29", 1.2), ("2024-12-31", 1.2 * 0.9)])
    b = S([("2022-12-30", 100), ("2023-12-29", 110), ("2024-12-31", 121)])
    out = m.yearly_excess(f, b)
    assert [o["year"] for o in out] == [2023, 2024]
    assert out[0]["fund"] == pytest.approx(0.2)
    assert out[0]["bench"] == pytest.approx(0.1)
    assert out[0]["excess"] == pytest.approx(0.1)
    assert out[1]["fund"] == pytest.approx(-0.1)
    assert out[1]["bench"] == pytest.approx(0.1)
    assert out[1]["excess"] == pytest.approx(-0.2)


def _weekly_dates(n, start=date(2023, 1, 6)):  # Fridays
    return [start + timedelta(weeks=i) for i in range(n)]


def _price(rets):
    p, out = 100.0, []
    for r in rets:
        p *= 1 + r
        out.append(p)
    return out


def test_style_exposure_recovers_known_betas():
    rng = np.random.default_rng(7)
    n = 120
    ra = rng.normal(0.002, 0.02, n)
    rb = rng.normal(0.001, 0.03, n)
    rf = 0.6 * ra + 0.3 * rb + 0.001 + rng.normal(0, 0.002, n)
    ds = _weekly_dates(n + 1)

    def mk(rets):
        return S(zip(ds, [100.0] + _price(rets)))

    res = m.style_exposure(mk(rf), {"A": mk(ra), "B": mk(rb)})
    assert res["weeks"] == n
    assert abs(res["betas"]["A"] - 0.6) < 0.05
    assert abs(res["betas"]["B"] - 0.3) < 0.05
    assert abs(res["alpha_ann"] - 0.001 * 52) < 0.05
    assert res["r2"] > 0.9


def test_style_exposure_needs_26_weeks():
    rng = np.random.default_rng(1)
    ds = _weekly_dates(26)  # 25 returns
    idx = S(zip(ds, _price(rng.normal(0, 0.02, 26))))
    fund = S(zip(ds, _price(rng.normal(0, 0.02, 26))))
    assert m.style_exposure(fund, {"A": idx}) is None


def test_crash_periods_threshold():
    b = S([("2024-01-01", 100), ("2024-01-02", 120), ("2024-01-03", 100), ("2024-01-04", 90),
           ("2024-01-05", 110), ("2024-01-06", 121),           # -25 % then recovered
           ("2024-01-07", 115), ("2024-01-08", 112),            # -7.4 % : below threshold
           ("2024-01-09", 122),
           ("2024-01-10", 110), ("2024-01-11", 100)])           # -18 %, not recovered
    out = m.crash_periods(b, threshold=0.10, years=5)
    assert out == [
        {"start": "2024-01-02", "trough": "2024-01-04", "end": "2024-01-06"},
        {"start": "2024-01-09", "trough": "2024-01-11", "end": None},
    ]
    f = S([("2024-01-02", 10), ("2024-01-04", 9), ("2024-01-06", 11),
           ("2024-01-09", 11), ("2024-01-11", 12.1)])
    perf = m.period_performance(f, out, benchmark=b)
    assert perf[0]["fund_ret"] == pytest.approx(-0.1)
    assert perf[0]["bench_ret"] == pytest.approx(90 / 120 - 1)
    assert perf[1]["fund_ret"] == pytest.approx(0.1)
    assert perf[1]["bench_ret"] == pytest.approx(100 / 122 - 1)


def _daily(n, f_ret, b_ret, start=date(2024, 1, 1)):
    fs, bs, pf, pb = [], [], 1.0, 1.0
    for i in range(n):
        d = start + timedelta(days=i)
        pf *= 1 + f_ret(i)
        pb *= 1 + b_ret(i)
        fs.append({"date": d.isoformat(), "value": pf})
        bs.append({"date": d.isoformat(), "value": pb})
    return fs, bs


def test_excess_by_scale_needs_three_segments():
    # excess per day: 0.001 in first 30 days, 0.002 next 30, 0.003 last 30
    fs, bs = _daily(90, lambda i: 0.0, lambda i: 0.0)
    pf = 1.0
    for i, r in enumerate(fs):
        pf *= 1 + 0.001 * (i // 30 + 1)
        r["value"] = pf
    sc = [{"date": "2024-01-01", "scale_yi": 1}, {"date": "2024-01-31", "scale_yi": 5},
          {"date": "2024-03-01", "scale_yi": 20}]
    out = m.excess_by_scale(fs, bs, sc)
    assert [o["excess_ann"] for o in out] == pytest.approx([0.001 * 250, 0.002 * 250, 0.003 * 250], rel=0.02)
    assert len({o["segment"] for o in out}) == 3
    # only two distinct scale values -> not enough
    assert m.excess_by_scale(fs, bs, sc[:2]) is None
    assert m.excess_by_scale(fs, bs, []) is None


def test_holding_overlap():
    a = [{"code": "600519", "weight": 10.0}, {"code": "000001", "weight": 5.0}, {"code": "300750", "weight": 3.0}]
    b = [{"code": "600519", "weight": 6.0}, {"code": "000001", "weight": 8.0}, {"code": "000858", "weight": 4.0}]
    assert m.holding_overlap(a, b) == pytest.approx(11.0)
    assert m.holding_overlap(a, []) == 0.0


def test_style_exposure_ignores_returns_across_gaps():
    rng = np.random.default_rng(3)
    n = 30
    ds = _weekly_dates(n)
    idx = S(zip(ds, _price(rng.normal(0, 0.02, n))))
    fund_all = list(zip(ds, _price(rng.normal(0, 0.02, n))))
    fund = S(fund_all[:10] + fund_all[13:])  # three weeks missing: 27 common weeks
    # 26 pairs, but the one spanning the gap is a 4-week return, not a weekly one -> 25 < 26
    assert m.style_exposure(fund, {"A": idx}) is None
    full = m.style_exposure(S(fund_all), {"A": idx})
    assert full is not None and full["weeks"] == n - 1


def test_flat_series_has_zero_drawdown():
    r = m.drawdown_recovery(S([("2024-01-01", 1.0), ("2024-01-02", 1.0), ("2024-01-03", 1.0)]))
    assert r["max_dd"] == 0.0
    assert r["recover_date"] is None and r["recover_days"] is None


def test_holding_overlap_dedupes_codes():
    a = [{"code": "X", "weight": 5.0}, {"code": "X", "weight": 5.0}, {"code": "Y", "weight": 3.0}]
    b = [{"code": "X", "weight": 10.0}, {"code": "Y", "weight": None}]
    assert m.holding_overlap(a, b) == pytest.approx(5.0)
    assert m.holding_overlap([], b) == 0


def test_dates_normalised_to_date():
    from datetime import datetime

    import pandas as pd

    assert type(m._d(datetime(2024, 1, 2, 15, 0))) is date
    assert type(m._d(pd.Timestamp("2024-01-02"))) is date
    assert m._d("2024-01-02 00:00:00") == date(2024, 1, 2)
    mixed = [{"date": date(2024, 1, 1), "value": 2.0}, {"date": datetime(2024, 1, 2, 15), "value": 1.0},
             {"date": pd.Timestamp("2024-01-03"), "value": 2.0}]
    r = m.drawdown_recovery(mixed)
    assert r["max_dd"] == pytest.approx(-0.5) and r["recover_date"] == "2024-01-03"


def test_metric_edge_cases():
    assert m.drawdown_recovery(S([("2024-01-01", 1.0)]))["max_dd"] is None
    assert m.annualized(S([(date(2023, 1, 1), 0.0), (date(2026, 1, 1), 1.0)]), years=3) is None
    assert m.crash_periods([]) == []
    assert m.yearly_excess([], []) == []
    assert m.style_exposure([], {"A": []}) is None
    assert m.period_performance(S([("2024-01-05", 1.0)]), [{"start": "2024-01-01", "trough": "2024-01-03"}]) == [
        {"start": "2024-01-01", "trough": "2024-01-03", "fund_ret": None, "bench_ret": None}
    ]
