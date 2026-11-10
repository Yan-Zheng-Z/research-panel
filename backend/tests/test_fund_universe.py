import threading
from datetime import timedelta

import pandas as pd
import pytest

from panel import clock
from panel.data import akshare_fund, source
from panel.data import fund_universe_sources as src
from panel.funds import universe
from panel.monitor import repo


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(source, "MIN_INTERVAL_S", 0)
    monkeypatch.setattr(source, "time", type("T", (), {"sleep": staticmethod(lambda s: None),
                                                       "monotonic": staticmethod(lambda: 0.0)}))
    universe._state.clear()


def _rank(*codes):
    return pd.DataFrame(
        [{"code": c, "name": f"基金{c}", "date": "2026-11-09", "nav": 1.0, "ret_1w": 1.0, "ret_1m": 2.0,
          "ret_3m": 3.0, "ret_6m": 4.0, "ret_1y": 5.0, "ret_3y": 6.0} for c in codes]
    )


def _scale():
    return pd.DataFrame(
        [{"code": "000001", "name": "规模名", "nav": 1.0, "shares": 1e9, "scale_yi": 10.0,
          "inception": "2015-01-01", "managers": "甲,乙"},
         {"code": "000003", "name": "只在规模表", "nav": 1.0, "shares": 2e9, "scale_yi": 20.0,
          "inception": "2020-01-01", "managers": "丙"}]
    )


def _tenure():
    return pd.DataFrame(
        [{"name": "甲", "fund_code": "000001", "tenure_days": 730.0},
         {"name": "乙", "fund_code": "000001", "tenure_days": 3650.0}]
    )


def _patch_sources(monkeypatch, **overrides):
    fns = {"fetch_open_rank": lambda: _rank("000001", "000002"),
           "fetch_exchange_rank": lambda: _rank("510300"),
           "fetch_scale": _scale, "fetch_manager_tenure": _tenure}
    fns.update(overrides)
    for name, fn in fns.items():
        monkeypatch.setattr(src, name, fn)


def _rows(ctx):
    with ctx.lock:
        return {r["code"]: r for r in repo.query_fund_stats(ctx.conn, {}, 1000)}


def test_universe_merges_sources(ctx, monkeypatch):
    ctx.ensure_connection()
    with ctx.lock:
        ctx.conn.execute("INSERT INTO fund_types (code, fund_type) VALUES ('000001', '混合型')")
        ctx.conn.commit()
    _patch_sources(monkeypatch)
    result = universe.refresh_universe(ctx)
    assert result["count"] == 4
    assert set(result["sources"].values()) == {"ok"}
    rows = _rows(ctx)
    assert rows["000001"]["fund_type"] == "混合型"
    assert rows["000001"]["scale_yi"] == 10.0
    assert rows["000001"]["inception"] == "2015-01-01"
    assert rows["000001"]["managers"] == "甲,乙"
    assert rows["000001"]["tenure_years"] == pytest.approx(10.0)  # longest of the managers
    assert rows["000001"]["ret_1y"] == 5.0
    assert rows["000001"]["name"] == "基金000001"
    assert rows["510300"]["ret_3y"] == 6.0
    assert rows["000003"]["name"] == "只在规模表"
    assert rows["000002"]["scale_yi"] is None


def test_universe_one_source_failing_keeps_others(ctx, monkeypatch):
    ctx.ensure_connection()

    def boom():
        raise RuntimeError("down")

    _patch_sources(monkeypatch, fetch_scale=boom)
    result = universe.refresh_universe(ctx)
    assert result["sources"]["scale"] != "ok"
    assert result["sources"]["open_rank"] == "ok"
    rows = _rows(ctx)
    assert rows["000001"]["ret_1y"] == 5.0
    assert rows["000001"]["scale_yi"] is None
    assert rows["000001"]["tenure_years"] == pytest.approx(10.0)


def _nav(years=4, step=1.0004, start=1.0):
    end = clock.today_cn()
    days = int(years * 365)
    rows, v = [], start
    for i in range(days, -1, -1):
        rows.append({"date": (end - timedelta(days=i)).isoformat(), "unit": v, "acc": v, "daily_pct": 0.0})
        v *= step * (1 + 0.001 * (-1) ** i)
    return pd.DataFrame(rows)


def _seed(ctx, *codes):
    ctx.ensure_connection()
    with ctx.lock:
        repo.upsert_fund_stats(ctx.conn, [{"code": c, "name": c, "fund_type": "混合型"} for c in codes])


def test_detail_refresh_caps_candidates_and_survives_failures(ctx, monkeypatch):
    codes = [f"{i:06d}" for i in range(1, 251)]
    _seed(ctx, *codes)
    calls = []

    def nav(code):
        calls.append(code)
        if code == "000002":
            raise RuntimeError("no nav")
        return _nav()

    monkeypatch.setattr(akshare_fund, "fetch_fund_nav", nav)
    seen = []
    result = universe.refresh_details(ctx, codes, progress=lambda d, t: seen.append((d, t)))
    assert result["total"] == 200
    assert len(calls) == 200 and calls[0] == "000001" and calls[-1] == "000200"
    assert result["failed"] == 1
    assert seen[-1] == (200, 200)
    rows = _rows(ctx)
    assert rows["000001"]["detail_at"] is not None
    assert rows["000001"]["max_dd"] < 1.0
    assert rows["000001"]["ann_ret_3y"] == pytest.approx(((1.0004) ** 365 - 1) * 100, rel=0.01)
    assert rows["000001"]["sharpe"] is not None
    assert rows["000002"]["detail_at"] is None
    assert rows["000201"]["detail_at"] is None


def test_detail_drawdown_is_positive_percent(ctx, monkeypatch):
    _seed(ctx, "000001")
    df = _nav(years=4)
    df.loc[len(df) // 2:, ["unit", "acc"]] *= 0.75  # one 25 % drop
    monkeypatch.setattr(akshare_fund, "fetch_fund_nav", lambda c: df)
    universe.refresh_details(ctx, ["000001"])
    assert _rows(ctx)["000001"]["max_dd"] == pytest.approx(25.0, abs=1.0)


def test_detail_skips_recent(ctx, monkeypatch):
    _seed(ctx, "000001", "000002")
    calls = []
    monkeypatch.setattr(akshare_fund, "fetch_fund_nav", lambda c: calls.append(c) or _nav())
    universe.refresh_details(ctx, ["000001"])
    assert calls == ["000001"]
    with ctx.lock:  # make 000001 older than 7 days
        old = (clock.now_cn() - timedelta(days=8)).isoformat(timespec="seconds")
        ctx.conn.execute("UPDATE fund_stats SET detail_at=? WHERE code='000001'", (old,))
        ctx.conn.commit()
    calls.clear()
    universe.refresh_details(ctx, ["000002"])
    calls.clear()
    result = universe.refresh_details(ctx, ["000002", "000001"])
    assert calls == ["000001"]  # 000002 was just computed, 000001 is older than 7 days
    assert result["skipped"] == 1


def test_etf_uses_etf_source(ctx, monkeypatch):
    _seed(ctx, "510300", "000001")
    with ctx.lock:
        ctx.conn.execute("UPDATE fund_stats SET is_exchange=1 WHERE code='510300'")
        ctx.conn.commit()
    used = []
    monkeypatch.setattr(akshare_fund, "fetch_etf_nav", lambda c: used.append(("etf", c)) or _nav())
    monkeypatch.setattr(akshare_fund, "fetch_fund_nav", lambda c: used.append(("open", c)) or _nav())
    universe.refresh_details(ctx, ["510300", "000001"])
    assert used == [("etf", "510300"), ("open", "000001")]


def test_refresh_single_flight_and_status(ctx, monkeypatch):
    _seed(ctx, "000001", "000002")
    gate, entered = threading.Event(), threading.Event()

    def nav(code):
        entered.set()
        gate.wait(5)
        return _nav()

    monkeypatch.setattr(akshare_fund, "fetch_fund_nav", nav)
    assert universe.refresh_status(ctx)["state"] == "idle"
    assert universe.start_refresh(ctx, ["000001", "000002"]) is True
    assert entered.wait(5)
    status = universe.refresh_status(ctx)
    assert status["state"] == "running" and status["total"] == 2 and status["started_at"]
    assert universe.start_refresh(ctx, ["000001"]) is False
    gate.set()
    with universe._state_lock:
        thread = universe._state[ctx.workspace_id]["thread"]
    thread.join(10)
    status = universe.refresh_status(ctx)
    assert status["state"] == "done" and status["done"] == 2 and status["failed"] == 0
    assert "thread" not in status
    assert universe.start_refresh(ctx, ["000001"]) is True  # a finished run can be restarted


def test_failed_source_never_erases_stored_data(ctx, monkeypatch):
    ctx.ensure_connection()
    _patch_sources(monkeypatch)
    universe.refresh_universe(ctx)

    def boom():
        raise RuntimeError("down")

    _patch_sources(monkeypatch, fetch_scale=boom, fetch_open_rank=boom, fetch_exchange_rank=boom)
    result = universe.refresh_universe(ctx)
    assert result["sources"]["scale"] != "ok" and result["sources"]["open_rank"] != "ok"
    rows = _rows(ctx)
    assert rows["000001"]["scale_yi"] == 10.0 and rows["000001"]["inception"] == "2015-01-01"
    assert rows["000001"]["managers"] == "甲,乙" and rows["000001"]["ret_1y"] == 5.0
    assert rows["510300"]["is_exchange"] == 1  # exchange source failing keeps the flag


def test_malformed_frame_marks_only_that_source(ctx, monkeypatch):
    ctx.ensure_connection()
    _patch_sources(monkeypatch, fetch_scale=lambda: pd.DataFrame({"x": [1]}))
    result = universe.refresh_universe(ctx)
    assert result["sources"]["scale"] != "ok" and result["sources"]["open_rank"] == "ok"
    assert _rows(ctx)["000001"]["ret_1y"] == 5.0


def test_empty_nav_counts_failed_and_keeps_values(ctx, monkeypatch):
    _seed(ctx, "000001")
    monkeypatch.setattr(akshare_fund, "fetch_fund_nav", lambda c: _nav())
    universe.refresh_details(ctx, ["000001"])
    before = _rows(ctx)["000001"]
    with ctx.lock:
        ctx.conn.execute("UPDATE fund_stats SET detail_at='2000-01-01T00:00:00' WHERE code='000001'")
        ctx.conn.commit()
    monkeypatch.setattr(akshare_fund, "fetch_fund_nav", lambda c: _nav().head(1))
    result = universe.refresh_details(ctx, ["000001"])
    after = _rows(ctx)["000001"]
    assert result["failed"] == 1
    assert after["detail_at"] == "2000-01-01T00:00:00"  # not stamped, retried next time
    assert after["max_dd"] == before["max_dd"] and after["sharpe"] == before["sharpe"]


def test_detail_fetch_bounded_per_fund(ctx, monkeypatch):
    import time as _t

    _seed(ctx, "000001", "000002")
    release = threading.Event()
    monkeypatch.setattr(universe, "DETAIL_TIMEOUT", 0.3)

    def nav(code):
        if code == "000001":
            release.wait(5)  # a hung source
        return _nav()

    monkeypatch.setattr(akshare_fund, "fetch_fund_nav", nav)
    try:
        t0 = _t.monotonic()
        result = universe.refresh_details(ctx, ["000001", "000002"])
        elapsed = _t.monotonic() - t0
    finally:
        release.set()
    assert elapsed < 2.0
    assert result["failed"] == 1 and result["done"] == 2
    rows = _rows(ctx)
    assert rows["000001"]["detail_at"] is None and rows["000002"]["detail_at"] is not None


def _new_workspace(ctx, name):
    from panel import workspaces

    return workspaces.create_workspace(ctx.data_root, name).id


def test_detail_run_stops_on_workspace_switch(ctx, monkeypatch):
    _seed(ctx, "000001", "000002")
    other = _new_workspace(ctx, "B")
    calls = []

    def nav(code):
        calls.append(code)
        ctx.switch_workspace(other)  # the user switches while the first fund downloads
        return _nav()

    monkeypatch.setattr(akshare_fund, "fetch_fund_nav", nav)
    result = universe.refresh_details(ctx, ["000001", "000002"])
    assert result["stopped"] is True and result["done"] == 0
    assert calls == ["000001"]
    with ctx.lock:
        assert ctx.conn.execute("SELECT COUNT(*) FROM fund_stats").fetchone()[0] == 0  # nothing in B


def test_thread_start_failure_sets_error(ctx, monkeypatch):
    _seed(ctx, "000001")

    class Broken:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(universe.threading, "Thread", Broken)
    assert universe.start_refresh(ctx, ["000001"]) is False
    assert universe.refresh_status(ctx)["state"] == "error"


def test_refresh_status_a_b_a(ctx, monkeypatch):
    _seed(ctx, "000001")
    a = ctx.workspace_id
    b = _new_workspace(ctx, "B")
    gate, entered = threading.Event(), threading.Event()

    def nav(code):
        entered.set()
        gate.wait(5)
        return _nav()

    monkeypatch.setattr(akshare_fund, "fetch_fund_nav", nav)
    assert universe.start_refresh(ctx, ["000001"]) is True
    assert entered.wait(5)
    ctx.switch_workspace(b)
    assert universe.refresh_status(ctx)["state"] == "idle"  # B has no run of its own
    ctx.switch_workspace(a)
    assert universe.refresh_status(ctx)["state"] == "running"
    gate.set()
    with universe._state_lock:
        thread = universe._state[a]["thread"]
    thread.join(10)
    assert universe.refresh_status(ctx)["state"] == "done"
    assert _rows(ctx)["000001"]["detail_at"] is not None  # back in A: the result is written to A
    ctx.switch_workspace(b)
    assert universe.refresh_status(ctx)["state"] == "idle"


def test_is_exchange_follows_latest_exchange_source(ctx, monkeypatch):
    ctx.ensure_connection()
    _patch_sources(monkeypatch)
    universe.refresh_universe(ctx)
    assert _rows(ctx)["510300"]["is_exchange"] == 1
    _patch_sources(monkeypatch, fetch_exchange_rank=lambda: _rank("159915"),
                   fetch_open_rank=lambda: _rank("000001", "000002", "510300"))
    universe.refresh_universe(ctx)
    rows = _rows(ctx)
    assert rows["510300"]["is_exchange"] == 0 and rows["159915"]["is_exchange"] == 1
    assert not rows["000001"]["is_exchange"]


def test_failed_source_does_not_refresh_updated_at(ctx, monkeypatch, cn_clock):
    from datetime import datetime

    ctx.ensure_connection()
    cn_clock.now = datetime(2026, 11, 9, 16, 0, 0)
    _patch_sources(monkeypatch)
    universe.refresh_universe(ctx)

    def boom():
        raise RuntimeError("down")

    cn_clock.now = datetime(2026, 11, 10, 16, 0, 0)
    _patch_sources(monkeypatch, fetch_open_rank=boom)
    universe.refresh_universe(ctx)
    rows = _rows(ctx)
    assert rows["000002"]["updated_at"] == "2026-11-09T16:00:00"  # only the failed source had it
    assert rows["000001"]["updated_at"] == "2026-11-10T16:00:00"  # still in the scale table
