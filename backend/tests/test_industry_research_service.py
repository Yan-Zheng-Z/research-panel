"""Industry research background service (fake gather / run / resolve, no network, no key)."""

import json
import threading
import time

import pytest

from panel import secrets, settings_store
from panel.ai import guard
from panel.data.source import DataUnavailable
from panel.db import connect
from panel.industry_research import generate, repo, service
from panel.industry_research.sources import Gathered
from panel.workspaces import workspace_dir


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setattr(secrets, "get_api_key", lambda ws: "sk-test")
    monkeypatch.setattr(service.industry_service, "industry_names", lambda ctx: ["半导体", "银行"])


def _content():
    return {
        "summary": {"title": "摘要", "text": "摘要[1]。", "checks": []},
        "summary_error": None,
        "parts": [{"key": "1", "title": "产业链", "points": [
            {"id": "1-2", "title": "成本与价格传导", "status": "missing", "text": None,
             "reason": "无资料", "missing": None, "consistency": None}]}],
        "checklists": {"materials": [{"point": "1-2", "text": "原材料价格", "note": None}]},
        "consistency_done": True,
        "library_error": None,
        "library_refs": {1: {"item_id": 3, "page": 2}},
        "verification": {},
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "calls": 1, "cached_calls": 0},
    }


def _patch(monkeypatch, run=None, gather=None):
    src = guard.Source(id=1, kind="数据", title="来源", time="2026-11-01", text="t")
    monkeypatch.setattr(
        service.sources, "gather",
        gather or (lambda ctx, kind, target, params, *, today, resolved=None:
                   Gathered(subject={"kind": kind, "target": target, "name": target},
                            sources=[src])),
    )
    monkeypatch.setattr(service.generate, "run", run or (lambda ctx, g, t, **kw: _content()))


def _instrument(ctx, kind, code, name):
    ctx.ensure_connection()
    with ctx.lock:
        cur = ctx.conn.execute(
            "INSERT INTO instruments (kind, code, name) VALUES (?, ?, ?)", (kind, code, name))
        ctx.conn.commit()
        return str(cur.lastrowid)


def _wait(ctx, kind, target, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = service.status(ctx, kind, target)
        if state["state"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("industry generation did not finish")


def test_generate_saves_version_and_archive(ctx, monkeypatch):
    ctx.ensure_connection()
    _patch(monkeypatch)
    rid = service.generate_in_background(ctx, "industry", "半导体", confirmed=True)
    state = _wait(ctx, "industry", "半导体")
    assert state["state"] == "done" and state["report_id"] == rid
    report = repo.get_report(ctx.conn, rid)
    assert report["status"] == "done"
    assert (report["prompt_tokens"], report["completion_tokens"]) == (100, 20)
    row = ctx.conn.execute("SELECT * FROM library_archive WHERE kind='industry'").fetchone()
    assert row["ref"] == f"industry:半导体:{rid}"
    assert row["title"] == "半导体 行业研究"
    payload = json.loads(row["payload_json"])
    assert "摘要[1]。" in payload["text"] and payload["report_id"] == rid
    assert payload["citations"][0]["id"] == 1 and payload["citations"][0]["page"] == 2


def test_second_generate_while_running_returns_none(ctx, monkeypatch):
    ctx.ensure_connection()
    entered, release = threading.Event(), threading.Event()

    def fake_run(ctx, g, t, **kw):
        kw["on_progress"]("第 2 部分")
        entered.set()
        release.wait(5)
        return _content()

    _patch(monkeypatch, run=fake_run)
    rid = service.generate_in_background(ctx, "industry", "半导体", confirmed=True)
    assert isinstance(rid, int) and entered.wait(5)
    assert service.generate_in_background(ctx, "industry", "半导体", confirmed=True) is None
    assert service.status(ctx, "industry", "半导体") == {
        "state": "running", "report_id": rid, "progress": "第 2 部分", "error": None}
    release.set()
    assert _wait(ctx, "industry", "半导体")["state"] == "done"


def test_needs_confirm_over_half_cap(ctx, monkeypatch):
    ctx.ensure_connection()
    _patch(monkeypatch)
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"llm.daily_token_cap": 150000})
    est = service.estimate(ctx, "industry", "半导体")
    assert est == {"used": 0, "cap": 150000, "estimate": 91800, "needs_confirm": True}
    with pytest.raises(service.NeedsConfirm):
        service.generate_in_background(ctx, "industry", "半导体", confirmed=False)
    assert repo.list_reports(ctx.conn, "industry", "半导体") == []
    assert service.generate_in_background(ctx, "industry", "半导体", confirmed=True) is not None
    assert _wait(ctx, "industry", "半导体")["state"] == "done"
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"llm.daily_token_cap": 0})
    assert service.estimate(ctx, "fund", "1")["needs_confirm"] is False
    assert service.estimate(ctx, "fund", "1")["estimate"] == generate.ESTIMATE["fund"]


def test_unavailable_without_key(ctx, monkeypatch):
    ctx.ensure_connection()
    _patch(monkeypatch)
    monkeypatch.setattr(secrets, "get_api_key", lambda ws: None)
    with pytest.raises(service.Unavailable) as exc:
        service.generate_in_background(ctx, "industry", "半导体", confirmed=True)
    assert "API Key" in str(exc.value)
    assert repo.list_reports(ctx.conn, "industry", "半导体") == []


def test_stock_without_industry_fails_report(ctx, monkeypatch):
    target = _instrument(ctx, "stock", "600000", "某银行")
    _patch(monkeypatch)
    monkeypatch.setattr(service.resolve, "stock_industry",
                        lambda ctx, code, *, names: {"industry": None, "candidates": names})
    rid = service.generate_in_background(ctx, "stock", target, confirmed=True)
    state = _wait(ctx, "stock", target)
    assert state == {"state": "error", "report_id": rid, "progress": None,
                     "error": "请先选择所属行业"}
    assert ctx.conn.execute("SELECT COUNT(*) FROM library_archive").fetchone()[0] == 0


def test_stock_uses_remembered_industry(ctx, monkeypatch):
    target = _instrument(ctx, "stock", "600000", "某银行")
    with ctx.lock:
        repo.set_stock_industry(ctx.conn, "600000", "银行", "user")
    seen = {}

    def gather(ctx, kind, target, params, *, today, resolved=None):
        seen["resolved"] = resolved
        return Gathered(subject={"kind": kind}, sources=[])

    _patch(monkeypatch, gather=gather)
    monkeypatch.setattr(service.resolve, "stock_industry",
                        lambda *a, **k: pytest.fail("should use remembered mapping"))
    service.generate_in_background(ctx, "stock", target, confirmed=True)
    assert _wait(ctx, "stock", target)["state"] == "done"
    assert seen["resolved"] == {"industry": "银行"}
    row = ctx.conn.execute("SELECT title FROM library_archive").fetchone()
    assert row["title"] == "某银行 行业研究"


def test_fund_without_industries_fails(ctx, monkeypatch):
    target = _instrument(ctx, "fund", "110011", "某基金")
    _patch(monkeypatch)
    monkeypatch.setattr(service.resolve, "fund_industries",
                        lambda ctx, code, *, names, today: {"industries": [], "unmatched": []})
    service.generate_in_background(ctx, "fund", target, confirmed=True)
    state = _wait(ctx, "fund", target)
    assert state["state"] == "error" and state["error"] == "前十大持仓都没有对应到同花顺行业"


def test_fund_holdings_unavailable_reports_reason(ctx, monkeypatch):
    target = _instrument(ctx, "fund", "110011", "某基金")
    _patch(monkeypatch)

    def boom(ctx, code, *, names, today):
        raise DataUnavailable("基金持仓", "接口超时")

    monkeypatch.setattr(service.resolve, "fund_industries", boom)
    service.generate_in_background(ctx, "fund", target, confirmed=True)
    assert _wait(ctx, "fund", target)["error"] == "接口超时"


def test_unexpected_error_hides_text(ctx, monkeypatch):
    ctx.ensure_connection()

    def boom(ctx, g, t, **kw):
        raise RuntimeError("secret prompt text")

    _patch(monkeypatch, run=boom)
    service.generate_in_background(ctx, "industry", "半导体", confirmed=True)
    state = _wait(ctx, "industry", "半导体")
    assert state["error"] == "行业研究报告生成失败"
    assert ctx.conn.execute("SELECT COUNT(*) FROM library_archive").fetchone()[0] == 0


def test_workspace_switch_discards_report(ctx, monkeypatch):
    ctx.ensure_connection()
    switched, release = threading.Event(), threading.Event()

    def fake_run(ctx, g, t, **kw):
        ctx.switch_workspace("other")
        switched.set()
        release.wait(5)
        return _content()

    _patch(monkeypatch, run=fake_run)
    assert service.generate_in_background(ctx, "industry", "半导体", confirmed=True) is not None
    assert switched.wait(5)
    with service._runs_lock:
        thread = service._runs[("personal", "industry", "半导体")]["thread"]
    release.set()
    thread.join(5)
    assert not thread.is_alive()

    personal = connect(workspace_dir(ctx.data_root, "personal") / "app.db")
    other = connect(workspace_dir(ctx.data_root, "other") / "app.db")
    try:
        assert personal.execute("SELECT status FROM industry_reports").fetchone()["status"] == "running"
        assert personal.execute("SELECT COUNT(*) FROM library_archive").fetchone()[0] == 0
        assert other.execute("SELECT COUNT(*) FROM industry_reports").fetchone()[0] == 0
        assert other.execute("SELECT COUNT(*) FROM library_archive").fetchone()[0] == 0
    finally:
        personal.close()
        other.close()


def test_stale_running_shows_interrupted(ctx):
    ctx.ensure_connection()
    with ctx.lock:
        rid = repo.insert_report(ctx.conn, "industry", "半导体", {
            "status": "running", "created_at": "2026-11-15 09:00:00", "template": {},
            "sources": [], "content": {}})
    assert service.status(ctx, "industry", "半导体") == {
        "state": "error", "report_id": rid, "progress": None, "error": "上次生成被中断"}
    assert service.status(ctx, "industry", "银行")["state"] == "idle"


def test_estimate_unknown_kind_raises_value_error(ctx):
    with pytest.raises(ValueError, match="对象类型无效"):
        service.estimate(ctx, "bogus", "x")
