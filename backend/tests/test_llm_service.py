import pytest

from panel import secrets, settings_store
from panel.db import connect
from panel.llm import client as llm_client
from panel.llm import service as llm_service
from panel.llm.client import ChatResult, LlmError
from panel.workspaces import workspace_dir


@pytest.fixture
def llm_ctx(ctx, fake_keyring):
    ctx.ensure_connection()
    with ctx.lock:
        secrets.set_api_key(ctx.workspace_id, "sk-test-000000000000")
    return ctx


def _result(text="模型输出", prompt=10, completion=5, truncated=False, served="deepseek-flash"):
    return ChatResult(
        text=text,
        model="deepseek-flash",
        served_model=served,
        prompt_tokens=prompt,
        completion_tokens=completion,
        truncated=truncated,
    )


def _patch_chat(monkeypatch, fn):
    monkeypatch.setattr(llm_client, "chat", fn)


def _usage_rows(ctx):
    return ctx.conn.execute(
        "SELECT scene, model, prompt_tokens, completion_tokens, estimated, cached FROM llm_usage"
    ).fetchall()


def _tokens(ctx):
    row = ctx.conn.execute(
        "SELECT COALESCE(SUM(COALESCE(prompt_tokens, 0) + COALESCE(completion_tokens, 0)), 0)"
        " FROM llm_usage"
    ).fetchone()
    return row[0]


def test_usage_recorded_per_call(llm_ctx, monkeypatch):
    _patch_chat(monkeypatch, lambda *a, **k: _result())
    out = llm_service.call(
        llm_ctx,
        "briefing.highlights",
        [{"role": "user", "content": "请总结"}],
        max_tokens=100,
        input_budget=1000,
    )
    assert out.text == "模型输出"
    rows = _usage_rows(llm_ctx)
    assert len(rows) == 1
    scene, model, prompt, completion, estimated, cached = rows[0]
    assert scene == "briefing.highlights"
    assert model == "deepseek-flash"
    assert prompt == 10 and completion == 5
    assert estimated == 0 and cached == 0


def test_cache_hit_not_billed(llm_ctx, monkeypatch):
    calls = []

    def fake(*args, **kwargs):
        calls.append(1)
        return _result("相同回答")

    _patch_chat(monkeypatch, fake)
    messages = [{"role": "user", "content": "同一段资料"}]
    first = llm_service.call(llm_ctx, "s", messages, max_tokens=100, input_budget=1000)
    second = llm_service.call(llm_ctx, "s", messages, max_tokens=100, input_budget=1000)
    assert len(calls) == 1
    assert first.text == second.text == "相同回答"
    assert _tokens(llm_ctx) == 15
    rows = _usage_rows(llm_ctx)
    assert [r["cached"] for r in rows] == [0, 1]
    assert rows[1]["prompt_tokens"] == 0 and rows[1]["completion_tokens"] == 0


def test_daily_cap_blocks_calls(llm_ctx, monkeypatch):
    calls = []

    def fake(*args, **kwargs):
        calls.append(1)
        return _result()

    _patch_chat(monkeypatch, fake)
    with llm_ctx.lock:
        settings_store.set_many(llm_ctx.conn, {"llm.daily_token_cap": 10})
    llm_service.call(llm_ctx, "s", [{"role": "user", "content": "一"}], max_tokens=100, input_budget=1000)
    with pytest.raises(LlmError) as e:
        llm_service.call(llm_ctx, "s", [{"role": "user", "content": "二"}], max_tokens=100, input_budget=1000)
    assert e.value.kind == "quota"
    assert e.value.message == "已达今日 token 上限（可在设置中调整）"
    assert len(calls) == 1


def test_cap_zero_means_unlimited(llm_ctx, monkeypatch):
    calls = []

    def fake(*args, **kwargs):
        calls.append(1)
        return _result()

    _patch_chat(monkeypatch, fake)
    with llm_ctx.lock:
        settings_store.set_many(llm_ctx.conn, {"llm.daily_token_cap": 0})
    for text in ("一", "二", "三"):
        llm_service.call(llm_ctx, "s", [{"role": "user", "content": text}], max_tokens=100, input_budget=1000)
    assert len(calls) == 3
    assert _tokens(llm_ctx) == 45


def test_over_input_budget_raises(llm_ctx, monkeypatch):
    calls = []
    _patch_chat(monkeypatch, lambda *a, **k: calls.append(1) or _result())
    messages = [{"role": "user", "content": "资" * 300}]
    with pytest.raises(ValueError):
        llm_service.call(llm_ctx, "s", messages, max_tokens=100, input_budget=10)
    assert calls == []


def test_usage_written_to_original_workspace_only(llm_ctx, monkeypatch):
    def fake(*args, **kwargs):
        # the user switches workspace while the model is answering
        llm_ctx.switch_workspace("other")
        return _result()

    _patch_chat(monkeypatch, fake)
    llm_service.call(llm_ctx, "s", [{"role": "user", "content": "x"}], max_tokens=100, input_budget=1000)
    assert llm_ctx.workspace_id == "other"
    personal = connect(workspace_dir(llm_ctx.data_root, "personal") / "app.db")
    try:
        assert personal.execute("SELECT COUNT(*) FROM llm_usage").fetchone()[0] == 0
    finally:
        personal.close()
    assert llm_ctx.conn.execute("SELECT COUNT(*) FROM llm_usage").fetchone()[0] == 0


def test_truncated_output_retried_with_larger_limit(ctx, fake_keyring):
    ctx.ensure_connection()
    with ctx.lock:
        secrets.set_api_key(ctx.workspace_id, "sk-test-000000000000")
    calls: list[int] = []
    results = [
        _result("半截", prompt=10, completion=5, truncated=True),
        _result("完整", prompt=20, completion=10, truncated=False),
    ]

    def fake(settings, api_key, messages, **kwargs):
        calls.append(kwargs["max_tokens"])
        return results[len(calls) - 1]

    import panel.llm.client as client_module

    original = client_module.chat
    client_module.chat = fake
    try:
        out = llm_service.call(
            ctx, "s", [{"role": "user", "content": "x"}], max_tokens=500, input_budget=1000
        )
        assert calls == [500, 1000]
        assert out.text == "完整" and out.truncated is False

        # still truncated after the retry: returned as-is, marked incomplete
        calls.clear()
        client_module.chat = lambda settings, api_key, messages, **kwargs: (
            calls.append(kwargs["max_tokens"]) or _result("还是半截", truncated=True)
        )
        out = llm_service.call(
            ctx, "s", [{"role": "user", "content": "y"}], max_tokens=500, input_budget=1000
        )
        assert calls == [500, 1000]
        assert out.truncated is True

        # already at the 8000 ceiling: no retry
        calls.clear()
        out = llm_service.call(
            ctx, "s", [{"role": "user", "content": "z"}], max_tokens=8000, input_budget=1000
        )
        assert calls == [8000]
        assert out.truncated is True
    finally:
        client_module.chat = original


def test_daily_cap_validation(ctx):
    ctx.ensure_connection()
    with ctx.lock:
        for bad in (-1, 1.5, "100"):
            with pytest.raises(settings_store.SettingsError) as e:
                settings_store.set_many(ctx.conn, {"llm.daily_token_cap": bad})
            assert e.value.field == "llm.daily_token_cap"
        assert settings_store.get_all(ctx.conn)["llm.daily_token_cap"] == 3000000
        assert settings_store.set_many(ctx.conn, {"llm.daily_token_cap": 0})["llm.daily_token_cap"] == 0


def test_truncated_retry_failure_records_first_attempt(llm_ctx, monkeypatch):
    calls = []

    def fake(settings, api_key, messages, **kwargs):
        calls.append(kwargs["max_tokens"])
        if len(calls) == 1:
            return _result("半截", prompt=10, completion=5, truncated=True)
        raise LlmError("server")

    monkeypatch.setattr(llm_client, "chat", fake)
    with pytest.raises(LlmError) as e:
        llm_service.call(
            llm_ctx, "s", [{"role": "user", "content": "x"}], max_tokens=500, input_budget=1000
        )
    assert e.value.kind == "server"
    assert calls == [500, 1000]
    rows = _usage_rows(llm_ctx)
    assert len(rows) == 1
    assert rows[0]["prompt_tokens"] == 10 and rows[0]["completion_tokens"] == 5


def test_truncated_retry_respects_daily_cap(llm_ctx, monkeypatch):
    calls = []

    def fake(settings, api_key, messages, **kwargs):
        calls.append(kwargs["max_tokens"])
        return _result("半截", prompt=10, completion=5, truncated=True)

    monkeypatch.setattr(llm_client, "chat", fake)
    with llm_ctx.lock:
        settings_store.set_many(llm_ctx.conn, {"llm.daily_token_cap": 10})
    out = llm_service.call(
        llm_ctx, "s", [{"role": "user", "content": "x"}], max_tokens=500, input_budget=1000
    )
    assert calls == [500]
    assert out.truncated is True
    assert _tokens(llm_ctx) == 15


def test_on_delta_only_emits_accepted_attempt_and_is_silent_on_cache_hit(llm_ctx, monkeypatch):
    calls = []

    def fake(settings, api_key, messages, **kwargs):
        calls.append(kwargs["max_tokens"])
        emit = kwargs.get("on_delta")
        if len(calls) == 1:
            if emit:
                emit("半")
            return _result("半截", truncated=True)
        for part in ("完", "整"):
            if emit:
                emit(part)
        return _result("完整", truncated=False)

    monkeypatch.setattr(llm_client, "chat", fake)
    messages = [{"role": "user", "content": "同一段资料"}]
    deltas: list[str] = []
    out = llm_service.call(
        llm_ctx, "s", messages, max_tokens=500, input_budget=1000, on_delta=deltas.append
    )
    assert out.text == "完整"
    assert deltas == ["完", "整"]

    deltas.clear()
    cached = llm_service.call(
        llm_ctx, "s", messages, max_tokens=500, input_budget=1000, on_delta=deltas.append
    )
    assert cached.text == "完整"
    assert deltas == []
    assert len(calls) == 2


def test_usage_api(client, cn_clock):
    ctx = client.app.state.ctx
    with ctx.lock:
        conn = ctx.conn
        rows = [
            ("2030-01-02T09:00:00", "s", "deepseek-flash", 100, 50, 0, 0),
            ("2030-01-02T10:00:00", "s", "deepseek-flash", 0, 0, 0, 1),
            ("2029-12-31T09:00:00", "s", "deepseek-flash", 900, 99, 0, 0),
        ]
        conn.executemany(
            "INSERT INTO llm_usage (at, scene, model, prompt_tokens, completion_tokens, estimated, cached)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    r = client.get("/api/llm/usage")
    assert r.status_code == 200
    assert r.json() == {
        "today": {"tokens": 150, "calls": 2, "cached_calls": 1},
        "month": {"tokens": 150, "calls": 2, "cached_calls": 1},
        "cap": 3000000,
    }



def test_reasoning_effort_per_area_with_room_for_thinking(llm_ctx, monkeypatch):
    # 用户要求（2026-11-04）：晨报与 AI 工作区分别可调思考强度；开启思考时放宽输出上限与超时
    seen = []
    _patch_chat(monkeypatch, lambda *a, **k: seen.append(k) or _result())
    with llm_ctx.lock:
        settings_store.set_many(llm_ctx.conn, {"llm.reasoning_effort.workspace": "high"})
    msgs = [{"role": "user", "content": "x"}]
    llm_service.call(llm_ctx, "briefing.highlights", msgs, max_tokens=1500, input_budget=1000)
    llm_service.call(llm_ctx, "workspace.chat", msgs, max_tokens=1500, input_budget=1000)
    assert seen[0]["reasoning_effort"] == "none" and seen[0]["max_tokens"] == 1500
    assert seen[1]["reasoning_effort"] == "high"
    assert seen[1]["max_tokens"] == 1500 + llm_service.THINKING_EXTRA["high"]
    assert seen[1]["timeout_s"] > seen[0]["timeout_s"]


def test_cache_separated_by_reasoning_effort(llm_ctx, monkeypatch):
    calls = []
    _patch_chat(monkeypatch, lambda *a, **k: calls.append(k) or _result())
    msgs = [{"role": "user", "content": "同一个问题"}]
    llm_service.call(llm_ctx, "briefing.highlights", msgs, max_tokens=100, input_budget=1000)
    with llm_ctx.lock:
        settings_store.set_many(llm_ctx.conn, {"llm.reasoning_effort.briefing": "low"})
    llm_service.call(llm_ctx, "briefing.highlights", msgs, max_tokens=100, input_budget=1000)
    assert len(calls) == 2  # 换了思考强度不命中旧缓存
