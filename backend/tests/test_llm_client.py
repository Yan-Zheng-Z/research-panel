import json

import httpx
import pytest

from panel.llm import client as llm_client
from panel.llm.client import ChatResult, LlmError, chat, estimate_tokens
from panel.settings_store import DEFAULTS

BASE = "https://api.example.com"


def _settings(**overrides):
    s = dict(DEFAULTS)
    s.update({"llm.base_url": BASE, "network.llm_enabled": True})
    s.update(overrides)
    return s


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _ok_body(text="回答内容", model="deepseek-flash"):
    return {
        "model": model,
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 7},
    }


def test_chat_non_stream_returns_text_and_usage():
    seen = {}

    def handler(request):
        assert request.method == "POST"
        assert request.url == f"{BASE}/chat/completions"
        assert request.headers["Authorization"] == "Bearer sk-mock"
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=_ok_body(model="DeepSeek-V4.1-Flash-1017"))

    result = chat(_settings(), "sk-mock", [{"role": "user", "content": "你好"}], client=_client(handler))
    assert isinstance(result, ChatResult)
    assert result.text == "回答内容"
    assert result.model == "deepseek-flash"
    assert result.served_model == "DeepSeek-V4.1-Flash-1017"
    assert result.prompt_tokens == 12 and result.completion_tokens == 7
    assert result.truncated is False
    assert seen["model"] == "deepseek-flash"
    assert seen["stream"] is False
    assert seen["messages"] == [{"role": "user", "content": "你好"}]


def test_chat_stream_concatenates_deltas_and_calls_on_delta():
    sse = (
        'data: {"model": "deepseek-flash", "choices": [{"delta": {"content": "你"}, "finish_reason": null}]}\n\n'
        'data: {"choices": [{"delta": {"content": "好"}, "finish_reason": null}]}\n\n'
        'data: {"choices": [{"delta": {"content": "。"}, "finish_reason": "stop"}], '
        '"usage": {"prompt_tokens": 3, "completion_tokens": 2}}\n\n'
        "data: [DONE]\n\n"
    )

    def handler(request):
        body = json.loads(request.content)
        assert body["stream"] is True
        return httpx.Response(200, content=sse.encode("utf-8"))

    deltas: list[str] = []
    result = chat(
        _settings(),
        "sk-mock",
        [{"role": "user", "content": "说你好"}],
        on_delta=deltas.append,
        client=_client(handler),
    )
    assert deltas == ["你", "好", "。"]
    assert result.text == "你好。"
    assert result.served_model == "deepseek-flash"
    assert result.prompt_tokens == 3 and result.completion_tokens == 2
    assert result.truncated is False


@pytest.mark.parametrize("status,kind", [(401, "auth"), (402, "balance")])
def test_chat_maps_errors_without_retry(status, kind):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(status, json={"error": {"message": "nope"}})

    with pytest.raises(LlmError) as e:
        chat(_settings(), "sk-mock", [{"role": "user", "content": "x"}], client=_client(handler))
    assert e.value.kind == kind
    assert len(calls) == 1


def test_chat_retries_429_and_5xx_then_succeeds(monkeypatch):
    calls = []
    sleeps: list[float] = []
    monkeypatch.setattr(llm_client, "_sleep", lambda s: sleeps.append(s))

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, json={"error": {"message": "slow down"}})
        if len(calls) == 2:
            return httpx.Response(503, text="upstream down")
        return httpx.Response(200, json=_ok_body("终于好了"))

    result = chat(_settings(), "sk-mock", [{"role": "user", "content": "x"}], client=_client(handler))
    assert result.text == "终于好了"
    assert len(calls) == 3
    assert sleeps == [1.0, 2.0]


def test_chat_stream_retry_does_not_replay_deltas(monkeypatch):
    monkeypatch.setattr(llm_client, "_sleep", lambda _s: None)
    calls = []
    sse = (
        'data: {"choices": [{"delta": {"content": "你"}}]}\n\n'
        'data: {"choices": [{"delta": {"content": "好"}, "finish_reason": "stop"}]}\n\n'
        "data: [DONE]\n\n"
    )

    class PartialStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b'data: {"choices": [{"delta": {"content": "\xe5\x8d\x8a"}}]}\n\n'
            raise httpx.ReadTimeout("mid-stream")

        def close(self):
            pass

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(200, stream=PartialStream())
        return httpx.Response(200, content=sse.encode("utf-8"))

    deltas: list[str] = []
    result = chat(
        _settings(),
        "sk-mock",
        [{"role": "user", "content": "x"}],
        on_delta=deltas.append,
        client=_client(handler),
    )
    assert len(calls) == 2
    assert deltas == ["你", "好"]
    assert result.text == "你好"


def test_chat_disabled_and_no_key(monkeypatch):
    def handler(request):  # pragma: no cover - must never be reached
        raise AssertionError("HTTP must not be sent")

    with pytest.raises(LlmError) as e:
        chat(_settings(**{"network.llm_enabled": False}), "sk-mock", [], client=_client(handler))
    assert e.value.kind == "disabled"
    assert e.value.message == "外部大模型已在设置中关闭"

    with pytest.raises(LlmError) as e:
        chat(_settings(), None, [], client=_client(handler))
    assert e.value.kind == "no_key"
    assert e.value.message == "尚未设置 API Key"


def test_chat_never_logs_prompt(caplog):
    secret_prompt = "这是绝密的提示词原文-9f3a"

    def handler(request):
        return httpx.Response(200, json=_ok_body("好的"))

    with caplog.at_level("DEBUG"):
        chat(_settings(), "sk-mock", [{"role": "user", "content": secret_prompt}], client=_client(handler))
    assert secret_prompt not in caplog.text
    assert "sk-mock" not in caplog.text


def test_default_model_is_deepseek_flash():
    assert DEFAULTS["llm.default_model"] == "deepseek-flash"
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=_ok_body())

    chat(_settings(), "sk-mock", [{"role": "user", "content": "x"}], client=_client(handler))
    assert seen["model"] == "deepseek-flash"


def test_max_tokens_sent_when_given():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=_ok_body())

    chat(_settings(), "sk-mock", [{"role": "user", "content": "x"}], max_tokens=1234, client=_client(handler))
    assert bodies[-1]["max_tokens"] == 1234

    chat(_settings(), "sk-mock", [{"role": "user", "content": "x"}], client=_client(handler))
    assert "max_tokens" not in bodies[-1]


def test_estimate_tokens_rounds_up():
    assert estimate_tokens("") == 0
    assert estimate_tokens("abc") == 2  # ceil(3 / 1.5)
    assert estimate_tokens("a" * 4) == 3  # ceil(4 / 1.5)


def test_thinking_disabled_by_default_via_reasoning_effort():
    # DeepSeek 文档：不传参数默认开启思考模式，推理 token 计入输出，导致晨报输出被截断。
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=_ok_body())

    chat(_settings(), "sk-mock", [{"role": "user", "content": "x"}], client=_client(handler))
    assert bodies[-1]["reasoning_effort"] == "none"

    chat(_settings(**{"llm.reasoning_effort": "high"}), "sk-mock", [{"role": "user", "content": "x"}], client=_client(handler))
    assert bodies[-1]["reasoning_effort"] == "high"

    chat(_settings(**{"llm.reasoning_effort": ""}), "sk-mock", [{"role": "user", "content": "x"}], client=_client(handler))
    assert "reasoning_effort" not in bodies[-1]  # 留空 = 不发送，交给服务端默认
