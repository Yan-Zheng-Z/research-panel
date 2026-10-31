"""Append-only daily snapshots of "current value" datasets (spec 7.3, Task 11)."""

import json
from datetime import date, datetime
from decimal import Decimal

import pytest

from panel import workspaces
from panel.archive import service as archive_service
from panel.archive import snapshots
from panel.data import akshare_fund, akshare_stock, store
from panel.data import source as data_source
from panel.instruments import repo as irepo
from panel.jobs import runner as runner_mod
from panel.jobs.runner import POST_CLOSE_KEY, JobRunner
from panel.ledger import repo as lrepo
from panel.ledger.positions import Tx
from panel.market import calendar as cal
from panel.market.calendar import CN_TZ, Calendar
from panel.quotes import service as quotes_service

DAY = date(2026, 10, 30)
PREV = date(2026, 10, 29)
EXPECTED = {
    ("stock", "600519", "quote"),
    ("stock", "600519", "valuation"),
    ("etf", "510300", "quote"),
    ("etf", "510300", "ranking"),
    ("etf", "510300", "overview"),
    ("etf", "510300", "managers"),
    ("fund", "000001", "ranking"),
    ("fund", "000001", "overview"),
    ("fund", "000001", "estimate"),
    ("fund", "000001", "managers"),
}


class Clock:
    def __init__(self, s):
        self.t = datetime.fromisoformat(s).replace(tzinfo=CN_TZ)

    def __call__(self):
        return self.t


def _seed_blocks(conn):
    store.put_block(
        conn, "stock", "600519", "quote",
        {"symbol": "sh600519", "close": 1500.0, "pct": 1.0}, "tencent_quote",
    )
    store.put_block(
        conn, "stock", "600519", "kline",
        [{"date": "2026-10-29", "close": 1490.0}, {"date": "2026-10-30", "close": 1500.0}],
        "akshare",
    )
    store.put_block(
        conn, "stock", "600519", "valuation",
        [{"date": "2026-10-29", "pe_ttm": 20.0}, {"date": "2026-10-30", "pe_ttm": 21.0}],
        "akshare",
    )
    store.put_block(
        conn, "etf", "510300", "quote",
        {"symbol": "sh510300", "close": 4.0, "pct": 0.5}, "tencent_quote",
    )
    store.put_block(
        conn, "etf", "510300", "kline",
        [{"date": "2026-10-30", "close": 4.0}], "akshare",
    )
    store.put_block(
        conn, "etf", "510300", "ranking",
        [{"kind": "阶段业绩", "period": "近1年", "rank": 5}], "akshare",
    )
    store.put_block(
        conn, "etf", "510300", "overview",
        [{"full_name": "沪深300ETF"}], "akshare",
    )
    store.put_block(
        conn, "fund", "000001", "estimate",
        {"estimate": 1.23, "estimate_pct": 0.5, "as_of": "2026-10-30 15:00"}, "akshare",
    )
    store.put_block(
        conn, "fund", "000001", "nav",
        [
            {"date": "2026-10-29", "unit": 1.20, "acc": 1.50, "daily_pct": 0.1},
            {"date": "2026-10-30", "unit": 1.24, "acc": 1.54, "daily_pct": 0.2},
        ],
        "akshare",
    )
    store.put_block(
        conn, "fund", "000001", "ranking",
        [{"kind": "阶段业绩", "period": "近1年", "rank": 7}], "akshare",
    )
    store.put_block(
        conn, "fund", "000001", "overview",
        [{"full_name": "某基金"}], "akshare",
    )
    store.put_block(
        conn, "market", "", "managers",
        [
            {"name": "张三", "company": "甲基金", "fund_code": "510300", "fund_name": "沪深300ETF"},
            {"name": "李四", "company": "甲基金", "fund_code": "000001", "fund_name": "某基金"},
            {"name": "王五", "company": "乙基金", "fund_code": "999999", "fund_name": "无关"},
        ],
        "akshare",
    )


def _seed(ctx):
    ctx.ensure_connection()
    with ctx.lock:
        conn = ctx.conn
        account = lrepo.add_account(conn, "默认")["id"]
        stock = irepo.add_instrument(conn, "stock", "600519", "贵州茅台", "SH")
        etf = irepo.add_instrument(conn, "etf", "510300", "沪深300ETF", "SH")
        fund = irepo.add_instrument(conn, "fund", "000001", "某基金")
        lrepo.add_tx(
            conn, stock, account,
            Tx("INITIAL", date(2026, 1, 5), Decimal("100"), Decimal("10")),
        )
        irepo.add_watch(conn, etf)
        irepo.add_watch(conn, fund)
        _seed_blocks(conn)
    return {"stock": stock, "etf": etf, "fund": fund, "account": account}


def _rows(ctx):
    with ctx.lock:
        return [
            tuple(r)
            for r in ctx.conn.execute(
                "SELECT kind, code, dataset, day, payload_json, source, recorded_at"
                " FROM snapshots ORDER BY kind, code, dataset, day"
            )
        ]


def _payloads(ctx):
    return {
        (kind, code, dataset, day): json.loads(payload)
        for kind, code, dataset, day, payload, _source, _at in _rows(ctx)
    }


def test_record_daily_writes_current_only_datasets(ctx):
    _seed(ctx)
    written = snapshots.record_daily(ctx, DAY)
    assert written == len(EXPECTED)

    rows = _rows(ctx)
    assert {(kind, code, dataset) for kind, code, dataset, *_ in rows} == EXPECTED
    assert {kind for kind, _code, dataset, *_ in rows if dataset == "kline"} == set()
    assert {kind for kind, _code, dataset, *_ in rows if dataset == "nav"} == set()
    assert {day for *_head, day, _payload, _source, _at in rows} == {DAY.isoformat()}

    by_key = {(kind, code, dataset): (payload, source) for kind, code, dataset, _d, payload, source, _at in rows}
    valuation, valuation_source = by_key[("stock", "600519", "valuation")]
    assert json.loads(valuation) == {"date": "2026-10-30", "pe_ttm": 21.0}
    assert valuation_source == "akshare"
    estimate, _ = by_key[("fund", "000001", "estimate")]
    estimate = json.loads(estimate)
    assert estimate["estimate"] == 1.23 and estimate["actual_unit"] == 1.24
    _, quote_source = by_key[("stock", "600519", "quote")]
    assert quote_source == "tencent_quote"
    managers, _ = by_key[("fund", "000001", "managers")]
    assert [m["fund_code"] for m in json.loads(managers)] == ["000001"]
    etf_managers, _ = by_key[("etf", "510300", "managers")]
    assert [m["fund_code"] for m in json.loads(etf_managers)] == ["510300"]
    assert all(at for *_rest, at in rows)


def test_record_daily_is_append_only_and_idempotent(ctx):
    _seed(ctx)
    assert snapshots.record_daily(ctx, DAY) == len(EXPECTED)
    first = _rows(ctx)

    assert snapshots.record_daily(ctx, DAY) == 0
    assert _rows(ctx) == first

    with ctx.lock:
        store.put_block(
            ctx.conn, "stock", "600519", "quote",
            {"symbol": "sh600519", "close": 9999.0, "pct": 9.9}, "tencent_quote",
        )
    assert snapshots.record_daily(ctx, DAY) == 0
    assert _rows(ctx) == first  # an existing snapshot is never rewritten

    # A later day appends new rows and leaves the earlier day untouched.
    assert snapshots.record_daily(ctx, PREV) == len(EXPECTED)
    today_rows = [r for r in _rows(ctx) if r[3] == DAY.isoformat()]
    assert today_rows == first
    assert len(_rows(ctx)) == 2 * len(EXPECTED)


def test_record_daily_no_network(ctx, monkeypatch):
    _seed(ctx)

    def boom(*args, **kwargs):
        raise AssertionError("snapshot recording must not call an adapter")

    for module in (akshare_stock, akshare_fund):
        for name in dir(module):
            if name.startswith("fetch_") and callable(getattr(module, name)):
                monkeypatch.setattr(module, name, boom)

    assert snapshots.record_daily(ctx, DAY) == len(EXPECTED)
    assert {(kind, code, dataset) for kind, code, dataset, *_ in _rows(ctx)} == EXPECTED


def test_post_close_triggers_snapshot(ctx, monkeypatch):
    ctx.ensure_connection()
    calls = []
    monkeypatch.setattr(snapshots, "record_daily", lambda c, d: calls.append(d) or 0)
    monkeypatch.setattr(quotes_service, "tracked", lambda conn, kinds: [])
    monkeypatch.setattr(quotes_service, "refresh_quotes", lambda c, today=None: 0)
    monkeypatch.setattr(
        archive_service, "refresh_block", lambda c, i, n: {"status": "ok", "error": None}
    )
    monkeypatch.setattr(archive_service, "is_stale", lambda c, i, n: False)
    monkeypatch.setattr(cal, "load_calendar", lambda conn, lock=None: Calendar({DAY}))
    monkeypatch.setattr(cal, "refresh_calendar", lambda conn, settings, lock=None: None)
    monkeypatch.setattr(
        runner_mod.briefing_service, "generate_in_background", lambda *a, **k: False
    )

    r = JobRunner(ctx, now=Clock("2026-10-30T16:00:00"))
    r._calendar_day = DAY
    r._post_close_done = None
    assert "post_close" in r.tick()
    assert calls == [DAY]
    with ctx.lock:
        assert data_source.last_success(ctx.conn, POST_CLOSE_KEY)


def test_snapshot_written_to_original_workspace_only(ctx, monkeypatch):
    _seed(ctx)
    other = workspaces.create_workspace(ctx.data_root, "B")
    original = snapshots._insert
    state = {"switched": False}

    def insert_then_switch(conn, kind, code, dataset, day, payload, source):
        inserted = original(conn, kind, code, dataset, day, payload, source)
        if inserted and not state["switched"]:
            state["switched"] = True
            ctx.switch_workspace(other.id)  # re-entrant lock: the guard must stop the loop
        return inserted

    monkeypatch.setattr(snapshots, "_insert", insert_then_switch)
    assert snapshots.record_daily(ctx, DAY) == 1
    assert ctx.workspace_id == other.id
    with ctx.lock:
        assert ctx.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 0

    from panel.db import connect, run_migrations
    from panel.workspaces import workspace_dir

    conn = connect(workspace_dir(ctx.data_root, "personal") / "app.db")
    try:
        run_migrations(conn)
        assert conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1
    finally:
        conn.close()


def test_snapshots_api(ctx, client):
    ids = _seed(ctx)
    assert snapshots.record_daily(ctx, PREV) == len(EXPECTED)
    with ctx.lock:
        store.put_block(
            ctx.conn, "stock", "600519", "quote",
            {"symbol": "sh600519", "close": 1600.0, "pct": 2.0}, "tencent_quote",
        )
    assert snapshots.record_daily(ctx, DAY) == len(EXPECTED)

    r = client.get(f"/api/archive/{ids['stock']}/snapshots/quote").json()
    assert [x["day"] for x in r] == ["2026-10-30", "2026-10-29"]
    assert set(r[0]) == {"day", "data", "source"}
    assert r[0]["data"]["close"] == 1600.0 and r[0]["source"] == "tencent_quote"
    assert r[1]["data"]["close"] == 1500.0

    one = client.get(f"/api/archive/{ids['stock']}/snapshots/quote?limit=1").json()
    assert [x["day"] for x in one] == ["2026-10-30"]
    assert len(client.get(f"/api/archive/{ids['stock']}/snapshots/quote?limit=0").json()) == 1
    assert len(client.get(f"/api/archive/{ids['stock']}/snapshots/quote?limit=999").json()) == 2

    with ctx.lock:
        empty = irepo.add_instrument(ctx.conn, "stock", "000002", "空标的", "SZ")
    assert client.get(f"/api/archive/{empty}/snapshots/quote").json() == []
    assert client.get(f"/api/archive/{ids['etf']}/snapshots/estimate").status_code == 404
    assert client.get(f"/api/archive/999/snapshots/quote").status_code == 404
