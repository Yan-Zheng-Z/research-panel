"""OpenAI-compatible chat calls to the configured large model.

Only DeepSeek's documented HTTP surface is used (``POST {base_url}/chat/completions``);
nothing here is DeepSeek-specific beyond that path, and no SDK is required.

Safety rules (phase 1 logsafe + phase 3 Global Constraints): a log line may contain the
model name, elapsed time, token counts and the error *kind* — never the API key, the
prompt text, news bodies or the model's output.
"""

import json
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import httpx

from panel import net

log = logging.getLogger("panel.llm")

LlmErrorKind = Literal[
    "disabled",
    "no_key",
    "auth",
    "balance",
    "rate",
    "timeout",
    "server",
    "bad_response",
    "quota",
]

MESSAGES: dict[str, str] = {
    "disabled": "外部大模型已在设置中关闭",
    "no_key": "尚未设置 API Key",
    "auth": "API Key 无效",
    "balance": "账户余额不足",
    "rate": "请求过于频繁，请稍后重试",
    "timeout": "大模型响应超时",
    "server": "大模型服务暂时不可用",
    "bad_response": "大模型返回内容无法解析",
    "quota": "已达今日 token 上限（可在设置中调整）",
}

MAX_RETRIES = 2
RETRY_DELAYS = (1.0, 2.0)
RETRYABLE = frozenset({"rate", "timeout", "server"})


class LlmError(Exception):
    """A model call failure whose ``message`` can be shown to the user as-is."""

    def __init__(self, kind: LlmErrorKind, message: str | None = None):
        self.kind = kind
        self.message = message or MESSAGES[kind]
        super().__init__(self.message)


@dataclass
class ChatResult:
    text: str
    model: str
    served_model: str
    prompt_tokens: int | None
    completion_tokens: int | None
    truncated: bool = False
    cached: bool = False


def estimate_tokens(text: str) -> int:
    """Conservative token estimate: one token per 1.5 characters, rounded up."""
    return math.ceil(len(text) / 1.5)


def estimate_messages(messages: list[dict]) -> int:
    """Estimated prompt size, with a small per-message overhead for role/formatting."""
    total = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        total += 4
    return total


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _usage_of(data: dict) -> tuple[int | None, int | None]:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None, None
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    return (
        prompt if isinstance(prompt, int) else None,
        completion if isinstance(completion, int) else None,
    )


def _error_for_status(status: int) -> LlmError:
    if status == 401:
        return LlmError("auth")
    if status == 402:
        return LlmError("balance")
    if status == 429:
        return LlmError("rate")
    if status >= 500:
        return LlmError("server")
    return LlmError("bad_response")


def _parse_non_stream(response: httpx.Response, model: str) -> ChatResult:
    try:
        data = response.json()
        choice = data["choices"][0]
        text = choice["message"]["content"]
        if not isinstance(text, str):
            raise TypeError("content is not text")
    except (ValueError, KeyError, IndexError, TypeError):
        raise LlmError("bad_response") from None
    prompt, completion = _usage_of(data)
    served = data.get("model") if isinstance(data.get("model"), str) else model
    return ChatResult(
        text=text,
        model=model,
        served_model=served,
        prompt_tokens=prompt,
        completion_tokens=completion,
        truncated=choice.get("finish_reason") == "length",
    )


def _parse_stream(
    response: httpx.Response,
    model: str,
    on_live: Callable[[str | None], None] | None = None,
) -> tuple[ChatResult, list[str]]:
    parts: list[str] = []
    deltas: list[str] = []
    served = model
    prompt: int | None = None
    completion: int | None = None
    finish_reason: str | None = None
    try:
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            payload = line[len("data:") :].strip()
            if payload == "[DONE]":
                break
            chunk = json.loads(payload)
            if isinstance(chunk.get("model"), str):
                served = chunk["model"]
            choices = chunk.get("choices") or []
            if choices:
                choice = choices[0]
                delta = (choice.get("delta") or {}).get("content")
                if isinstance(delta, str) and delta:
                    parts.append(delta)
                    deltas.append(delta)
                    if on_live is not None:
                        on_live(delta)
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
            if isinstance(chunk.get("usage"), dict):
                prompt, completion = _usage_of(chunk)
    except (ValueError, TypeError):
        raise LlmError("bad_response") from None
    result = ChatResult(
        text="".join(parts),
        model=model,
        served_model=served,
        prompt_tokens=prompt,
        completion_tokens=completion,
        truncated=finish_reason == "length",
    )
    return result, deltas


def _request_once(
    client: httpx.Client,
    url: str,
    headers: dict,
    body: dict,
    model: str,
    timeout_s: float,
    stream: bool,
    on_live: Callable[[str | None], None] | None = None,
) -> tuple[ChatResult, list[str]]:
    if stream:
        with client.stream("POST", url, headers=headers, json=body, timeout=timeout_s) as response:
            if response.status_code >= 400:
                raise _error_for_status(response.status_code)
            return _parse_stream(response, model, on_live)
    response = client.post(url, headers=headers, json=body, timeout=timeout_s)
    if response.status_code >= 400:
        raise _error_for_status(response.status_code)
    return _parse_non_stream(response, model), []


def chat(
    settings: dict,
    api_key: str | None,
    messages: list[dict],
    *,
    model: str | None = None,
    temperature: float = 0.3,
    timeout_s: float = 120.0,
    max_tokens: int | None = None,
    on_delta: Callable[[str], None] | None = None,
    client: httpx.Client | None = None,
    reasoning_effort: str | None = None,
    on_live: Callable[[str | None], None] | None = None,
) -> ChatResult:
    """Call the configured model, retrying transient failures at most twice.

    ``on_delta`` is a progress callback, not an incremental source of truth: deltas
    are buffered for each attempt and replayed only for the response that is finally
    accepted, so a retried stream never repeats text. Callers must render
    ``ChatResult.text``; the callback may be skipped entirely (for example on a cache
    hit in ``panel.llm.service``).

    ``on_live`` is the real-time feed (Q94): it receives each delta the moment it
    arrives, and ``None`` when that attempt is void (before a network retry), so a
    live view can clear what it showed and start over.
    """
    if not net.llm_allowed(settings):
        raise LlmError("disabled")
    if not api_key:
        raise LlmError("no_key")

    effective = model or settings.get("llm.default_model") or "deepseek-flash"
    url = f"{str(settings['llm.base_url']).rstrip('/')}/chat/completions"
    stream = on_delta is not None or on_live is not None
    body: dict = {
        "model": effective,
        "messages": messages,
        "temperature": temperature,
        "stream": stream,
    }
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if reasoning_effort:
        body["reasoning_effort"] = reasoning_effort
    headers ={"Authorization": f"Bearer {api_key}"}

    owns_client = client is None
    http = client or net.httpx_client(settings)
    started = time.monotonic()
    try:
        for attempt in range(MAX_RETRIES + 1):
            try:
                result, deltas = _request_once(
                    http, url, headers, body, effective, timeout_s, stream, on_live
                )
            except httpx.TimeoutException:
                error = LlmError("timeout")
            except httpx.HTTPError:
                error = LlmError("server")
            except LlmError as exc:
                error = exc
            else:
                elapsed = time.monotonic() - started
                log.info(
                    "llm chat model=%s served_model=%s stream=%s elapsed=%.2fs"
                    " prompt_tokens=%s completion_tokens=%s truncated=%s",
                    effective,
                    result.served_model,
                    stream,
                    elapsed,
                    result.prompt_tokens,
                    result.completion_tokens,
                    result.truncated,
                )
                if on_delta is not None:
                    for delta in deltas:
                        on_delta(delta)
                return result
            if error.kind not in RETRYABLE or attempt >= MAX_RETRIES:
                log.warning(
                    "llm chat failed model=%s elapsed=%.2fs kind=%s",
                    effective,
                    time.monotonic() - started,
                    error.kind,
                )
                raise error
            log.info(
                "llm chat retry model=%s attempt=%d kind=%s delay=%.1fs",
                effective,
                attempt + 1,
                error.kind,
                RETRY_DELAYS[attempt],
            )
            if on_live is not None:
                on_live(None)
            _sleep(RETRY_DELAYS[attempt])
    finally:
        if owns_client:
            http.close()
    raise AssertionError("unreachable")  # pragma: no cover
