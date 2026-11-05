"""Midday / close report background service tests (no network, no real key)."""

import threading
import time
from datetime import datetime

import pytest

from panel.briefing import report_service as rs
from panel.briefing import reports_repo
from panel.briefing.collect import Collected
from panel.briefing.market import MarketData
from panel.data.store import put_block
from panel.db import connect
from panel.workspaces import workspace_dir

DAY = "2030-01-02"
NOW = datetime(2030, 1, 2, 11, 40)


@pytest.fixture(autouse=True)
def _frozen(cn_clock):
    cn_clock.now = NOW
    return cn_clock


def _content(kind="midday", **extra):
    content = {
        "highlights": {"items": [], "error": None, "consistency_done": False},
        "holdings": [],
        "verification": {"total": 0, "verified": 0, "unverified": 0},
        "omitted": {"classify": 0, "highlights": 0, "review": 0},
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "calls": 1, "cached_calls": 0},
    }
    if kind == "close":
        content["nav_updated"] = False
    content.update(extra)
    return content


def _collected(errors=None):
    return Collected(
        window_start=datetime(2030, 1, 2, 0, 0), window_end=NOW, sources=[], errors=errors or {}
    )


def _market(snapshot=None, errors=None):
    return MarketData(snapshot=snapshot if snapshot is not None else {"turnover": 1}, errors=errors or {})


def _patch(monkeypatch, run=None, collected=None, market=None):
    monkeypatch.setattr(rs.collect, "gather", lambda ctx, now, **kw: collected or _collected())
    monkeypatch.setattr(rs.market_mod, "gather_market", lambda ctx, now, slot: market or _market())
    monkeypatch.setattr(
        rs.report_generate,
        "run",
        run or (lambda ctx, kind, collected, market, template, settings, api_key, **kw: _content(kind)),
    )


def _wait(ctx, kind, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = rs.status(ctx, DAY, kind)
        if state["state"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("report generation did not finish")


def test_report_single_flight(ctx, monkeypatch):
    ctx.ensure_connection()
    entered, release, calls = threading.Event(), threading.Event(), []

    def fake_run(ctx, kind, collected, market, template, settings, api_key, **kw):
        calls.append(kind)
        entered.set()
        release.wait(5)
        return _content(kind)

    _patch(monkeypatch, run=fake_run)
    assert rs.generate_in_background(ctx, DAY, "midday", "manual") is True
    assert entered.wait(5)
    assert rs.generate_in_background(ctx, DAY, "midday", "auto") is False
    assert rs.is_running("personal", DAY, "midday")
    assert not rs.is_running("personal", DAY, "close")  # the key includes the kind
    assert rs.status(ctx, DAY, "midday")["state"] == "running"
    release.set()
    assert _wait(ctx, "midday")["state"] == "done"
    assert calls == ["midday"]


def test_report_workspace_switch_discards_write(ctx, monkeypatch):
    ctx.ensure_connection()
    switched, release = threading.Event(), threading.Event()

    def fake_run(ctx, kind, collected, market, template, settings, api_key, **kw):
        ctx.switch_workspace("other")
        switched.set()
        release.wait(5)
        return _content(kind)

    _patch(monkeypatch, run=fake_run)
    assert rs.generate_in_background(ctx, DAY, "close", "auto") is True
    assert switched.wait(5)
    with rs._runs_lock:
        thread = rs._runs[("personal", DAY, "close")]["thread"]
    release.set()
    thread.join(5)
    assert not thread.is_alive()

    personal = connect(workspace_dir(ctx.data_root, "personal") / "app.db")
    other = connect(workspace_dir(ctx.data_root, "other") / "app.db")
    try:
        old = personal.execute("SELECT status FROM market_reports WHERE day=?", (DAY,)).fetchone()
        assert old is not None and old["status"] == "running"
        assert other.execute("SELECT COUNT(*) FROM market_reports").fetchone()[0] == 0
    finally:
        personal.close()
        other.close()


def test_report_saved_cleaned(ctx, monkeypatch):
    ctx.ensure_connection()
    text = "营收 100 亿元，来源 [1]。"

    def fake_run(ctx, kind, collected, market, template, settings, api_key, **kw):
        return _content(
            kind,
            highlights={
                "items": [{"text": text, "checks": [], "sources": [1]}],
                "error": None,
                "consistency_done": True,
            },
        )

    _patch(monkeypatch, run=fake_run)
    assert rs.generate_in_background(ctx, DAY, "midday", "manual") is True
    assert _wait(ctx, "midday")["state"] == "done"
    with ctx.lock:
        record = reports_repo.get(ctx.conn, DAY, "midday")
    assert "100 亿元" not in str(record["content"]["highlights"]["items"])
    assert record["content"]["verification"].get("removed", 0) >= 1
    assert record["kind"] == "midday"


def test_snapshot_written_after_success(ctx, monkeypatch, cn_clock):
    cn_clock.now = datetime(2030, 1, 2, 15, 10)
    ctx.ensure_connection()
    _patch(monkeypatch, market=_market({"turnover": 12345}))
    assert rs.generate_in_background(ctx, DAY, "close", "manual") is True
    assert _wait(ctx, "close")["state"] == "done"
    with ctx.lock:
        rows = ctx.conn.execute("SELECT day, slot, payload_json FROM market_snapshots").fetchall()
    assert [(r["day"], r["slot"]) for r in rows] == [(DAY, "close")]
    assert "12345" in rows[0]["payload_json"]


def test_snapshot_not_written_on_workspace_switch(ctx, monkeypatch):
    ctx.ensure_connection()
    switched, release = threading.Event(), threading.Event()

    def fake_run(ctx, kind, collected, market, template, settings, api_key, **kw):
        ctx.switch_workspace("other")
        switched.set()
        release.wait(5)
        return _content(kind)

    _patch(monkeypatch, run=fake_run)
    assert rs.generate_in_background(ctx, DAY, "midday", "auto") is True
    assert switched.wait(5)
    with rs._runs_lock:
        thread = rs._runs[("personal", DAY, "midday")]["thread"]
    release.set()
    thread.join(5)

    for ws in ("personal", "other"):
        db = connect(workspace_dir(ctx.data_root, ws) / "app.db")
        try:
            assert db.execute("SELECT COUNT(*) FROM market_snapshots").fetchone()[0] == 0
        finally:
            db.close()


def test_all_data_failed_is_error_and_writes_no_snapshot(ctx, monkeypatch):
    ctx.ensure_connection()
    _patch(
        monkeypatch,
        collected=_collected({"market_news": "快讯取数失败：超时"}),
        market=_market(errors={"indices": "指数行情取数失败：超时"}),
    )
    assert rs.generate_in_background(ctx, DAY, "midday", "manual") is True
    state = _wait(ctx, "midday")
    assert state["state"] == "error"
    assert state["message"].startswith("取数全部失败：")
    with ctx.lock:
        assert ctx.conn.execute("SELECT COUNT(*) FROM market_snapshots").fetchone()[0] == 0


def test_close_window_and_macro_day(ctx, monkeypatch):
    ctx.ensure_connection()
    seen = {}

    def fake_gather(ctx, now, **kw):
        seen.update(kw)
        return _collected()

    _patch(monkeypatch)
    monkeypatch.setattr(rs.collect, "gather", fake_gather)
    assert rs.generate_in_background(ctx, DAY, "close", "manual") is True
    _wait(ctx, "close")
    assert seen["window"] == (datetime(2030, 1, 2, 0, 0), NOW)
    assert seen["include"] == frozenset({"flash", "macro"})
    assert seen["macro_day"].isoformat() == "2030-01-03"


def _close_record(holdings, nav_updated=False):
    return {
        "status": "done",
        "created_at": f"{DAY}T15:30:00",
        "window_start": f"{DAY}T00:00:00",
        "window_end": f"{DAY}T15:30:00",
        "model": "deepseek-flash",
        "prompt_tokens": 1,
        "completion_tokens": 1,
        "template": {"id": "briefing", "params": {}},
        "sources": [],
        "content": {
            "headline": {"text": "AI 文字不变"},
            "holdings": holdings,
            "nav_updated": nav_updated,
        },
        "error": None,
    }


def test_update_nav_only_touches_fund_quote(ctx):
    ctx.ensure_connection()
    fund = {"id": 2, "kind": "fund", "code": "000001", "name": "某基金"}
    stock = {"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}
    old_fund_quote = {"pct": 0.8, "kind": "estimate", "as_of": f"{DAY} 14:30:00"}
    stock_quote = {"pct": 1.5, "kind": "quote", "as_of": "15:00"}
    holdings = [
        {"instrument": stock, "quote": stock_quote, "news": []},
        {"instrument": fund, "quote": old_fund_quote, "news": []},
    ]
    with ctx.lock:
        reports_repo.save(ctx.conn, DAY, "close", _close_record(holdings))
        put_block(ctx.conn, "fund", "000001", "nav", [{"date": DAY, "daily_pct": 1.1}], "test")
        before = ctx.conn.execute("SELECT COUNT(*) FROM market_report_versions").fetchone()[0]
    assert rs.update_nav(ctx, DAY) is True
    with ctx.lock:
        record = reports_repo.get(ctx.conn, DAY, "close")
        after = ctx.conn.execute("SELECT COUNT(*) FROM market_report_versions").fetchone()[0]
    assert record["content"]["headline"] == {"text": "AI 文字不变"}
    assert record["content"]["nav_updated"] is True
    assert record["content"]["holdings"][0]["quote"] == stock_quote
    assert record["content"]["holdings"][1]["quote"] == {"pct": 1.1, "kind": "nav", "as_of": DAY}
    assert after == before


def test_update_nav_waits_for_todays_nav(ctx):
    ctx.ensure_connection()
    fund = {"id": 2, "kind": "fund", "code": "000001", "name": "某基金"}
    with ctx.lock:
        reports_repo.save(ctx.conn, DAY, "close", _close_record([{"instrument": fund, "quote": None}]))
        put_block(ctx.conn, "fund", "000001", "nav", [{"date": "2030-01-01", "daily_pct": 0.3}], "test")
    assert rs.update_nav(ctx, DAY) is False
    with ctx.lock:
        record = reports_repo.get(ctx.conn, DAY, "close")
    assert record["content"]["nav_updated"] is False
    assert record["content"]["holdings"][0]["quote"]["as_of"] == "2030-01-01"
    assert rs.update_nav(ctx, "2030-01-09") is False  # no such review


def test_snapshot_skipped_outside_its_window(ctx, monkeypatch, cn_clock):
    ctx.ensure_connection()
    _patch(monkeypatch, market=_market({"turnover": 1}))
    cn_clock.now = datetime(2030, 1, 2, 14, 0)  # midday report run in the afternoon
    assert rs.generate_in_background(ctx, DAY, "midday", "manual") is True
    assert _wait(ctx, "midday")["state"] == "done"
    cn_clock.now = datetime(2030, 1, 2, 11, 40)  # close report run before the close
    assert rs.generate_in_background(ctx, DAY, "close", "manual") is True
    assert _wait(ctx, "close")["state"] == "done"
    with ctx.lock:
        assert ctx.conn.execute("SELECT COUNT(*) FROM market_snapshots").fetchone()[0] == 0


def test_midday_snapshot_written_in_window(ctx, monkeypatch):
    ctx.ensure_connection()
    _patch(monkeypatch, market=_market({"turnover": 7}))
    assert rs.generate_in_background(ctx, DAY, "midday", "manual") is True
    assert _wait(ctx, "midday")["state"] == "done"
    with ctx.lock:
        rows = ctx.conn.execute("SELECT slot FROM market_snapshots").fetchall()
    assert [r["slot"] for r in rows] == ["midday"]


def test_empty_content_close_tomorrow_shape():
    content = rs._empty_content("close", "失败")
    assert content["tomorrow"] == {"macro": [], "error": "失败"}


def test_midday_earlier_includes_previous_close(ctx, monkeypatch):
    from panel.briefing import report_service as rs

    seen = {}
    monkeypatch.setattr(rs, "_previous_trading_day", lambda conn, day: "2026-11-03")
    monkeypatch.setattr(rs.reports_repo, "get", lambda conn, day, kind: {"day": day, "kind": kind, "content": {}, "sources": []}
                        if (day, kind) == ("2026-11-03", "close") else None)
    ctx.ensure_connection()
    with ctx.lock:
        earlier = rs._earlier(ctx.conn, "2026-11-04", "midday")
    seen.update(earlier)
    assert seen["previous_close"]["day"] == "2026-11-03"
    with ctx.lock:
        assert rs._earlier(ctx.conn, "2026-11-04", "close")["previous_close"] is None
