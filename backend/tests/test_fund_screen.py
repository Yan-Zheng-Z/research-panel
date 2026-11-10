import pandas as pd
import pytest

from panel import clock
from panel.data import akshare_fund, source
from panel.errors import ApiError
from panel.funds import screen, universe
from panel.monitor import repo


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(source, "MIN_INTERVAL_S", 0)
    universe._state.clear()
    screen._universe_ok.clear()
    universe._failed.clear()
    screen._market.clear()


def _seed(ctx, rows):
    ctx.ensure_connection()
    with ctx.lock:
        repo.upsert_fund_stats(ctx.conn, rows)


def _stat(code, ret_1y, **kw):
    return {"code": code, "name": f"基金{code}", "fund_type": "混合型", "ret_1y": ret_1y, **kw}


def _set_detail(ctx, code, dd=10.0, sharpe=1.0, ann=8.0):
    with ctx.lock:
        repo.update_fund_detail(ctx.conn, code, dd, sharpe, ann)


def test_screen_basic_fields_only(ctx, monkeypatch):
    monkeypatch.setattr(universe, "start_refresh", lambda *a, **k: pytest.fail("不应启动详算"))
    _seed(ctx, [_stat("000001", 30.0), _stat("000002", 10.0), _stat("000003", 50.0)])
    res = screen.screen(ctx, {"ret_1y_min": 20})
    assert [r["code"] for r in res["rows"]] == ["000003", "000001"]
    assert res["needs_detail"] is False and res["pending"] == []


def test_screen_detail_fields_trigger_refresh(ctx, monkeypatch):
    started = []
    monkeypatch.setattr(universe, "start_refresh", lambda c, codes: started.append(list(codes)) or True)
    _seed(ctx, [_stat("000001", 30.0), _stat("000002", 20.0), _stat("000003", 10.0)])
    _set_detail(ctx, "000001", dd=5.0)
    res = screen.screen(ctx, {"max_dd_max": 8, "ret_1y_min": 15})
    assert res["needs_detail"] is True
    assert res["pending"] == ["000002"]  # 000003 fails the basic criteria; 000001 is fresh
    assert started == [["000002"]]
    assert [r["code"] for r in res["rows"]] == ["000001"]


def _scheme_setup(ctx, monkeypatch):
    monkeypatch.setattr(universe, "start_refresh", lambda *a, **k: True)
    _seed(ctx, [_stat("000001", 30.0), _stat("000002", 20.0), _stat("000003", 5.0)])
    with ctx.lock:
        return repo.save_scheme(ctx.conn, "高收益", {"ret_1y_min": 15})


def test_scheme_rerun_reports_added_removed(ctx, monkeypatch):
    sid = _scheme_setup(ctx, monkeypatch)
    first = screen.run_scheme(ctx, sid)
    assert first["ok"] and first["codes"] == ["000001", "000002"] and first["added"] == []
    _seed(ctx, [_stat("000003", 40.0), _stat("000002", 1.0)])
    second = screen.run_scheme(ctx, sid)
    assert second["ok"] and second["added"] == ["000003"] and second["removed"] == ["000002"]
    with ctx.lock:
        assert repo.get_scheme(ctx.conn, sid)["last_codes"] == second["codes"]


def test_scheme_rerun_failure_sends_no_dropout_alert(ctx, monkeypatch):
    sid = _scheme_setup(ctx, monkeypatch)
    screen.run_scheme(ctx, sid)
    with ctx.lock:
        before = repo.get_scheme(ctx.conn, sid)
        ctx.conn.execute("DELETE FROM fund_stats")
        ctx.conn.commit()
    res = screen.run_scheme(ctx, sid)  # empty stats
    assert res == {"codes": [], "added": [], "removed": [], "ok": False}
    _seed(ctx, [_stat("000001", 30.0)])
    screen._universe_ok[ctx.workspace_id] = False  # last universe refresh failed entirely
    assert screen.run_scheme(ctx, sid)["ok"] is False
    with ctx.lock:
        after = repo.get_scheme(ctx.conn, sid)
    assert after["last_codes"] == before["last_codes"] and after["last_run_at"] == before["last_run_at"]
    # pending details also block the comparison
    screen._universe_ok[ctx.workspace_id] = True
    with ctx.lock:
        detail_sid = repo.save_scheme(ctx.conn, "低回撤", {"max_dd_max": 5})
    assert screen.run_scheme(ctx, detail_sid)["ok"] is False
    with ctx.lock:
        assert repo.get_scheme(ctx.conn, detail_sid)["last_codes"] is None


def _nav(values, start="2025-01-01"):
    dates = pd.date_range(start, periods=len(values)).strftime("%Y-%m-%d")
    return pd.DataFrame({"date": dates, "unit": values, "acc": values, "daily_pct": 0.0})


def test_compare_metrics_and_overlap(ctx, monkeypatch):
    navs = {"000001": _nav([1.0, 1.2, 0.9, 1.3] * 10),
            "000002": _nav([2.0, 2.1, 2.2, 2.0] * 10, start="2025-01-03"),
            "000003": None}
    hold = {"000001": [("600519", 10.0), ("000858", 5.0)], "000002": [("600519", 6.0)]}

    def fake_nav(code, settings, etf):
        if navs[code] is None:
            raise RuntimeError("down")
        return navs[code]

    def fake_hold(code, today):
        if code not in hold:
            raise RuntimeError("slow")
        return pd.DataFrame([{"stock_code": c, "stock_name": c, "weight_pct": w, "shares": 1,
                              "market_value": 1, "quarter": "q"} for c, w in hold[code]])

    monkeypatch.setattr(universe, "_fetch_nav", fake_nav)
    monkeypatch.setattr(akshare_fund, "fetch_holdings", fake_hold)
    res = screen.compare(ctx, ["000001", "000002", "000003"])
    m = {r["code"]: r for r in res["metrics"]}
    assert m["000001"]["max_dd"] == pytest.approx(30.769, abs=0.01) and m["000001"]["recover_days"] is not None
    assert m["000003"]["error"] == "净值暂缺"
    assert set(res["curves"]) == {"000001", "000002"}
    assert res["curves"]["000001"][0] == {"date": "2025-01-03", "value": 1.0}
    assert res["curves"]["000002"][0]["value"] == 1.0
    mat = res["overlap"]["matrix"]
    assert mat[0][1] == pytest.approx(6.0) and mat[1][0] == pytest.approx(6.0)
    assert mat[0][2] is None and mat[2][0] is None


def test_compare_rejects_more_than_six(ctx):
    with pytest.raises(ApiError) as e:
        screen.compare(ctx, [f"00000{i}" for i in range(7)])
    assert e.value.status == 422 and e.value.message == "最多对比 6 只"


def test_compare_bounds_slow_holdings_fetch(ctx, monkeypatch):
    import time
    monkeypatch.setattr(screen, "FETCH_TIMEOUT", 0.2)
    monkeypatch.setattr(universe, "_fetch_nav", lambda code, s, etf: _nav([1.0, 1.1, 1.2] * 10))
    monkeypatch.setattr(akshare_fund, "fetch_holdings", lambda code, today: time.sleep(1.5))
    t0 = time.monotonic()
    res = screen.compare(ctx, ["000001", "000002"])
    assert time.monotonic() - t0 < 1.0
    assert res["overlap"]["matrix"] == [[None, None], [None, None]]
    assert all(m["error"] is None for m in res["metrics"])


def test_compare_overall_budget(ctx, monkeypatch):
    monkeypatch.setattr(screen, "COMPARE_BUDGET", 0.0)
    monkeypatch.setattr(universe, "_fetch_nav", lambda *a: pytest.fail("预算用尽后不应再取"))
    res = screen.compare(ctx, ["000001"])
    assert res["metrics"][0]["error"] == "净值暂缺"


def test_failed_detail_not_pending_for_seven_days(ctx, monkeypatch):
    started = []
    monkeypatch.setattr(universe, "start_refresh", lambda c, codes: started.append(list(codes)) or True)
    _seed(ctx, [_stat("000001", 30.0), _stat("000002", 20.0)])
    universe._failed[ctx.workspace_id] = {"000001": clock.stamp()}
    res = screen.screen(ctx, {"max_dd_max": 8})
    assert res["pending"] == ["000002"] and res["rows"] == []
    universe._failed[ctx.workspace_id] = {
        "000001": (clock.now_cn() - universe.timedelta(days=8)).isoformat(timespec="seconds")}
    assert screen.screen(ctx, {"max_dd_max": 8})["pending"] == ["000001", "000002"]


def test_failed_detail_lets_scheme_diff(ctx, monkeypatch):
    monkeypatch.setattr(universe, "start_refresh", lambda *a, **k: True)
    _seed(ctx, [_stat("000001", 30.0), _stat("000002", 20.0)])
    _set_detail(ctx, "000001")
    universe._failed[ctx.workspace_id] = {"000002": clock.stamp()}
    with ctx.lock:
        sid = repo.save_scheme(ctx.conn, "回撤", {"max_dd_max": 20})
    res = screen.run_scheme(ctx, sid)
    assert res["ok"] and res["codes"] == ["000001"]


def test_refresh_detail_failure_is_remembered(ctx, monkeypatch):
    _seed(ctx, [_stat("000001", 30.0)])
    monkeypatch.setattr(universe, "_fetch_nav", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    universe.refresh_details(ctx, ["000001"])
    assert universe.recent_failures(ctx) == {"000001"}


def test_scheme_diff_not_capped_at_result_limit(ctx, monkeypatch):
    monkeypatch.setattr(screen, "RESULT_LIMIT", 1)
    sid = _scheme_setup(ctx, monkeypatch)
    assert screen.run_scheme(ctx, sid)["codes"] == ["000001", "000002"]


def test_refresh_market_ok_only_if_open_rank_ok(ctx, monkeypatch):
    for sources, expected in (({"open_rank": "ok", "scale": "x"}, True), ({"open_rank": "x", "scale": "ok"}, False)):
        monkeypatch.setattr(universe, "refresh_universe", lambda c, s=sources: {"count": 1, "sources": s})
        screen.refresh_market(ctx)
        assert screen.universe_failed(ctx) is (not expected)


def test_rerun_after_criteria_edit_has_no_diff(ctx, monkeypatch):
    sid = _scheme_setup(ctx, monkeypatch)
    assert screen.run_scheme(ctx, sid)["codes"] == ["000001", "000002"]
    with ctx.lock:
        repo.save_scheme(ctx.conn, "高收益", {"ret_1y_min": 25})  # user edits the criteria
    res = screen.run_scheme(ctx, sid)
    assert res["ok"] and res["codes"] == ["000001"]
    assert res["added"] == [] and res["removed"] == []  # a fresh baseline, not a false alert
    with ctx.lock:
        assert repo.get_scheme(ctx.conn, sid)["last_codes"] == ["000001"]


def test_screen_reports_data_updated_at_and_staleness(ctx, monkeypatch, cn_clock):
    from datetime import datetime

    cn_clock.now = datetime(2026, 11, 10, 10, 0, 0)
    res = screen.screen(ctx, {})
    assert res["data_updated_at"] is None and res["data_stale"] is False
    _seed(ctx, [_stat("000001", 30.0)])
    cn_clock.now = datetime(2026, 11, 10, 20, 0, 0)
    res = screen.screen(ctx, {})
    assert res["data_updated_at"] == "2026-11-10T10:00:00" and res["data_stale"] is False
    cn_clock.now = datetime(2026, 11, 11, 10, 0, 1)  # older than one day
    assert screen.screen(ctx, {})["data_stale"] is True
