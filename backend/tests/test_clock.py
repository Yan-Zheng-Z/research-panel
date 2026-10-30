"""Ruling P14: every stored timestamp and every comparison uses one Beijing clock."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from panel import clock
from panel.archive import service as archive_service
from panel.data import source, store
from panel.docs import repo as drepo
from panel.instruments import repo as irepo
from panel.ledger import repo as lrepo
from panel.ledger.positions import Tx
from panel.market import calendar as cal


def test_clock_is_beijing_whatever_the_machine_zone(monkeypatch):
    # 2030-01-02 14:30 UTC = 22:30 Beijing = 2030-01-03 01:30 in Sydney (AEDT)
    monkeypatch.setattr(
        clock, "_utcnow", lambda: datetime(2030, 1, 2, 14, 30, tzinfo=timezone.utc)
    )
    assert clock.now_cn() == datetime(2030, 1, 2, 22, 30)
    assert clock.now_cn().tzinfo is None
    assert clock.today_cn() == date(2030, 1, 2)
    assert clock.stamp() == "2030-01-02T22:30:00"
    assert clock.now_cn_aware().utcoffset() == timedelta(hours=8)


def test_to_cn_reads_naive_as_beijing():
    assert clock.to_cn(datetime(2030, 1, 2, 9, 0)) == datetime(2030, 1, 2, 9, 0, tzinfo=clock.CN_TZ)
    aware = datetime(2030, 1, 2, 1, 0, tzinfo=timezone.utc)
    assert clock.to_cn(aware).hour == 9


def test_stored_stamps_are_beijing(conn, tmp_path, cn_clock):
    want = "2030-01-02T21:30:00"
    assert store.put_block(conn, "stock", "600519", "profile", [1], "x") == want
    source.mark_success(conn, "s1")
    source.mark_error(conn, "s2", "boom")
    row = conn.execute(
        "SELECT a.last_success_at, b.last_error_at FROM source_status a, source_status b"
        " WHERE a.source='s1' AND b.source='s2'"
    ).fetchone()
    assert tuple(row) == (want, want)

    iid = irepo.add_instrument(conn, "stock", "600519", "贵州茅台", "SH")
    irepo.add_watch(conn, iid)
    assert conn.execute("SELECT added_at FROM watchlist").fetchone()[0] == want

    assert drepo.save_note(conn, iid, "<p>x</p>")["updated_at"] == want
    doc = drepo.save_file(conn, tmp_path, iid, "other", "a", "a.txt", b"hi")
    assert doc["created_at"] == want

    acc = lrepo.add_account(conn, "A")["id"]
    tx_id = lrepo.add_tx(conn, iid, acc, Tx("BUY", date(2030, 1, 2), Decimal("1"), Decimal("1")))
    assert lrepo.get_tx(conn, tx_id)["created_at"] == want


def test_staleness_uses_beijing_clock(conn, cn_clock):
    store.put_block(conn, "stock", "600519", "valuation", [1], "x")
    fetched = store.get_block(conn, "stock", "600519", "valuation").fetched_at
    cn_clock.now += timedelta(hours=23)
    assert archive_service._older_than(fetched, timedelta(days=1)) is False
    cn_clock.now += timedelta(hours=2)
    assert archive_service._older_than(fetched, timedelta(days=1)) is True


def test_calendar_age_uses_beijing_clock(conn, cn_clock, monkeypatch):
    import pandas as pd

    calls = []

    def fake(conn, src, fn, settings=None, lock=None):
        calls.append(1)
        return pd.DataFrame({"trade_date": ["2030-01-02"]})

    monkeypatch.setattr(cal, "call_source", fake)
    store.put_block(conn, "market", "", "trade_calendar", ["2030-01-02"], "x")
    cn_clock.now += timedelta(days=29, hours=23)
    cal.refresh_calendar(conn, {})
    assert calls == []
    cn_clock.now += timedelta(days=1, hours=2)
    cal.refresh_calendar(conn, {})
    assert calls == [1]


def test_universe_done_today_and_cooldown_use_beijing_clock(conn, cn_clock):
    source.mark_success(conn, irepo.UNIVERSE_SOURCE)  # 2030-01-02 21:30 Beijing
    cn_clock.now = datetime(2030, 1, 2, 23, 59)  # already 01-03 in Sydney
    assert irepo._done_today(conn, None) is True
    cn_clock.now = datetime(2030, 1, 3, 0, 1)
    assert irepo._done_today(conn, None) is False

    source.mark_error(conn, irepo.UNIVERSE_SOURCE, "x", at=clock.stamp())
    cn_clock.now += timedelta(minutes=4)
    assert irepo._in_cooldown(conn, None) is True
    cn_clock.now += timedelta(minutes=2)
    assert irepo._in_cooldown(conn, None) is False
