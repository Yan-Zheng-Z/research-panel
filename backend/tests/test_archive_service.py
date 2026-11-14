import threading
from datetime import datetime, timedelta

import pytest

from archive_fakes import FAKES
from panel import workspaces
from panel.archive import datasets, service
from panel.data import akshare_stock, source, store
from panel.instruments import repo
from panel.clock import CN_TZ


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(source, "MIN_INTERVAL_S", 0)
    monkeypatch.setattr(service, "BACKOFF_S", 0)
    yield
    service.join_all(10)


@pytest.fixture
def fake_fetch(monkeypatch):
    calls = []
    for (mod, name), fn in FAKES.items():
        def wrapped(*a, _fn=fn, _name=name, **kw):
            calls.append(_name)
            return _fn(*a, **kw)

        monkeypatch.setattr(mod, name, wrapped)
    return calls


@pytest.fixture
def clock(monkeypatch):
    from panel import clock as app_clock

    state = {"now": datetime(2026, 10, 30, 16, 0, tzinfo=CN_TZ)}
    # freeze the one Beijing clock (ruling P14): datasets.now and every stored stamp
    monkeypatch.setattr(app_clock, "_utcnow", lambda: app_clock.to_cn(state["now"]))
    return state


@pytest.fixture
def stock(conn):
    iid = repo.add_instrument(conn, "stock", "600519", "贵州茅台", "SH")
    return dict(repo.get_instrument(conn, iid))


def _row(conn, kind, code, name):
    return conn.execute(
        "SELECT 1 FROM datasets WHERE kind=? AND code=? AND dataset=?", (kind, code, name)
    ).fetchone()


def test_first_read_returns_loading_then_ok(ctx, stock, fake_fetch):
    r = service.read_block(ctx, stock, "profile")
    assert r["status"] == "loading" and r["data"] is None and r["stale"] is False
    service.join_all(10)
    r = service.read_block(ctx, stock, "profile")
    assert r["status"] == "ok" and r["data"] == [{"company": "贵州茅台", "industry": "酒"}]
    assert r["source"] == "akshare" and r["fetched_at"] and r["error"] is None
    assert r["last_success_at"] and r["stale"] is False


def test_records_nan_become_none_and_source_attr_kept(ctx, stock, fake_fetch, monkeypatch):
    from archive_fakes import kline_frame

    def tencent(code, start, end):
        df = kline_frame()
        df.attrs["source"] = "tencent"
        return df

    monkeypatch.setattr(akshare_stock, "fetch_kline", tencent)
    r = service.refresh_block(ctx, stock, "kline")
    assert r["status"] == "ok" and r["source"] == "tencent"
    assert r["data"][0]["volume"] is None and isinstance(r["data"][0]["close"], float)


def test_kline_window_is_five_years_beijing(ctx, stock, clock, monkeypatch):
    seen = {}

    def fake(code, start, end):
        seen.update(code=code, start=start, end=end)
        from archive_fakes import kline_frame

        return kline_frame()

    monkeypatch.setattr(akshare_stock, "fetch_kline", fake)
    clock["now"] = datetime(2026, 10, 30, 1, 0, tzinfo=CN_TZ)
    service.refresh_block(ctx, stock, "kline")
    assert seen == {"code": "600519", "start": "20211030", "end": "20261030"}


def test_notices_window_180_days(ctx, stock, clock, monkeypatch):
    seen = {}

    def fake(code, begin, end):
        seen.update(begin=begin, end=end)
        import pandas as pd

        return pd.DataFrame(columns=["title", "type", "date", "url"])

    monkeypatch.setattr(akshare_stock, "fetch_notices", fake)
    r = service.refresh_block(ctx, stock, "notices")
    assert seen == {"begin": "20260503", "end": "20261030"}
    assert r["status"] == "ok" and r["data"] == []  # empty list is valid data


def test_empty_frame_is_error_for_non_list_dataset(ctx, stock, monkeypatch):
    import pandas as pd

    monkeypatch.setattr(akshare_stock, "fetch_profile", lambda code: pd.DataFrame())
    r = service.refresh_block(ctx, stock, "profile")
    assert r["status"] == "error" and "空结果" in r["error"]


def test_failed_refresh_records_error(ctx, stock, monkeypatch):
    def boom(code):
        raise ConnectionError("断网")

    monkeypatch.setattr(akshare_stock, "fetch_news", boom)
    r = service.refresh_block(ctx, stock, "news")
    assert r["status"] == "error" and "断网" in r["error"] and r["last_success_at"] is None
    row = ctx.conn.execute(
        "SELECT last_error FROM source_status WHERE source='archive:news:stock:600519'"
    ).fetchone()
    assert "断网" in row[0]
    # a fresh error is not retried on every read
    r = service.read_block(ctx, stock, "news")
    assert r["status"] == "error"
    assert service.join_all(1) == 0


def test_stale_block_returned_and_refreshed_in_background(ctx, stock, fake_fetch, clock):
    service.refresh_block(ctx, stock, "valuation")
    fake_fetch.clear()
    r = service.read_block(ctx, stock, "valuation")
    assert r["stale"] is False and fake_fetch == []

    clock["now"] = clock["now"] + timedelta(days=2)
    r = service.read_block(ctx, stock, "valuation")
    assert r["status"] == "ok" and r["stale"] is True and r["data"]
    service.join_all(10)
    assert fake_fetch == ["fetch_valuation"]
    # the background refresh stamped fetched_at with the same (frozen) Beijing clock
    assert service.is_stale(ctx, stock, "valuation") is False


def test_single_flight(ctx, stock, monkeypatch):
    gate = threading.Event()
    calls = []

    def slow(code):
        calls.append(code)
        gate.wait(5)
        import pandas as pd

        return pd.DataFrame({"company": ["x"]})

    monkeypatch.setattr(akshare_stock, "fetch_profile", slow)
    service.refresh_in_background(ctx, stock, "profile")
    service.refresh_in_background(ctx, stock, "profile")
    assert service.read_block(ctx, stock, "profile")["status"] == "loading"
    gate.set()
    service.join_all(10)
    assert calls == ["600519"]
    assert service.read_block(ctx, stock, "profile")["status"] == "ok"


def test_refresh_dropped_after_workspace_switch(ctx, stock, monkeypatch):
    workspaces.list_workspaces(ctx.data_root)  # creates personal + work
    started, release = threading.Event(), threading.Event()

    def gated(code):
        started.set()
        release.wait(5)
        import pandas as pd

        return pd.DataFrame({"company": ["x"]})

    monkeypatch.setattr(akshare_stock, "fetch_profile", gated)
    personal = ctx.conn
    service.refresh_in_background(ctx, stock, "profile")
    assert started.wait(5)
    ctx.switch_workspace("work")
    release.set()
    service.join_all(10)

    from panel.db import connect
    from panel.workspaces import workspace_dir

    for ws in ("personal", "work"):
        c = connect(workspace_dir(ctx.data_root, ws) / "app.db")
        try:
            assert _row(c, "stock", "600519", "profile") is None
            assert c.execute(
                "SELECT 1 FROM source_status WHERE source LIKE 'archive:%'"
            ).fetchone() is None
        finally:
            c.close()
    assert personal is not ctx.conn


def test_error_dropped_after_workspace_switch(ctx, stock, monkeypatch):
    workspaces.list_workspaces(ctx.data_root)
    started, release = threading.Event(), threading.Event()

    def gated(code):
        started.set()
        release.wait(5)
        raise ConnectionError("x")

    monkeypatch.setattr(akshare_stock, "fetch_profile", gated)
    monkeypatch.setattr(service, "RETRIES", 0)
    service.refresh_in_background(ctx, stock, "profile")
    assert started.wait(5)
    ctx.switch_workspace("work")
    release.set()
    service.join_all(10)
    assert ctx.conn.execute(
        "SELECT 1 FROM source_status WHERE source LIKE 'archive:%'"
    ).fetchone() is None


def test_guarded_put_and_error(ctx, conn):
    assert service.guarded_put(ctx, "personal", "stock", "600519", "quote", {"p": 1}, "tencent")
    assert store.get_block(conn, "stock", "600519", "quote").data == {"p": 1}
    assert source.last_success(conn, "archive:quote:stock:600519")
    assert not service.guarded_put(ctx, "work", "stock", "600519", "quote", {"p": 2}, "tencent")
    assert store.get_block(conn, "stock", "600519", "quote").data == {"p": 1}
    assert service.guarded_error(ctx, "personal", "tencent_quote", "boom")
    assert not service.guarded_error(ctx, "work", "other", "boom")
    assert conn.execute("SELECT 1 FROM source_status WHERE source='other'").fetchone() is None


def test_akshare_disabled_returns_error_with_last_success(ctx, stock, fake_fetch):
    from panel import settings_store

    service.refresh_block(ctx, stock, "news")
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"network.akshare_enabled": False})
        ctx.conn.execute("DELETE FROM datasets")
        ctx.conn.commit()
    fake_fetch.clear()
    r = service.refresh_block(ctx, stock, "news")
    assert r["status"] == "error" and r["error"] == "联网取数已在设置中关闭"
    assert r["last_success_at"] is not None and fake_fetch == []


def test_unknown_dataset_raises(ctx, stock):
    with pytest.raises(KeyError):
        service.read_block(ctx, stock, "nope")


def test_specs_registry():
    names = {k: [s.name for s in v] for k, v in datasets.SPECS.items()}
    assert names["stock"] == [
        "profile", "kline", "kline_60m", "kline_30m", "kline_15m", "kline_5m",
        "valuation", "financials", "news", "notices", "research",
    ]
    assert set(names["etf"]) == {
        "kline", "kline_60m", "kline_30m", "kline_15m", "kline_5m",
        "nav", "overview", "holdings", "industry", "announcements", "ranking",
    }
    assert set(names["fund"]) == {"nav", "overview", "ranking", "holdings", "industry", "announcements"}
    assert names["market"] == ["index_kline", "managers", "style_index"]
    spec = datasets.spec_for("stock", "kline")
    assert spec.daily and spec.max_age == timedelta(days=1)
    assert datasets.spec_for("stock", "research").max_age == timedelta(days=7)
    assert datasets.spec_for("fund", "research") is None
    minute = datasets.spec_for("stock", "kline_60m")
    assert minute is not None and minute.daily


def test_minute_age_uses_beijing_trading_session(cn_clock):
    from datetime import datetime

    spec = datasets.spec_for("stock", "kline_5m")
    cn_clock.now = datetime(2026, 10, 30, 10, 0)  # Friday morning session
    assert spec.current_max_age() == timedelta(minutes=5)
    cn_clock.now = datetime(2026, 10, 30, 12, 0)  # lunch break
    assert spec.current_max_age() == timedelta(days=1)
    cn_clock.now = datetime(2026, 10, 31, 10, 0)  # Saturday
    assert spec.current_max_age() == timedelta(days=1)
