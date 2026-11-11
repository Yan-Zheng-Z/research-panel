"""Budgeted model calls: input-budget guard, result cache, daily cap and usage ledger.

Network calls never run under ``ctx.lock``. The ledger/cache writes happen after the
call, under the lock, and only if the workspace is still the one captured before it
(the phase 2 ``guarded_put`` idea): switching workspace mid-call discards the result's
bookkeeping instead of writing it into the new workspace's database.
"""

import hashlib
import json
import logging

from panel import clock, secrets, settings_store
from panel.llm import client as llm_client
from panel.llm.client import ChatResult, LlmError, estimate_messages, estimate_tokens

log = logging.getLogger("panel.llm")

MAX_OUTPUT_TOKENS = 8000


def cache_key(model: str, messages: list[dict]) -> str:
    payload = model + json.dumps(messages, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def usage_totals(conn, prefix: str) -> dict:
    """Ledger totals for the Beijing-time period starting with ``prefix``.

    ``prefix`` is ``YYYY-MM-DD`` for a day or ``YYYY-MM`` for a month, matching the
    naive Beijing stamps stored in ``llm_usage.at``.
    """
    row = conn.execute(
        "SELECT COUNT(*),"
        " COALESCE(SUM(CASE WHEN cached=1 THEN 1 ELSE 0 END), 0),"
        " COALESCE(SUM(COALESCE(prompt_tokens, 0) + COALESCE(completion_tokens, 0)), 0)"
        " FROM llm_usage WHERE substr(at, 1, ?) = ?",
        (len(prefix), prefix),
    ).fetchone()
    return {"tokens": row[2], "calls": row[0], "cached_calls": row[1]}


def _insert_usage(
    conn, at: str, scene: str, result: ChatResult, prompt: int, completion: int, estimated: bool
) -> None:
    conn.execute(
        "INSERT INTO llm_usage"
        " (at, scene, model, prompt_tokens, completion_tokens, estimated, cached)"
        " VALUES (?, ?, ?, ?, ?, ?, 0)",
        (at, scene, result.served_model, prompt, completion, 1 if estimated else 0),
    )


# 开启思考时，推理过程也计入输出 token 且更慢：在场景的输出上限之外留出思考额度，
# 并放宽超时（用户 2026-11-04 要求晨报与 AI 工作区分别可调）
THINKING_EXTRA = {"low": 4000, "high": 16000, "max": 32000}
THINKING_TIMEOUT = {"low": 180.0, "high": 300.0, "max": 600.0}
DEFAULT_TIMEOUT = 120.0


def effort_for(settings: dict, scene: str) -> str:
    """晨报场景（briefing.*）用晨报的设置，其余（AI 工作区等）用工作区的设置。"""
    key = "llm.reasoning_effort.briefing" if scene.startswith("briefing") else "llm.reasoning_effort.workspace"
    return str(settings.get(key, "none") or "")


def _one_call(
    settings: dict,
    api_key: str | None,
    messages: list[dict],
    model: str,
    max_tokens: int,
    on_delta,
    effort: str = "none",
    on_live=None,
) -> ChatResult:
    # 只在调用方要实时增量时才传 on_live：现有调用与测试替身的参数保持不变
    extra = {"on_live": on_live} if on_live is not None else {}
    return llm_client.chat(
        settings,
        api_key,
        messages,
        model=model,
        max_tokens=max_tokens + THINKING_EXTRA.get(effort, 0),
        on_delta=on_delta,
        reasoning_effort=effort or None,
        timeout_s=THINKING_TIMEOUT.get(effort, DEFAULT_TIMEOUT),
        **extra,
    )


def _record_attempt(
    ctx, workspace_id: str, scene: str, messages: list[dict], result: ChatResult
) -> bool:
    """Insert the ledger row for one completed HTTP attempt, unless the workspace changed."""
    with ctx.lock:
        if ctx.workspace_id != workspace_id or ctx.conn is None:
            log.info(
                "llm usage discarded: workspace changed during call scene=%s model=%s",
                scene,
                result.served_model,
            )
            return False
        conn = ctx.conn
        prompt, completion = result.prompt_tokens, result.completion_tokens
        estimated = prompt is None or completion is None
        if prompt is None:
            prompt = estimate_messages(messages)
        if completion is None:
            completion = estimate_tokens(result.text)
        _insert_usage(conn, clock.stamp(), scene, result, prompt, completion, estimated)
        conn.commit()
    return True


def _cap_reached(ctx, workspace_id: str) -> bool:
    """Whether the daily cap (or a workspace switch) forbids another attempt."""
    with ctx.lock:
        if ctx.workspace_id != workspace_id or ctx.conn is None:
            return True
        settings = settings_store.get_all(ctx.conn)
        cap = int(settings.get("llm.daily_token_cap", 0))
        if cap <= 0:
            return False
        used = usage_totals(ctx.conn, clock.today_cn().isoformat())["tokens"]
        return used >= cap


def call(
    ctx,
    scene: str,
    messages: list[dict],
    *,
    model: str | None = None,
    max_tokens: int,
    input_budget: int,
    use_cache: bool = True,
    on_delta=None,
    on_live=None,
) -> ChatResult:
    """Return a model answer, enforcing budget, cache and the daily token cap.

    ``on_delta`` is a progress callback: it receives the deltas of the accepted
    attempt only (after that attempt finished), so a truncation retry never repeats
    text. A cache hit emits no deltas; callers must always render the returned text.

    ``on_live`` is the real-time feed (Q94): every delta as it arrives, ``None`` when
    an attempt is void (network retry in the client, truncation retry here), and the
    whole cached text once on a cache hit.
    """
    with ctx.lock:
        ctx.ensure_connection()
        workspace_id = ctx.workspace_id
        conn = ctx.conn
        settings = settings_store.get_all(conn)
        api_key = secrets.get_api_key(workspace_id)
        effective = model or settings["llm.default_model"]
        effort = effort_for(settings, scene)
        # 思考强度不同，答案也不同：不关闭思考时把强度并入缓存键
        key = cache_key(effective if effort == "none" else f"{effective}|{effort}", messages)

        estimated_input = estimate_messages(messages)
        if estimated_input > input_budget:
            raise ValueError(
                f"输入估算 {estimated_input} token 超过场景预算 {input_budget}"
                "（调用方应先用 guard.select_sources 裁剪资料）"
            )

        cached: ChatResult | None = None
        if use_cache:
            row = conn.execute(
                "SELECT model, text, prompt_tokens, completion_tokens FROM llm_cache WHERE key=?",
                (key,),
            ).fetchone()
            if row is not None:
                conn.execute(
                    "INSERT INTO llm_usage"
                    " (at, scene, model, prompt_tokens, completion_tokens, estimated, cached)"
                    " VALUES (?, ?, ?, 0, 0, 0, 1)",
                    (clock.stamp(), scene, row["model"]),
                )
                conn.commit()
                cached = ChatResult(
                    text=row["text"],
                    model=effective,
                    served_model=row["model"],
                    prompt_tokens=row["prompt_tokens"],
                    completion_tokens=row["completion_tokens"],
                    truncated=False,
                    cached=True,
                )

        cap = int(settings.get("llm.daily_token_cap", 0))
        if cached is None and cap > 0:
            used = usage_totals(conn, clock.today_cn().isoformat())["tokens"]
            if used >= cap:
                raise LlmError("quota")

    if cached is not None:
        if on_live is not None:
            on_live(cached.text)  # 回调可能很慢（推给前端）：放在锁外
        return cached

    def attempt(limit: int) -> tuple[ChatResult, list[str]]:
        deltas: list[str] = []
        result = _one_call(
            settings,
            api_key,
            messages,
            effective,
            limit,
            deltas.append if on_delta is not None else None,
            effort,
            on_live,
        )
        return result, deltas

    recorded = True
    result, buffered = attempt(max_tokens)
    recorded = _record_attempt(ctx, workspace_id, scene, messages, result) and recorded
    if result.truncated and max_tokens < MAX_OUTPUT_TOKENS:
        if _cap_reached(ctx, workspace_id):
            log.info("llm retry skipped: daily cap reached scene=%s model=%s", scene, effective)
        else:
            retry_limit = min(max_tokens * 2, MAX_OUTPUT_TOKENS)
            if on_live is not None:
                on_live(None)  # 截断的那次作废，实时显示从头再来
            result, buffered = attempt(retry_limit)
            recorded = _record_attempt(ctx, workspace_id, scene, messages, result) and recorded

    if on_delta is not None:
        for delta in buffered:
            on_delta(delta)

    if recorded and use_cache and not result.truncated:
        with ctx.lock:
            if ctx.workspace_id == workspace_id and ctx.conn is not None:
                ctx.conn.execute(
                    "INSERT OR REPLACE INTO llm_cache"
                    " (key, model, text, prompt_tokens, completion_tokens, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        key,
                        result.served_model,
                        result.text,
                        result.prompt_tokens,
                        result.completion_tokens,
                        clock.stamp(),
                    ),
                )
                ctx.conn.commit()
    return result
