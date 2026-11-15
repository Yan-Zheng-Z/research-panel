"""Midday / close report API and cross-kind archive tests."""

import pytest

from panel import settings_store
from panel.briefing import archive, repo, report_service, reports_repo

DAY = "2030-01-02"  # a Wednesday


@pytest.fixture(autouse=True)
def _frozen(cn_clock):
    cn_clock.now = cn_clock.now.replace(year=2030, month=1, day=2, hour=11, minute=40)


def _record(day=DAY, status="done"):
    return {
        "status": status,
        "created_at": f"{day}T11:40:00",
        "window_start": f"{day}T00:00:00",
        "window_end": f"{day}T11:40:00",
        "model": "deepseek-flash",
        "prompt_tokens": 1,
        "completion_tokens": 1,
        "template": {"id": "briefing", "params": {}},
        "sources": [],
        "content": {
            "verification": {"total": 0, "verified": 0, "unverified": 0},
            "highlights": {"items": [], "error": None, "consistency_done": False},
        },
        "error": None,
    }


def _seed(ctx, kind, day=DAY, **kw):
    ctx.ensure_connection()
    with ctx.lock:
        reports_repo.save(ctx.conn, day, kind, _record(day, **kw))


def test_reports_api_unknown_kind_404(client):
    for r in (
        client.get("/api/reports", params={"kind": "noon"}),
        client.get(f"/api/reports/noon/{DAY}"),
        client.post(f"/api/reports/noon/{DAY}/generate"),
        client.get(f"/api/reports/noon/{DAY}/status"),
        client.delete(f"/api/reports/noon/{DAY}"),
        client.post(f"/api/reports/noon/{DAY}/archive"),
    ):
        assert r.status_code == 404
        assert "没有这类报告" in r.text


def test_list_and_get(ctx, client):
    _seed(ctx, "midday", "2030-01-01")
    _seed(ctx, "midday")
    _seed(ctx, "close")
    days = client.get("/api/reports", params={"kind": "midday"}).json()["days"]
    assert [d["day"] for d in days] == [DAY, "2030-01-01"]
    assert set(days[0]) == {"day", "status", "created_at", "verification"}
    got = client.get(f"/api/reports/midday/{DAY}")
    assert got.status_code == 200 and got.json()["kind"] == "midday"
    assert client.get("/api/reports/close/2030-01-01").status_code == 404


def test_generate_rejects_other_day(client):
    r = client.post("/api/reports/midday/2030-01-01/generate")
    assert r.status_code == 422
    assert "只能生成今天的报告" in r.text


def test_generate_rejects_non_trading_day(client, cn_clock):
    cn_clock.now = cn_clock.now.replace(day=5)  # Saturday
    r = client.post("/api/reports/midday/2030-01-05/generate")
    assert r.status_code == 422
    assert "今天休市" in r.text


def test_generate_rejects_when_network_disabled(ctx, client):
    ctx.ensure_connection()
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"network.akshare_enabled": False})
    r = client.post(f"/api/reports/midday/{DAY}/generate")
    assert r.status_code == 422
    assert "联网取数已在设置中关闭" in r.text


def test_generate_accepted_and_status(client, monkeypatch):
    monkeypatch.setattr(report_service, "generate_in_background", lambda ctx, day, kind, reason: True)
    r = client.post(f"/api/reports/close/{DAY}/generate")
    assert r.status_code == 202 and r.json() == {"started": True}
    assert client.get(f"/api/reports/close/{DAY}/status").json()["state"] == "idle"


def test_delete_then_get_404(ctx, client):
    _seed(ctx, "close")
    assert client.delete(f"/api/reports/close/{DAY}").json() == {"ok": True}
    assert client.get(f"/api/reports/close/{DAY}").status_code == 404
    assert client.delete(f"/api/reports/close/{DAY}").status_code == 404
    assert report_service.is_deleted("personal", DAY, "close")


def test_delete_and_archive_refused_while_generating(ctx, client):
    _seed(ctx, "midday", status="running")
    with report_service._runs_lock:
        report_service._runs[("personal", DAY, "midday")] = {"started_at": "x", "thread": None}
    try:
        assert client.delete(f"/api/reports/midday/{DAY}").status_code == 409
        assert client.post(f"/api/reports/midday/{DAY}/archive").status_code == 409
    finally:
        with report_service._runs_lock:
            report_service._runs.pop(("personal", DAY, "midday"), None)


def test_archive_restore_midday(ctx, client):
    _seed(ctx, "midday")
    item = client.post(f"/api/reports/midday/{DAY}/archive").json()
    assert item["kind"] == "midday" and item["title"] == f"午报 {DAY}"
    assert client.get("/api/reports", params={"kind": "midday"}).json()["days"] == []
    listed = client.get("/api/library/archive", params={"kind": "midday"}).json()
    assert [i["kind"] for i in listed] == ["midday"]

    restored = client.post(f"/api/library/archive/{item['id']}/restore")
    assert restored.status_code == 200
    days = client.get("/api/reports", params={"kind": "midday"}).json()["days"]
    assert [d["day"] for d in days] == [DAY]
    assert client.get("/api/library/archive", params={"kind": "midday"}).json() == []


def test_restore_conflict_and_permanent_remove(ctx, client):
    _seed(ctx, "close")
    aid = client.post(f"/api/reports/close/{DAY}/archive").json()["id"]
    _seed(ctx, "close")
    conflict = client.post(f"/api/library/archive/{aid}/restore")
    assert conflict.status_code == 409 and "当天已有复盘" in conflict.text
    client.delete(f"/api/reports/close/{DAY}")
    with ctx.lock:
        ctx.conn.execute(
            "INSERT INTO market_report_versions (day, kind, archived_at, payload_json)"
            " VALUES (?, 'close', 'x', '{}')",
            (DAY,),
        )
        ctx.conn.commit()
    assert client.delete(f"/api/library/archive/{aid}").json() == {"ok": True}
    with ctx.lock:
        assert ctx.conn.execute("SELECT COUNT(*) FROM market_report_versions").fetchone()[0] == 0


def test_archive_area_lists_all_kinds(ctx, client):
    ctx.ensure_connection()
    with ctx.lock:
        repo.save(ctx.conn, DAY, _record())
    _seed(ctx, "midday")
    _seed(ctx, "close")
    assert client.post(f"/api/briefings/{DAY}/archive").status_code == 200
    assert client.post(f"/api/reports/midday/{DAY}/archive").status_code == 200
    assert client.post(f"/api/reports/close/{DAY}/archive").status_code == 200
    kinds = {i["kind"]: i["title"] for i in client.get("/api/library/archive").json()}
    assert kinds == {
        "briefing": f"晨报 {DAY}",
        "midday": f"午报 {DAY}",
        "close": f"复盘 {DAY}",
    }
    assert set(archive.KINDS) == {"briefing", "midday", "close", "weekly", "monthly", "dd", "industry"}
