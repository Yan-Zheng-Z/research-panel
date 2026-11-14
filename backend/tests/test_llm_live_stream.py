"""Live streaming: ``on_live`` gets each delta as it arrives and ``None`` when an attempt is void."""

import httpx
import pytest

from panel import secrets
from panel.llm import client as llm_client
from panel.llm import service as llm_service
from panel.llm.client import ChatResult, chat
from panel.settings_store import DEFAULTS

BASE = "https://api.example.com"


def _settings():
    s = dict(DEFAULTS)
    s.update({"llm.base_url": BASE, "network.llm_enabled": True})
    return s


@pytest.fixture
def llm_ctx(ctx, fake_keyring):
    ctx.ensure_connection()
    with ctx.lock:
        secrets.set_api_key(ctx.workspace_id, "sk-test-000000000000")
    return ctx


def _result(text, truncated=False):
    return ChatResult(
        text=text, model="deepseek-flash", served_model="deepseek-flash",
        prompt_tokens=10, completion_tokens=5, truncated=truncated,
    )


def test_on_live_receives_deltas_and_reset_on_retry(monkeypatch, llm_ctx):
    # client level: a stream that dies mid-way is retried; live sees the void attempt + reset
    monkeypatch.setattr(llm_client, "_sleep", lambda _s: None)
    calls = []
    sse = (
        'data: {"choices": [{"delta": {"content": "你"}}]}\n\n'
        'data: {"choices": [{"delta": {"content": "好"}, "finish_reason": "stop"}]}\n\n'
        "data: [DONE]\n\n"
    )

    class PartialStream(httpx.SyncByteStream):
        def __iter__(self):
            yield 'data: {"choices": [{"delta": {"content": "半"}}]}\n\n'.encode("utf-8")
            raise httpx.ReadTimeout("mid-stream")

        def close(self):
            pass

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(200, stream=PartialStream())
        return httpx.Response(200, content=sse.encode("utf-8"))

    live: list = []
    deltas: list[str] = []
    result = chat(
        _settings(), "sk-mock", [{"role": "user", "content": "x"}],
        on_delta=deltas.append, on_live=live.append,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert live == ["半", None, "你", "好"]
    assert deltas == ["你", "好"]  # on_delta unchanged: accepted attempt only
    assert result.text == "你好"

    # on_live alone switches streaming on
    calls.clear()
    live2: list = []
    chat(
        _settings(), "sk-mock", [{"role": "user", "content": "x"}], on_live=live2.append,
        client=httpx.Client(transport=httpx.MockTransport(
            lambda r: httpx.Response(200, content=sse.encode("utf-8")))),
    )
    assert live2 == ["你", "好"]

    # service level: a truncated first attempt is voided before the retry
    seen = []

    def fake(settings, api_key, messages, **kwargs):
        seen.append(kwargs.get("max_tokens"))
        on_live = kwargs["on_live"]
        if len(seen) == 1:
            on_live("截断的")
            return _result("截断的", truncated=True)
        on_live("完整")
        on_live("回答")
        return _result("完整回答")

    monkeypatch.setattr(llm_client, "chat", fake)
    svc_live: list = []
    out = llm_service.call(
        llm_ctx, "workspace.chat", [{"role": "user", "content": "问"}],
        max_tokens=500, input_budget=1000, on_live=svc_live.append,
    )
    assert len(seen) == 2
    assert svc_live == ["截断的", None, "完整", "回答"]
    assert out.text == "完整回答"


def test_cache_hit_emits_full_text_once(monkeypatch, llm_ctx):
    calls = []

    def fake(settings, api_key, messages, **kwargs):
        calls.append(1)
        kwargs["on_live"]("第一")
        kwargs["on_live"]("段")
        return _result("第一段")

    monkeypatch.setattr(llm_client, "chat", fake)
    messages = [{"role": "user", "content": "同一个问题"}]
    first: list = []
    llm_service.call(llm_ctx, "workspace.chat", messages, max_tokens=100, input_budget=1000,
                     on_live=first.append)
    assert first == ["第一", "段"]

    second: list = []
    deltas: list = []
    out = llm_service.call(llm_ctx, "workspace.chat", messages, max_tokens=100,
                           input_budget=1000, on_live=second.append, on_delta=deltas.append)
    assert len(calls) == 1
    assert out.cached is True
    assert second == ["第一段"]
    assert deltas == []  # on_delta stays silent on a cache hit, as before


def test_no_on_live_kwarg_when_not_requested(monkeypatch, llm_ctx):
    """Existing callers (briefing fakes with fixed signatures) never see the new kwarg."""
    seen = {}

    def fake(settings, api_key, messages, **kwargs):
        seen.update(kwargs)
        return _result("好")

    monkeypatch.setattr(llm_client, "chat", fake)
    llm_service.call(llm_ctx, "s", [{"role": "user", "content": "a"}], max_tokens=10,
                     input_budget=1000)
    assert "on_live" not in seen


def test_cache_hit_live_callback_runs_outside_lock(monkeypatch, llm_ctx):
    import threading

    monkeypatch.setattr(llm_client, "chat", lambda *a, **k: _result("缓存的回答"))
    messages = [{"role": "user", "content": "锁外回调"}]
    llm_service.call(llm_ctx, "s", messages, max_tokens=100, input_budget=1000)

    free: list[bool] = []

    def on_live(text):
        got = []

        def probe():
            ok = llm_ctx.lock.acquire(timeout=1)
            got.append(ok)
            if ok:
                llm_ctx.lock.release()

        t = threading.Thread(target=probe)
        t.start()
        t.join()
        free.append(got[0])

    out = llm_service.call(llm_ctx, "s", messages, max_tokens=100, input_budget=1000,
                           on_live=on_live)
    assert out.cached is True
    assert free == [True]
