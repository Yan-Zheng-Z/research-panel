import pytest

from panel.data import akshare_universe
from panel.data.source import DataUnavailable
from panel.instruments import repo
from panel.instruments.repo import refresh_universe, search
from panel.settings_store import DEFAULTS

OFFLINE = {**DEFAULTS, "network.akshare_enabled": False}


def test_build_rows_drops_bse_and_classifies(fixture_frames):
    rows = {(r[0], r[1]): r for r in repo.build_rows(*fixture_frames)}
    assert ("stock", "830799") not in rows
    assert rows[("stock", "600519")][3] == "SH"
    assert rows[("etf", "510300")][3] == "SH" and rows[("etf", "159915")][3] == "SZ"
    assert rows[("fund", "110022")][3] is None


def test_search_returns_both_for_colliding_code(conn_with_fixture_universe):
    r = search(conn_with_fixture_universe, DEFAULTS, "000001")
    assert {(h.kind, h.code) for h in r.items} >= {("stock", "000001"), ("fund", "000001")}
    assert [h.kind for h in r.items][:2] == ["stock", "fund"]


def test_search_ranking(conn_with_fixture_universe):
    c = conn_with_fixture_universe
    c.execute("INSERT INTO universe VALUES ('stock','000100','代码前缀','SZ')")
    c.execute("INSERT INTO universe VALUES ('stock','600001','含000001名','SH')")
    r = search(c, OFFLINE, "000001")
    assert [(h.kind, h.code) for h in r.items] == [
        ("stock", "000001"),
        ("fund", "000001"),
        ("stock", "600001"),
    ]
    assert search(c, OFFLINE, "00010").items[0].code == "000100"


def test_search_offline_without_cache_allows_manual(conn):
    r = search(conn, OFFLINE, "600519")
    assert r.items == [] and r.source_status == "unavailable" and "手动" in r.message


def test_search_offline_with_cache_is_stale(conn_with_fixture_universe):
    r = search(conn_with_fixture_universe, OFFLINE, "平安")
    assert r.items and r.source_status == "stale" and "缓存" in r.message
    assert {h.code for h in r.items} == {"000001", "601318"}


def test_search_online_refreshes(conn, fixture_frames, monkeypatch):
    monkeypatch.setattr(akshare_universe, "fetch_stocks", lambda: fixture_frames[0])
    monkeypatch.setattr(akshare_universe, "fetch_funds", lambda: fixture_frames[1])
    r = search(conn, DEFAULTS, "茅台")
    assert r.source_status == "ok" and [h.code for h in r.items] == ["600519"]


def test_refresh_skips_when_done_today(conn, fixture_frames, monkeypatch):
    calls = []
    monkeypatch.setattr(
        akshare_universe, "fetch_stocks", lambda: calls.append(1) or fixture_frames[0]
    )
    monkeypatch.setattr(akshare_universe, "fetch_funds", lambda: fixture_frames[1])
    refresh_universe(conn, DEFAULTS)
    refresh_universe(conn, DEFAULTS)
    assert len(calls) == 1


def test_refresh_failure_keeps_old_data(conn_with_fixture_universe, fixture_frames, monkeypatch):
    c = conn_with_fixture_universe
    before = c.execute("select count(*) from universe").fetchone()[0]
    monkeypatch.setattr(akshare_universe, "fetch_stocks", lambda: fixture_frames[0].head(1))

    def boom():
        raise ConnectionError("x")

    monkeypatch.setattr(akshare_universe, "fetch_funds", boom)
    monkeypatch.setattr("time.sleep", lambda s: None)
    with pytest.raises(DataUnavailable):
        refresh_universe(c, DEFAULTS)
    assert c.execute("select count(*) from universe").fetchone()[0] == before


def test_manual_add_rejects_bse(client):
    r = client.post("/api/instruments", json={"kind": "stock", "code": "830799", "name": "x"})
    assert r.status_code == 422 and "沪深" in r.json()["message"]


def test_manual_add_validation_and_idempotence(client):
    bad = client.post("/api/instruments", json={"kind": "stock", "code": "60051", "name": "x"})
    assert bad.status_code == 422
    assert client.post("/api/instruments", json={"code": "600519", "name": "x"}).status_code == 422
    body = {"kind": "stock", "code": "600519", "name": "茅台"}
    a = client.post("/api/instruments", json=body).json()
    b = client.post("/api/instruments", json=body).json()
    assert a["id"] == b["id"] and a["exchange"] == "SH"
    e = client.post("/api/instruments", json={"kind": "etf", "code": "159915", "name": "x"}).json()
    assert e["exchange"] == "SZ"


def test_watchlist_roundtrip(client):
    inst = client.post(
        "/api/instruments", json={"kind": "fund", "code": "110022", "name": "易方达消费"}
    ).json()
    r = client.post("/api/watchlist", json={"instrument_id": inst["id"], "note": "长期"})
    assert r.status_code == 200
    rows = client.get("/api/watchlist").json()
    assert len(rows) == 1 and rows[0]["code"] == "110022"
    assert rows[0]["note"] == "长期" and rows[0]["added_at"]
    assert client.delete(f"/api/watchlist/{inst['id']}").status_code == 200
    assert client.get("/api/watchlist").json() == []
    assert client.delete(f"/api/watchlist/{inst['id']}").status_code == 404
    assert client.post("/api/watchlist", json={"instrument_id": 999}).status_code == 404


def test_watchlist_add_by_hit(client):
    r = client.post("/api/watchlist", json={"kind": "stock", "code": "600519", "name": "贵州茅台"})
    assert r.json()["exchange"] == "SH"
    assert len(client.get("/api/watchlist").json()) == 1


def test_search_api_offline(client):
    client.patch("/api/settings", json={"network.akshare_enabled": False})
    j = client.get("/api/instruments/search", params={"q": "600519"}).json()
    assert j["source_status"] == "unavailable" and j["items"] == []


def test_selfcheck_api_disabled(client):
    client.patch("/api/settings", json={"network.akshare_enabled": False})
    j = client.post("/api/system/selfcheck").json()
    assert {r["name"] for r in j} == {"stocks", "funds", "trade_calendar", "stock_kline", "minute_kline", "stock_profile", "stock_valuation", "stock_financials", "stock_news", "stock_notices", "stock_research", "index_kline", "fund_nav", "etf_nav", "etf_kline", "fund_overview", "fund_ranking", "fund_holdings", "fund_industry", "fund_managers", "fund_announcements", "fund_estimates", "tencent_quote", "tencent_minute", "us_indices", "a50", "commodities", "us10y", "usdcny", "macro_calendar", "flash_news"} and not any(r["ok"] for r in j)


def test_search_with_cache_does_not_fetch_on_request_thread(
    conn_with_fixture_universe, fixture_frames, monkeypatch
):
    import threading

    main = threading.get_ident()
    seen = []

    def fetch_stocks():
        seen.append(threading.get_ident())
        return fixture_frames[0]

    monkeypatch.setattr(akshare_universe, "fetch_stocks", fetch_stocks)
    r = search(conn_with_fixture_universe, DEFAULTS, "茅台")
    assert r.source_status == "stale" and "正在更新" in r.message and "2020-01-01" in r.message
    assert [h.code for h in r.items] == ["600519"]
    t = repo.refresh_in_flight()
    if t is not None:
        t.join(10)
    assert seen and main not in seen
    # refreshed in the background -> next search is fresh
    assert search(conn_with_fixture_universe, DEFAULTS, "茅台").source_status == "ok"


def test_refresh_single_flight(conn, fixture_frames, monkeypatch):
    import threading
    import time

    calls = []

    def slow():
        calls.append(1)
        time.sleep(0.3)
        return fixture_frames[0]

    monkeypatch.setattr(akshare_universe, "fetch_stocks", slow)
    monkeypatch.setattr(akshare_universe, "fetch_funds", lambda: fixture_frames[1])
    ts = [threading.Thread(target=refresh_universe, args=(conn, DEFAULTS)) for _ in range(4)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert len(calls) == 1


def test_failed_refresh_cools_down_5_minutes(conn_with_fixture_universe, monkeypatch):
    from datetime import datetime, timedelta, timezone

    now = [datetime(2026, 10, 30, 9, 0, 0)]
    from panel import clock

    monkeypatch.setattr(clock, "_utcnow", lambda: clock.to_cn(now[0]).astimezone(timezone.utc))
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = []

    def boom():
        calls.append(1)
        raise ConnectionError("x")

    monkeypatch.setattr(akshare_universe, "fetch_stocks", boom)
    c = conn_with_fixture_universe
    r = search(c, DEFAULTS, "平安")
    repo.refresh_in_flight() and repo.refresh_in_flight().join(10)
    n = len(calls)
    assert r.items and n >= 1
    r = search(c, DEFAULTS, "平安")  # inside cool-down: no new attempt, says unavailable
    assert r.source_status == "stale" and "暂不可用" in r.message
    assert repo.refresh_in_flight() is None and len(calls) == n
    now[0] += timedelta(minutes=5, seconds=1)
    search(c, DEFAULTS, "平安")
    repo.refresh_in_flight() and repo.refresh_in_flight().join(10)
    assert len(calls) > n


def test_search_first_run_unexpected_error_is_unavailable(conn, monkeypatch, caplog):
    def boom(*a, **k):
        raise KeyError("代码")  # e.g. AKShare changed its column names

    monkeypatch.setattr(repo, "refresh_universe", boom)
    r = search(conn, DEFAULTS, "600519")
    assert r.items == [] and r.source_status == "unavailable" and "手动" in r.message
    assert any("universe" in rec.getMessage() for rec in caplog.records)


def test_search_api_first_run_unexpected_error_is_not_500(client, monkeypatch):
    monkeypatch.setattr(repo, "refresh_universe", lambda *a, **k: 1 / 0)
    r = client.get("/api/instruments/search", params={"q": "600519"})
    assert r.status_code == 200
    assert r.json()["source_status"] == "unavailable"
