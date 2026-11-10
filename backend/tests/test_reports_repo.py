from panel.briefing import reports_repo as rr


def _rec(status="done", text="x"):
    return {
        "status": status,
        "created_at": "2026-11-04 12:00:00",
        "window_start": "2026-11-04 09:00:00",
        "window_end": "2026-11-04 12:00:00",
        "model": "deepseek-flash",
        "prompt_tokens": 1,
        "completion_tokens": 2,
        "template": {"a": 1},
        "sources": [],
        "content": {"text": text},
        "error": None,
    }


def _versions(conn):
    return conn.execute("SELECT COUNT(*) FROM market_report_versions").fetchone()[0]


def test_save_get_roundtrip(conn):
    rr.save(conn, "2026-11-04", "midday", _rec())
    got = rr.get(conn, "2026-11-04", "midday")
    assert got["kind"] == "midday"
    assert got["day"] == "2026-11-04"
    assert got["content"] == {"text": "x"}
    assert rr.get(conn, "2026-11-04", "close") is None
    assert rr.list_days(conn, "midday")[0]["day"] == "2026-11-04"
    assert rr.list_days(conn, "close") == []


def test_resave_archives_previous_version(conn):
    rr.save(conn, "2026-11-04", "midday", _rec("running"))
    rr.save(conn, "2026-11-04", "midday", _rec("done", "a"))
    assert _versions(conn) == 0
    rr.save(conn, "2026-11-04", "midday", _rec("done", "b"))
    assert _versions(conn) == 1
    assert rr.get(conn, "2026-11-04", "midday")["content"] == {"text": "b"}


def test_delete_removes_versions(conn):
    rr.save(conn, "2026-11-04", "close", _rec())
    rr.save(conn, "2026-11-04", "close", _rec(text="y"))
    assert _versions(conn) == 1
    assert rr.delete(conn, "2026-11-04", "close") is True
    assert rr.get(conn, "2026-11-04", "close") is None
    assert _versions(conn) == 0
    assert rr.delete(conn, "2026-11-04", "close") is False


def test_latest_snapshot_before_day(conn):
    rr.add_snapshot(conn, "2026-11-02", "midday", {"v": 2})
    rr.add_snapshot(conn, "2026-11-03", "midday", {"v": 3})
    rr.add_snapshot(conn, "2026-11-03", "midday", {"v": 33})
    rr.add_snapshot(conn, "2026-11-04", "midday", {"v": 4})
    assert rr.latest_snapshot(conn, "midday", "2026-11-04") == ("2026-11-03", {"v": 33})
    assert rr.latest_snapshot(conn, "midday", "2026-11-02") is None
    assert rr.latest_snapshot(conn, "close", "2026-11-04") is None


def test_snapshots_append_only(conn):
    rr.add_snapshot(conn, "2026-11-04", "midday", {"v": 1})
    rr.add_snapshot(conn, "2026-11-04", "midday", {"v": 2})
    assert conn.execute("SELECT COUNT(*) FROM market_snapshots").fetchone()[0] == 2


def test_snapshots_since_one_per_day_desc(conn):
    rr.add_snapshot(conn, "2026-11-01", "midday", {"v": 1})
    rr.add_snapshot(conn, "2026-11-03", "midday", {"v": 3})
    rr.add_snapshot(conn, "2026-11-03", "midday", {"v": 33})
    rr.add_snapshot(conn, "2026-11-04", "midday", {"v": 4})
    assert rr.snapshots_since(conn, "midday", "2026-11-03") == [
        ("2026-11-04", {"v": 4}),
        ("2026-11-03", {"v": 33}),
    ]


def test_reports_kinds_include_weekly_monthly():
    assert "weekly" in rr.KINDS and "monthly" in rr.KINDS
    assert rr.NAMES["weekly"] == "周报" and rr.NAMES["monthly"] == "月报"
