import json
from datetime import date
from decimal import Decimal

import pytest

from panel import settings_store
from panel.data import store
from panel.ledger import repo as ledger
from panel.ledger.positions import Tx
from panel.monitor import alerts, repo

TODAY = date(2026, 11, 5)
DAY = TODAY.isoformat()


@pytest.fixture(autouse=True)
def _no_notifier():
    alerts.set_notifier(None)
    yield
    alerts.set_notifier(None)


def _inst(conn, kind, code, name):
    cur = conn.execute(
        "INSERT INTO instruments (kind, code, name, exchange) VALUES (?,?,?,NULL)", (kind, code, name)
    )
    conn.commit()
    return cur.lastrowid


def _buy(conn, inst, day="2026-11-03", qty="100", price="10"):
    ledger.add_tx(
        conn, inst, 1,
        Tx(type="BUY", trade_date=date.fromisoformat(day), quantity=Decimal(qty), price=Decimal(price)),
    )


def _quote(conn, code, price, change, time=f"{DAY} 10:00:00"):
    store.put_block(conn, "stock", code, "quote",
                    {"price": price, "change": change, "time": time}, "t")


def _rules(conn):
    return [r["rule"] for r in repo.list_alerts(conn)]


def test_daily_move_alert_threshold(ctx, conn):
    up = _inst(conn, "stock", "600001", "涨股")
    small = _inst(conn, "stock", "600002", "小动")
    down = _inst(conn, "stock", "600003", "跌股")
    for i in (up, small, down):
        _buy(conn, i)
    _quote(conn, "600001", 10.6, 0.6)    # +6.00%
    _quote(conn, "600002", 10.4, 0.4)    # +4.00%
    _quote(conn, "600003", 9.5, -0.5)    # -5.00% (equal to the threshold counts)
    ids = alerts.check(ctx, TODAY)
    assert len(ids) == 2
    titles = sorted(a["title"] for a in repo.list_alerts(conn))
    assert any("涨股" in t and "上涨" in t for t in titles)
    assert any("跌股" in t and "下跌" in t for t in titles)
    assert not any("小动" in t for t in titles)


def test_daily_move_ignores_stale_quote(ctx, conn):
    i = _inst(conn, "stock", "600001", "涨股")
    _buy(conn, i)
    _quote(conn, "600001", 12.0, 2.0, time="2026-11-04 15:00:00")
    assert alerts.check(ctx, TODAY) == []


def test_drawdown_alert(ctx, conn):
    i = _inst(conn, "stock", "600000", "浦发")
    _buy(conn, i)
    store.put_block(conn, "stock", "600000", "kline", [
        {"date": "2026-11-03", "close": 10.0}, {"date": "2026-11-04", "close": 12.0},
        {"date": "2026-11-05", "close": 9.0},
    ], "t")
    assert len(alerts.check(ctx, TODAY)) == 1
    a = repo.list_alerts(conn)[0]
    assert a["rule"] == "drawdown:2026-11-04" and "-25.00%" in a["title"]
    settings_store.set_many(conn, {"alerts.drawdown_pct": 30})
    assert alerts.check(ctx, date(2026, 11, 6)) == []


def test_notice_keyword_alert(ctx, conn):
    s = _inst(conn, "stock", "600001", "甲股")
    f = _inst(conn, "fund", "000001", "乙基金")
    _buy(conn, s)
    _buy(conn, f)
    store.put_block(conn, "stock", "600001", "notices", [
        {"title": "关于重大资产重组的公告", "date": DAY},
        {"title": "年度报告", "date": DAY},
        {"title": "收到问询函", "date": "2026-11-04"},  # not today
    ], "t")
    store.put_block(conn, "fund", "000001", "announcements", [
        {"title": "基金份额暂停申购风险提示", "date": DAY},
    ], "t")
    alerts.check(ctx, TODAY)
    rows = {r["instrument_id"]: r for r in repo.list_alerts(conn)}
    assert set(rows) == {s, f}
    assert "重大资产重组" in rows[s]["body"] and "年度报告" not in rows[s]["body"]
    assert "问询" not in rows[s]["body"]


def _managers(conn, kind, code, day, names):
    conn.execute(
        "INSERT INTO snapshots (kind, code, dataset, day, payload_json, source, recorded_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (kind, code, "managers", day,
         json.dumps([{"name": n, "fund_code": code} for n in names], ensure_ascii=False),
         "t", "2026-11-05T16:00:00"),
    )
    conn.commit()


def test_manager_change_alert(ctx, conn):
    f = _inst(conn, "fund", "000001", "乙基金")
    same = _inst(conn, "fund", "000002", "丙基金")
    _buy(conn, f)
    _buy(conn, same)
    _managers(conn, "fund", "000001", "2026-11-04", ["张三"])
    _managers(conn, "fund", "000001", "2026-11-05", ["李四"])
    _managers(conn, "fund", "000002", "2026-11-04", ["王五"])
    _managers(conn, "fund", "000002", "2026-11-05", ["王五"])
    assert len(alerts.check(ctx, TODAY)) == 1
    a = repo.list_alerts(conn)[0]
    assert a["instrument_id"] == f and "张三" in a["body"] and "李四" in a["body"]
    assert alerts.check(ctx, date(2026, 11, 6)) == []  # same snapshot pair: no repeat


def test_alert_deduped_per_rule_instrument_day(ctx, conn):
    i = _inst(conn, "stock", "600001", "涨股")
    _buy(conn, i)
    _quote(conn, "600001", 10.6, 0.6)
    assert len(alerts.check(ctx, TODAY)) == 1
    assert alerts.check(ctx, TODAY) == []
    assert len(alerts.check(ctx, date(2026, 11, 6))) == 0  # quote is no longer "today"
    # portfolio-level alerts (no instrument) are deduped too
    assert repo.add_alert(conn, "drawdown", alerts.NO_INSTRUMENT, DAY, "t", "b") is not None
    assert repo.add_alert(conn, "drawdown", alerts.NO_INSTRUMENT, DAY, "t", "b") is None
    assert repo.add_alert(conn, "drawdown", alerts.NO_INSTRUMENT, "2026-11-06", "t", "b") is not None
    assert len(repo.list_alerts(conn)) == 3


def test_flush_calls_notifier_once(ctx, conn):
    repo.add_alert(conn, "scheme", alerts.NO_INSTRUMENT, DAY, "标题", "内容")
    assert alerts.flush(ctx) == 0  # no notifier: stays pending
    assert len(repo.pending_notifications(conn)) == 1
    got = []
    alerts.set_notifier(lambda t, b: got.append((t, b)))
    assert alerts.flush(ctx) == 1
    assert alerts.flush(ctx) == 0
    assert got == [("标题", "内容")]
    assert repo.pending_notifications(conn) == []


def test_flush_failed_toast_stays_pending_then_gives_up(ctx, conn):
    repo.add_alert(conn, "a", alerts.NO_INSTRUMENT, DAY, "t1", "b")
    calls = []

    def bad(t, b):
        calls.append(t)
        raise RuntimeError("boom")

    alerts.set_notifier(bad)
    assert alerts.flush(ctx) == 0 and len(repo.pending_notifications(conn)) == 1
    assert alerts.flush(ctx) == 0 and len(repo.pending_notifications(conn)) == 1
    assert alerts.flush(ctx) == 1  # third failure: stop retrying
    assert repo.pending_notifications(conn) == []
    assert len(calls) == 3


def test_flush_failed_toast_recovers(ctx, conn):
    repo.add_alert(conn, "a", alerts.NO_INSTRUMENT, DAY, "t1", "b")
    state = {"fail": True}
    got = []

    def flaky(t, b):
        if state["fail"]:
            raise RuntimeError("x")
        got.append(t)

    alerts.set_notifier(flaky)
    alerts.flush(ctx)
    state["fail"] = False
    assert alerts.flush(ctx) == 1 and got == ["t1"]


def test_flush_many_alerts_one_summary_toast(ctx, conn):
    for n in range(5):
        repo.add_alert(conn, f"r{n}", alerts.NO_INSTRUMENT, DAY, f"标题{n}", "b")
    got = []
    alerts.set_notifier(lambda t, b: got.append((t, b)))
    assert alerts.flush(ctx) == 5
    assert got == [("研究面板提醒", "5 条新提醒：标题0；标题1；标题2")]
    assert repo.pending_notifications(conn) == []


def test_master_switch_off_no_alerts(ctx, conn, monkeypatch):
    i = _inst(conn, "stock", "600001", "涨股")
    _buy(conn, i)
    _quote(conn, "600001", 10.6, 0.6)
    repo.save_scheme(conn, "稳健", {"types": ["债券型"]})
    settings_store.set_many(conn, {"alerts.enabled": False})
    assert alerts.check(ctx, TODAY) == []
    monkeypatch.setattr(alerts.screen, "refresh_market", lambda c: pytest.fail("no refresh"))
    assert alerts.check_schemes(ctx, TODAY) is True


def test_two_notices_same_day_each_alert_once(ctx, conn):
    s = _inst(conn, "stock", "600001", "甲股")
    _buy(conn, s)
    store.put_block(conn, "stock", "600001", "notices", [
        {"title": "停牌公告", "date": DAY}], "t")
    assert len(alerts.check(ctx, TODAY)) == 1
    store.put_block(conn, "stock", "600001", "notices", [
        {"title": "停牌公告", "date": DAY}, {"title": "收到监管问询函", "date": DAY}], "t")
    assert len(alerts.check(ctx, TODAY)) == 1  # only the new notice
    assert len(repo.list_alerts(conn)) == 2


def test_disabled_rule_no_alert(ctx, conn):
    i = _inst(conn, "stock", "600001", "涨股")
    _buy(conn, i)
    _quote(conn, "600001", 10.6, 0.6)
    store.put_block(conn, "stock", "600001", "notices", [{"title": "停牌公告", "date": DAY}], "t")
    settings_store.set_many(conn, {"alert.daily_move.enabled": False})
    alerts.check(ctx, TODAY)
    assert [r.split(":")[0] for r in _rules(conn)] == ["notice"]
    settings_store.set_many(conn, {"alert.notice.enabled": False})
    assert alerts.check(ctx, date(2026, 11, 6)) == []


def test_scheme_alert_lists_changes(ctx, conn, monkeypatch):
    repo.save_scheme(conn, "稳健", {"types": ["债券型"]})
    conn.execute("INSERT INTO fund_stats (code, name, updated_at) VALUES ('000009','新基金','t')")
    conn.commit()
    monkeypatch.setattr(alerts.screen, "refresh_market", lambda c: {})
    monkeypatch.setattr(alerts.screen, "run_scheme", lambda c, i: {
        "codes": ["000009"], "added": ["000009"], "removed": ["000008"], "ok": True})
    assert alerts.check_schemes(ctx, TODAY) is True
    a = repo.list_alerts(conn)[0]
    assert a["rule"].startswith("scheme:") and "新基金" in a["body"] and "新增 1" in a["body"] and "移出 1" in a["body"]


def test_scheme_alert_skipped_without_change_or_when_not_ok(ctx, conn, monkeypatch):
    repo.save_scheme(conn, "稳健", {"types": ["债券型"]})
    monkeypatch.setattr(alerts.screen, "refresh_market", lambda c: {})
    monkeypatch.setattr(alerts.screen, "run_scheme", lambda c, i: {
        "codes": [], "added": [], "removed": [], "ok": True})
    assert alerts.check_schemes(ctx, TODAY) is True
    assert repo.list_alerts(conn) == []
    monkeypatch.setattr(alerts.screen, "run_scheme", lambda c, i: {
        "codes": [], "added": ["1"], "removed": [], "ok": False})
    assert alerts.check_schemes(ctx, TODAY) is False
    assert repo.list_alerts(conn) == []


def test_alerts_api(client, ctx):
    ctx.ensure_connection()
    repo.add_alert(ctx.conn, "drawdown", alerts.NO_INSTRUMENT, DAY, "回撤", "b")
    repo.add_alert(ctx.conn, "notice", 7, DAY, "公告", "b")
    d = client.get("/api/monitor/alerts").json()["data"]
    assert d["unread"] == 2
    by_rule = {a["rule"]: a for a in d["items"]}
    assert by_rule["drawdown"]["instrument_id"] is None and by_rule["notice"]["instrument_id"] == 7
    r = client.post("/api/monitor/alerts/read", json={"ids": [by_rule["notice"]["id"]]})
    assert r.status_code == 200
    assert client.get("/api/monitor/alerts").json()["data"]["unread"] == 1
    client.post("/api/monitor/alerts/read", json={})
    assert client.get("/api/monitor/alerts").json()["data"]["unread"] == 0


def test_scheme_alert_per_scheme_survives_partial_failure(ctx, conn, monkeypatch):
    a = repo.save_scheme(conn, "A", {"types": ["债券型"]})
    b = repo.save_scheme(conn, "B", {"types": ["混合型"]})
    monkeypatch.setattr(alerts.screen, "refresh_market", lambda c: {})
    state = {"b_ok": False}

    def run(c, sid):
        if sid == a:
            return {"codes": ["1"], "added": ["1"], "removed": [], "ok": True} if not state["b_ok"]                 else {"codes": ["1"], "added": [], "removed": [], "ok": True}
        if not state["b_ok"]:
            return {"codes": [], "added": [], "removed": [], "ok": False}
        return {"codes": ["2"], "added": ["2"], "removed": [], "ok": True}

    monkeypatch.setattr(alerts.screen, "run_scheme", run)
    assert alerts.check_schemes(ctx, TODAY) is False
    assert _rules(conn) == [f"scheme:{a}"]
    state["b_ok"] = True
    assert alerts.check_schemes(ctx, TODAY) is True
    assert sorted(_rules(conn)) == sorted([f"scheme:{a}", f"scheme:{b}"])


def test_drawdown_alert_only_on_entering_breach(ctx, conn):
    i = _inst(conn, "stock", "600000", "浦发")
    _buy(conn, i, day="2026-11-02")
    store.put_block(conn, "stock", "600000", "kline", [
        {"date": "2026-11-02", "close": 10.0}, {"date": "2026-11-03", "close": 12.0},
        {"date": "2026-11-04", "close": 9.0},   # -25% from the 11-03 peak: breach
        {"date": "2026-11-05", "close": 9.5},   # still below -15%: no new alert
        {"date": "2026-11-06", "close": 13.0},  # recovered to a new peak
        {"date": "2026-11-09", "close": 10.0},  # -23% from the new peak: new breach
    ], "t")
    assert alerts.check(ctx, date(2026, 11, 3)) == []  # at the peak
    assert len(alerts.check(ctx, date(2026, 11, 4))) == 1
    assert alerts.check(ctx, date(2026, 11, 5)) == []
    assert alerts.check(ctx, date(2026, 11, 6)) == []
    assert len(alerts.check(ctx, date(2026, 11, 9))) == 1
    rows = sorted(repo.list_alerts(conn), key=lambda a: a["id"])
    assert [a["rule"] for a in rows] == ["drawdown:2026-11-03", "drawdown:2026-11-06"]
    assert "-25.00%" in rows[0]["title"] and "-23.08%" in rows[1]["title"]


def test_check_schemes_does_not_refresh_market_itself(ctx, conn, monkeypatch):
    repo.save_scheme(conn, "稳健", {"types": ["债券型"]})
    monkeypatch.setattr(alerts.screen, "refresh_market", lambda c: pytest.fail("不应在这里同步拉全市场"))
    monkeypatch.setattr(alerts.screen, "run_scheme", lambda c, i: {
        "codes": [], "added": [], "removed": [], "ok": True})
    assert alerts.check_schemes(ctx, TODAY) is True


def test_check_schemes_skips_write_after_workspace_switch(ctx, conn, monkeypatch):
    repo.save_scheme(conn, "稳健", {"types": ["债券型"]})
    monkeypatch.setattr(alerts.screen, "refresh_market", lambda c: {})
    original = ctx.workspace_id

    def run(c, sid):
        c.workspace_id = "another"  # the user switched workspace mid-run
        return {"codes": ["1"], "added": ["1"], "removed": [], "ok": True}

    monkeypatch.setattr(alerts.screen, "run_scheme", run)
    try:
        alerts.check_schemes(ctx, TODAY)
    finally:
        ctx.workspace_id = original
    assert repo.list_alerts(conn) == []


def test_flush_calls_notifier_outside_lock(ctx, conn):
    import threading

    repo.add_alert(conn, "a", alerts.NO_INSTRUMENT, DAY, "t1", "b")
    free = []

    def notify(t, b):  # another thread must be able to take the lock while the toast shows
        def probe():
            got = ctx.lock.acquire(timeout=1)
            free.append(got)
            if got:
                ctx.lock.release()

        th = threading.Thread(target=probe)
        th.start()
        th.join(2)

    alerts.set_notifier(notify)
    assert alerts.flush(ctx) == 1
    assert free == [True]


def test_flush_skips_marking_after_workspace_switch(ctx, conn):
    repo.add_alert(conn, "a", alerts.NO_INSTRUMENT, DAY, "t1", "b")
    original = ctx.workspace_id

    def notify(t, b):
        ctx.workspace_id = "another"  # the user switched while the toast was showing

    alerts.set_notifier(notify)
    try:
        assert alerts.flush(ctx) == 1
    finally:
        ctx.workspace_id = original
    assert len(repo.pending_notifications(conn)) == 1  # nothing written into the other workspace


def test_flush_with_master_switch_off_shows_nothing(ctx, conn):
    repo.add_alert(conn, "a", alerts.NO_INSTRUMENT, DAY, "t1", "b")
    settings_store.set_many(conn, {"alerts.enabled": False})
    got = []
    alerts.set_notifier(lambda t, b: got.append(t))
    assert alerts.flush(ctx) == 0 and got == []
    settings_store.set_many(conn, {"alerts.enabled": True})
    assert alerts.flush(ctx) == 1 and got == ["t1"]


def test_daily_move_for_fund_estimate_and_etf(ctx, conn):
    f = _inst(conn, "fund", "000001", "某基金")
    e = _inst(conn, "etf", "510300", "某ETF")
    _buy(conn, f, price="1")
    _buy(conn, e, price="4")
    store.put_block(conn, "fund", "000001", "estimate",
                    {"estimate": 1.06, "estimate_pct": 6.0, "as_of": f"{DAY} 14:30"}, "t")
    store.put_block(conn, "etf", "510300", "quote", {"price": 3.8, "change": -0.2, "time": f"{DAY} 10:00:00"}, "t")
    alerts.check(ctx, TODAY)
    titles = sorted(a["title"] for a in repo.list_alerts(conn))
    assert any("某基金" in t and "上涨 6.00%" in t for t in titles)
    assert any("某ETF" in t and "下跌 5.00%" in t for t in titles)


def test_attempts_reset_between_tests():
    assert alerts._attempts == {}


def test_intraday_dip_does_not_fire_drawdown_alert(ctx, conn):
    i = _inst(conn, "stock", "600001", "某股")
    _buy(conn, i, day="2026-11-02")
    store.put_block(conn, "stock", "600001", "kline",
                    [{"date": d, "close": 10.0} for d in ("2026-11-02", "2026-11-03", "2026-11-04")], "t")
    _quote(conn, "600001", 8.0, -2.0)  # today intraday -20%, beyond the 15% drawdown threshold
    alerts.check(ctx, TODAY)
    assert not any(r.startswith("drawdown") for r in _rules(conn))
