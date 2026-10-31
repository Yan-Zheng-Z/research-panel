"""Briefing persistence and background-service tests (no network, no real key)."""

import threading
import time
from datetime import datetime

import pytest

from panel import secrets, settings_store
from panel.ai import guard
from panel.briefing import repo, service
from panel.briefing.collect import Collected, HoldingBlock
from panel.briefing.generate import run
from panel.db import connect
from panel.llm import client as llm_client
from panel.llm.client import ChatResult
from panel.workspaces import workspace_dir

NOW = datetime(2026, 10, 30, 8, 30)


@pytest.fixture
def llm_ctx(ctx, fake_keyring):
    ctx.ensure_connection()
    with ctx.lock:
        secrets.set_api_key(ctx.workspace_id, "sk-test-000000000000")
    return ctx


def _content():
    return {
        "highlights": {"items": [], "error": None, "consistency_done": False},
        "holdings": [],
        "macro": {"items": [], "error": None},
        "overnight": {"items": [], "error": None},
        "market_news": {"items": [], "error": None},
        "verification": {"total": 0, "verified": 0, "unverified": 0},
        "omitted": {"classify": 0, "highlights": 0, "review": 0},
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "calls": 1,
            "cached_calls": 0,
        },
    }


def _empty_collected():
    return Collected(
        window_start=datetime(2026, 10, 29, 15, 0),
        window_end=NOW,
        sources=[],
    )


def _record(status="done", content=None, error=None):
    return {
        "status": status,
        "created_at": "2026-10-30T08:30:00",
        "window_start": "2026-10-29T15:00:00",
        "window_end": "2026-10-30T08:30:00",
        "model": "deepseek-flash",
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "template": {"id": "briefing", "params": {"highlight_count": 4}},
        "sources": [{"id": 1, "kind": "news", "title": "t"}],
        "content": content or _content(),
        "error": error,
    }


def _wait_state(ctx, day, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = service.status(ctx, day)
        if state["state"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("briefing generation did not finish")


def test_regenerate_archives_previous_version(ctx):
    ctx.ensure_connection()
    with ctx.lock:
        repo.save(ctx.conn, "2026-10-30", _record(content={**_content(), "v": 1}))
        repo.save(ctx.conn, "2026-10-30", _record(content={**_content(), "v": 2}))
        versions = ctx.conn.execute(
            "SELECT day, payload_json FROM briefing_versions"
        ).fetchall()
        current = repo.get(ctx.conn, "2026-10-30")
    assert len(versions) == 1
    assert versions[0]["day"] == "2026-10-30"
    assert '"v": 1' in versions[0]["payload_json"]
    assert current["content"]["v"] == 2
    assert current["status"] == "done"


def test_single_flight_generation(ctx, monkeypatch):
    ctx.ensure_connection()
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def fake_gather(ctx, now):
        return _empty_collected()

    def fake_generate(ctx, collected, template, settings, api_key, **kwargs):
        calls.append(1)
        entered.set()
        release.wait(5)
        return _content()

    monkeypatch.setattr(service.collect, "gather", fake_gather)
    monkeypatch.setattr(service.generate, "run", fake_generate)

    first = service.generate_in_background(ctx, "2026-10-30", "manual")
    assert first is True
    assert entered.wait(5)
    second = service.generate_in_background(ctx, "2026-10-30", "auto")
    assert second is False
    assert service.status(ctx, "2026-10-30")["state"] == "running"
    release.set()
    assert _wait_state(ctx, "2026-10-30")["state"] == "done"
    assert calls == [1]


def test_generation_dropped_after_workspace_switch(ctx, monkeypatch):
    ctx.ensure_connection()
    switched = threading.Event()
    release = threading.Event()

    def fake_gather(ctx, now):
        return _empty_collected()

    def fake_generate(ctx, collected, template, settings, api_key, **kwargs):
        ctx.switch_workspace("other")
        switched.set()
        release.wait(5)
        return _content()

    monkeypatch.setattr(service.collect, "gather", fake_gather)
    monkeypatch.setattr(service.generate, "run", fake_generate)

    assert service.generate_in_background(ctx, "2026-10-30", "auto") is True
    assert switched.wait(5)
    with service._runs_lock:
        thread = service._runs[("personal", "2026-10-30")]["thread"]
    release.set()
    thread.join(5)
    assert not thread.is_alive()

    personal = connect(workspace_dir(ctx.data_root, "personal") / "app.db")
    other = connect(workspace_dir(ctx.data_root, "other") / "app.db")
    try:
        old = personal.execute(
            "SELECT status FROM briefings WHERE day='2026-10-30'"
        ).fetchone()
        assert old is not None and old["status"] == "running"
        assert other.execute("SELECT COUNT(*) FROM briefings").fetchone()[0] == 0
    finally:
        personal.close()
        other.close()


def test_template_validation(ctx):
    ctx.ensure_connection()
    with ctx.lock:
        default = repo.get_template(ctx.conn, "briefing")
        assert default["id"] == "briefing"
        assert default["params"] == {
            "highlight_count": 4,
            "tone": "简洁、客观，面向证券研究员",
            "focus": "持仓标的的风险与机会",
            "extra": "",
            "model": None,
        }
        for bad in (6, 2, "4", True):
            with pytest.raises(repo.TemplateError) as error:
                repo.save_template(ctx.conn, {"highlight_count": bad})
            assert error.value.field == "highlight_count"
        with pytest.raises(repo.TemplateError) as error:
            repo.save_template(ctx.conn, {"tone": "口" * 501})
        assert error.value.field == "tone"
        with pytest.raises(repo.TemplateError) as error:
            repo.save_template(ctx.conn, {"focus": "重" * 501})
        assert error.value.field == "focus"
        with pytest.raises(repo.TemplateError) as error:
            repo.save_template(ctx.conn, {"extra": "补" * 501})
        assert error.value.field == "extra"

        saved = repo.save_template(ctx.conn, {"highlight_count": 5, "tone": "克制"})
        assert saved["params"]["highlight_count"] == 5
        assert saved["params"]["tone"] == "克制"
        assert saved["params"]["focus"] == default["params"]["focus"]
        reset = repo.reset_template(ctx.conn)
        assert reset["params"] == default["params"]


def test_regenerate_reuses_cache(llm_ctx, monkeypatch):
    calls = []

    class Fake:
        def __call__(self, settings, api_key, messages, **kwargs):
            calls.append(1)
            user = messages[-1]["content"]
            if "重要程度" in user:
                ids = [int(n) for n in __import__("re").findall(r"【资料 (\d+)】", user)]
                return ChatResult(
                    text=__import__("json").dumps(
                        [
                            {"source": sid, "importance": "重要", "impact": f"影响[{sid}]"}
                            for sid in ids
                        ],
                        ensure_ascii=False,
                    ),
                    model="deepseek-flash",
                    served_model="deepseek-flash",
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            if "今日要点" in user:
                return ChatResult(
                    text='[{"text": "要点[1]"}]',
                    model="deepseek-flash",
                    served_model="deepseek-flash",
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            return ChatResult(
                text='[{"index": 1, "consistent": true, "reason": "一致"}]',
                model="deepseek-flash",
                served_model="deepseek-flash",
                prompt_tokens=10,
                completion_tokens=5,
            )

    monkeypatch.setattr(llm_client, "chat", Fake())
    source = guard.Source(
        id=1,
        kind="news",
        title="【贵州茅台】业绩",
        time="2026-10-30 07:00",
        text="营业收入 120000000",
    )
    collected = Collected(
        window_start=datetime(2026, 10, 29, 15, 0),
        window_end=NOW,
        sources=[source],
        holdings=[
            HoldingBlock(
                {"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"},
                "持仓",
                [source],
            )
        ],
    )
    with llm_ctx.lock:
        settings = settings_store.get_all(llm_ctx.conn)
    template = {
        "id": "briefing",
        "params": {
            "highlight_count": 4,
            "tone": "",
            "focus": "",
            "extra": "",
            "model": None,
        },
    }

    first = run(llm_ctx, collected, template, settings, "sk-test-000000000000")
    first_calls = len(calls)
    assert first_calls == 3
    assert first["usage"]["cached_calls"] == 0

    second = run(llm_ctx, collected, template, settings, "sk-test-000000000000")
    assert len(calls) == first_calls  # every identical request was served by the cache
    assert second["usage"]["cached_calls"] == 3
    assert second["usage"]["prompt_tokens"] == 0


def test_service_regenerate_archives_previous(ctx, monkeypatch):
    ctx.ensure_connection()
    counter = {"n": 0}
    monkeypatch.setattr(service.collect, "gather", lambda ctx, now: _empty_collected())

    def fake_generate(ctx, collected, template, settings, api_key, **kwargs):
        counter["n"] += 1
        content = _content()
        content["v"] = counter["n"]
        return content

    monkeypatch.setattr(service.generate, "run", fake_generate)

    assert service.generate_in_background(ctx, "2026-10-30", "manual") is True
    assert _wait_state(ctx, "2026-10-30")["state"] == "done"
    assert repo.get(ctx.conn, "2026-10-30")["content"]["v"] == 1

    assert service.generate_in_background(ctx, "2026-10-30", "manual") is True
    assert _wait_state(ctx, "2026-10-30")["state"] == "done"
    with ctx.lock:
        current = repo.get(ctx.conn, "2026-10-30")
        versions = ctx.conn.execute(
            "SELECT payload_json FROM briefing_versions WHERE day=?", ("2026-10-30",)
        ).fetchall()
    assert current["content"]["v"] == 2
    assert len(versions) == 1
    assert '"v": 1' in versions[0]["payload_json"]


def test_single_flight_during_placeholder_write(ctx, monkeypatch):
    ctx.ensure_connection()
    entered = threading.Event()
    release = threading.Event()
    real_save = service.repo.save

    def blocking_save(conn, day, record, **kwargs):
        if record.get("status") == "running":
            entered.set()
            assert release.wait(5)
        return real_save(conn, day, record, **kwargs)

    monkeypatch.setattr(service.repo, "save", blocking_save)
    monkeypatch.setattr(service.collect, "gather", lambda ctx, now: _empty_collected())
    monkeypatch.setattr(
        service.generate,
        "run",
        lambda ctx, collected, template, settings, api_key, **kw: _content(),
    )

    first, second = [], []
    t1 = threading.Thread(
        target=lambda: first.append(
            service.generate_in_background(ctx, "2026-10-30", "auto")
        )
    )
    t1.start()
    assert entered.wait(5)
    t2 = threading.Thread(
        target=lambda: second.append(
            service.generate_in_background(ctx, "2026-10-30", "auto")
        )
    )
    t2.start()
    time.sleep(0.05)
    release.set()
    t1.join(5)
    t2.join(5)
    assert first == [True]
    assert second == [False]
    assert _wait_state(ctx, "2026-10-30")["state"] == "done"


def test_status_after_workspace_switch(ctx):
    ctx.ensure_connection()
    ctx.switch_workspace("other")
    assert service.status(ctx, "2026-10-30")["state"] == "idle"


def test_workspace_switch_mid_generation_keeps_new_llm_tables_empty(
    llm_ctx, monkeypatch
):
    llm_ctx.ensure_connection()
    source = guard.Source(
        id=1,
        kind="news",
        title="【贵州茅台】业绩",
        time="2026-10-30 07:00",
        text="营收 100",
    )
    collected = Collected(
        window_start=datetime(2026, 10, 29, 15, 0),
        window_end=NOW,
        sources=[source],
        holdings=[
            HoldingBlock(
                {"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"},
                "持仓",
                [source],
            )
        ],
    )
    monkeypatch.setattr(service.collect, "gather", lambda ctx, now: collected)

    def fake_chat(settings, api_key, messages, **kwargs):
        user = messages[-1]["content"]
        if "重要程度" in user:
            # the user switches workspace while the first model call is in flight
            llm_ctx.switch_workspace("other")
            return ChatResult(
                text='[{"source": 1, "importance": "重要", "impact": "影响[1]"}]',
                model="deepseek-flash",
                served_model="deepseek-flash",
                prompt_tokens=10,
                completion_tokens=5,
            )
        raise AssertionError("no model call may follow the workspace switch")

    monkeypatch.setattr(llm_client, "chat", fake_chat)
    assert service.generate_in_background(llm_ctx, "2026-10-30", "auto") is True

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with service._runs_lock:
            record = service._runs.get(("personal", "2026-10-30"))
        if record is None:
            break
        thread = record.get("thread")
        if thread is not None:
            thread.join(5)
            break
        time.sleep(0.01)
    else:  # pragma: no cover - defensive
        raise AssertionError("generation thread never finished")

    personal = connect(workspace_dir(llm_ctx.data_root, "personal") / "app.db")
    other = connect(workspace_dir(llm_ctx.data_root, "other") / "app.db")
    try:
        assert other.execute("SELECT COUNT(*) FROM llm_usage").fetchone()[0] == 0
        assert other.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0] == 0
        assert other.execute("SELECT COUNT(*) FROM briefings").fetchone()[0] == 0
        placeholder = personal.execute(
            "SELECT status FROM briefings WHERE day='2026-10-30'"
        ).fetchone()
        assert placeholder is not None and placeholder["status"] == "running"
    finally:
        personal.close()
        other.close()
