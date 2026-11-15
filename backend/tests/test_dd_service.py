"""Due-diligence background service (fake gather / run, no network, no real key)."""

import json
import threading
import time

import pytest

from panel import secrets, settings_store
from panel.ai import guard
from panel.db import connect
from panel.dd import generate, repo, service
from panel.dd.sources import Gathered
from panel.workspaces import workspace_dir


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setattr(secrets, "get_api_key", lambda ws: "sk-test")


def _subject(ctx):
    ctx.ensure_connection()
    with ctx.lock:
        return repo.create_subject(ctx.conn, kind="manager", name="某管理人")["id"]


def _content(**extra):
    content = {
        "summary": {"text": "摘要[1]。", "checks": []},
        "summary_error": None,
        "parts": [],
        "checklists": {"materials": [], "questions": []},
        "consistency_done": True,
        "library_error": None,
        "library_refs": {1: {"item_id": 3, "page": 2}},
        "verification": {},
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "calls": 1, "cached_calls": 0},
    }
    content.update(extra)
    return content


def _patch(monkeypatch, run=None, gather=None):
    src = guard.Source(id=1, kind="数据", title="来源", time="2026-11-01", text="t")
    monkeypatch.setattr(
        service.sources, "gather",
        gather or (lambda ctx, sid, template, *, today: Gathered(subject={"kind": "manager"}, sources=[src])),
    )
    monkeypatch.setattr(service.generate, "run", run or (lambda ctx, g, t, **kw: _content()))


def _wait(ctx, sid, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = service.status(ctx, sid)
        if state["state"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("dd generation did not finish")


def _set_cap(ctx, cap):
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"llm.daily_token_cap": cap})


def test_estimate_confirm_threshold(ctx):
    sid = _subject(ctx)
    _set_cap(ctx, 0)
    assert service.estimate(ctx, sid) == {"used": 0, "estimate": 108300, "cap": 0, "confirm": False}
    _set_cap(ctx, 200000)
    assert service.estimate(ctx, sid)["confirm"] is True
    _set_cap(ctx, 300000)
    assert service.estimate(ctx, sid)["confirm"] is False
    assert generate.ESTIMATE_TOKENS == 108300


def test_generate_refused_without_key(ctx, monkeypatch):
    sid = _subject(ctx)
    _patch(monkeypatch)
    monkeypatch.setattr(secrets, "get_api_key", lambda ws: None)
    with pytest.raises(service.Unavailable) as exc:
        service.generate_in_background(ctx, sid, confirmed=True)
    assert "API Key" in str(exc.value)
    assert repo.list_reports(ctx.conn, sid) == []


def test_generate_needs_confirm(ctx, monkeypatch):
    sid = _subject(ctx)
    _patch(monkeypatch)
    _set_cap(ctx, 200000)
    with pytest.raises(service.NeedsConfirm):
        service.generate_in_background(ctx, sid, confirmed=False)
    assert repo.list_reports(ctx.conn, sid) == []
    assert service.generate_in_background(ctx, sid, confirmed=True) is not None
    assert _wait(ctx, sid)["state"] == "done"


def test_single_flight_per_subject(ctx, monkeypatch):
    sid = _subject(ctx)
    entered, release, calls = threading.Event(), threading.Event(), []

    def fake_run(ctx, g, t, **kw):
        calls.append(1)
        kw["on_progress"]("第 2 部分")
        entered.set()
        release.wait(5)
        return _content()

    _patch(monkeypatch, run=fake_run)
    rid = service.generate_in_background(ctx, sid, confirmed=True)
    assert isinstance(rid, int)
    assert entered.wait(5)
    assert service.generate_in_background(ctx, sid, confirmed=True) is None
    state = service.status(ctx, sid)
    assert state == {"state": "running", "report_id": rid, "progress": "第 2 部分", "message": None}
    release.set()
    assert _wait(ctx, sid)["state"] == "done"
    assert calls == [1]


def test_done_report_saved_and_archived(ctx, monkeypatch):
    sid = _subject(ctx)
    _patch(monkeypatch)
    rid = service.generate_in_background(ctx, sid, confirmed=True)
    state = _wait(ctx, sid)
    assert state["state"] == "done" and state["report_id"] == rid
    report = repo.get_report(ctx.conn, rid)
    assert report["status"] == "done"
    assert (report["prompt_tokens"], report["completion_tokens"]) == (100, 20)
    assert report["model"] == "deepseek-flash"
    assert report["sources"][0]["id"] == 1
    row = ctx.conn.execute("SELECT * FROM library_archive WHERE kind='dd'").fetchone()
    assert row["ref"] == f"{sid}:{rid}"
    assert row["title"].startswith("尽调 某管理人 ")
    payload = json.loads(row["payload_json"])
    assert payload["subject_id"] == sid and payload["report_id"] == rid
    assert "摘要[1]。" in payload["text"]
    assert payload["citations"][0]["id"] == 1 and payload["citations"][0]["page"] == 2


def test_error_report_is_not_archived(ctx, monkeypatch):
    sid = _subject(ctx)

    def boom(ctx, g, t, **kw):
        raise RuntimeError("secret text")

    _patch(monkeypatch, run=boom)
    rid = service.generate_in_background(ctx, sid, confirmed=True)
    state = _wait(ctx, sid)
    assert state == {"state": "error", "report_id": rid, "progress": None, "message": "尽调报告生成失败"}
    assert ctx.conn.execute("SELECT COUNT(*) FROM library_archive").fetchone()[0] == 0


def test_workspace_switch_discards_dd_report(ctx, monkeypatch):
    sid = _subject(ctx)
    switched, release = threading.Event(), threading.Event()

    def fake_run(ctx, g, t, **kw):
        ctx.switch_workspace("other")
        switched.set()
        release.wait(5)
        return _content()

    _patch(monkeypatch, run=fake_run)
    assert service.generate_in_background(ctx, sid, confirmed=True) is not None
    assert switched.wait(5)
    with service._runs_lock:
        thread = service._runs[("personal", sid)]["thread"]
    release.set()
    thread.join(5)
    assert not thread.is_alive()

    personal = connect(workspace_dir(ctx.data_root, "personal") / "app.db")
    other = connect(workspace_dir(ctx.data_root, "other") / "app.db")
    try:
        row = personal.execute("SELECT status FROM dd_reports").fetchone()
        assert row["status"] == "running"
        assert personal.execute("SELECT COUNT(*) FROM library_archive").fetchone()[0] == 0
        assert other.execute("SELECT COUNT(*) FROM dd_reports").fetchone()[0] == 0
        assert other.execute("SELECT COUNT(*) FROM library_archive").fetchone()[0] == 0
    finally:
        personal.close()
        other.close()


def test_stale_running_reported_as_interrupted(ctx):
    sid = _subject(ctx)
    with ctx.lock:
        rid = repo.insert_report(ctx.conn, sid, {
            "status": "running", "created_at": "2026-11-15 09:00:00", "template": {},
            "sources": [], "content": {},
        })
    assert service.status(ctx, sid) == {
        "state": "error", "report_id": rid, "progress": None, "message": service.STALE_RUNNING}


def test_idle_without_reports(ctx):
    sid = _subject(ctx)
    assert service.status(ctx, sid)["state"] == "idle"


def test_unknown_subject_raises_key_error(ctx, monkeypatch):
    ctx.ensure_connection()
    _patch(monkeypatch)
    with pytest.raises(KeyError):
        service.generate_in_background(ctx, 999, confirmed=True)


def test_old_versions_kept(ctx, monkeypatch):
    sid = _subject(ctx)
    _patch(monkeypatch)
    first = service.generate_in_background(ctx, sid, confirmed=True)
    assert _wait(ctx, sid)["state"] == "done"
    second = service.generate_in_background(ctx, sid, confirmed=True)
    assert _wait(ctx, sid)["state"] == "done"
    assert second != first
    assert {r["id"] for r in repo.list_reports(ctx.conn, sid)} == {first, second}
    assert repo.get_report(ctx.conn, first)["status"] == "done"
    refs = {r["ref"] for r in ctx.conn.execute("SELECT ref FROM library_archive WHERE kind='dd'")}
    assert refs == {f"{sid}:{first}", f"{sid}:{second}"}


def _store_params(ctx, **params):
    from panel import clock
    ctx.ensure_connection()
    with ctx.lock:
        ctx.conn.execute(
            "INSERT INTO templates (id, kind, name, params_json, builtin, updated_at)"
            " VALUES ('dd.fund', 'dd', '基金尽调', ?, 1, ?)",
            (json.dumps(params, ensure_ascii=False), clock.stamp()),
        )
        ctx.conn.commit()


def test_template_switches_reach_gather(ctx, monkeypatch):
    from panel.dd import public
    _store_params(ctx, include_library=False, include_holdings=False,
                  include_personnel_notices=False)
    searched, loaded = [], []
    monkeypatch.setattr(service.sources.search, "search_ctx",
                        lambda *a, **k: searched.append(1) or {"chunks": []})
    monkeypatch.setattr(public, "refresh_block",
                        lambda ctx, inst, name: loaded.append(name) or {"status": "error"})
    monkeypatch.setattr(service.generate, "run", lambda ctx, g, t, **kw: _content())
    with ctx.lock:
        cur = ctx.conn.execute(
            "INSERT INTO instruments (kind, code, name) VALUES ('fund','110011','测试基金')")
        ctx.conn.commit()
        pub = repo.create_subject(ctx.conn, kind="public", name="测试基金",
                                  instrument_id=cur.lastrowid)["id"]
    mgr = _subject(ctx)
    for sid in (mgr, pub):
        assert service.generate_in_background(ctx, sid, confirmed=True) is not None
        assert _wait(ctx, sid)["state"] == "done"
    assert searched == []
    assert not {"holdings", "industry", "announcements"} & set(loaded)
    assert "nav" in loaded
