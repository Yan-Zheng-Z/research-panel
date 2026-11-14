"""Self-consistency review for the "today's highlights" section (one extra model call)."""

import re

from panel.ai import guard
from panel.llm import service as llm_service
from panel.llm.client import LlmError, estimate_messages

REVIEW_BUDGET = 16000
REVIEW_MAX_TOKENS = 1000
_CITATION = re.compile(r"\[(\d+)\]")

REVIEW_INSTRUCTION = (
    "请做一次自一致性复核：逐条判断【待复核要点】中的每个要点与它所引用的资料是否一致，"
    "是否夸大、歪曲或遗漏关键限定。\n"
    "只输出 JSON 数组，不要输出其他文字，格式："
    '[{"index": 1, "consistent": true 或 false, "reason": "一句话理由"}]。\n'
    "index 从 1 开始，对应【待复核要点】中的序号；每条要点都要有一条判断。"
)


def cited_ids(text: str) -> list[int]:
    return list(dict.fromkeys(int(value) for value in _CITATION.findall(text or "")))


def _normalize(data) -> list[dict]:
    if not isinstance(data, list):
        raise ValueError("复核结果不是数组")
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        index = item.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or index < 1:
            continue
        consistent = item.get("consistent")
        if isinstance(consistent, str):
            lowered = consistent.strip().lower()
            if lowered in ("true", "是", "一致", "1"):
                consistent = True
            elif lowered in ("false", "否", "不一致", "0"):
                consistent = False
        if not isinstance(consistent, bool):
            continue
        out.append(
            {
                "index": index,
                "consistent": consistent,
                "reason": str(item.get("reason") or ""),
            }
        )
    if not out:
        raise ValueError("复核结果为空")
    return out


def _highlight_block(highlights: list[dict]) -> str:
    lines = [
        f"{index}. {str(item.get('text') or '').strip()}"
        for index, item in enumerate(highlights, start=1)
    ]
    return "【待复核要点】\n" + "\n".join(lines)


def _messages(selected: list[guard.Source], highlights: list[dict]) -> list[dict]:
    return [
        {"role": "system", "content": guard.SYSTEM_PROMPT},
        {
            "role": "user",
            "content": "【资料】\n"
            + guard.format_sources(selected)
            + "\n\n"
            + _highlight_block(highlights)
            + "\n\n"
            + REVIEW_INSTRUCTION,
        },
    ]


def review_highlights(
    ctx,
    settings: dict,
    api_key: str | None,
    sources: list[guard.Source],
    highlights: list[dict],
    *,
    model: str | None = None,
    omitted: dict | None = None,
    usage=None,
    expected_ws: str | None = None,
    scene: str = "briefing.review",
) -> tuple[list[dict], bool]:
    """Ask the model to re-check each highlight against only the sources it cites.

    The prompt contains both the cited sources and the indexed highlight texts, so the
    model can answer per index instead of guessing. Raises :class:`LlmError` (Chinese
    ``message``) when the model is unavailable, truncated or returns unparseable JSON.
    Returns ``(verdicts, ran)``; ``ran`` is False when every cited source is missing or
    was dropped by the budget, so no review call happened.  ``omitted["review"]``
    accumulates the sources dropped to stay inside the budget.  ``scene`` names the
    model scene (due-diligence reviews use ``dd_review``, Q142).
    """
    del settings, api_key  # llm.service reads both under the workspace lock itself
    wanted = []
    for item in highlights:
        wanted.extend(cited_ids(str(item.get("text") or "")))
    wanted = list(dict.fromkeys(wanted))
    if not wanted:
        return [], False
    by_id = {source.id: source for source in sources}
    candidates = [by_id[source_id] for source_id in wanted if source_id in by_id]
    if not candidates:
        return [], False

    base_messages = _messages([], highlights)
    budget = REVIEW_BUDGET - estimate_messages(base_messages) - 8
    selected, dropped = guard.select_sources(candidates, max(budget, 1), lambda s: (s.id,))
    while selected and estimate_messages(_messages(selected, highlights)) > REVIEW_BUDGET:
        selected.pop()
        dropped += 1
    if omitted is not None:
        omitted["review"] = omitted.get("review", 0) + dropped
    if not selected:
        return [], False

    if expected_ws is not None:
        with ctx.lock:
            if ctx.workspace_id != expected_ws or ctx.conn is None:
                raise LlmError("bad_response", "工作空间已切换，已跳过复核")

    messages = _messages(selected, highlights)
    try:
        result = llm_service.call(
            ctx,
            scene,
            messages,
            model=model,
            max_tokens=REVIEW_MAX_TOKENS,
            input_budget=REVIEW_BUDGET,
        )
    except ValueError:
        raise LlmError("bad_response", "资料超出场景预算，已跳过复核") from None
    if usage is not None:
        usage.add(result, messages)
    if result.truncated:
        raise LlmError("bad_response", "大模型输出不完整，请重试")
    try:
        return _normalize(guard.parse_json(result.text)), True
    except ValueError:
        try:
            retry = llm_service.call(
                ctx,
                scene,
                messages,
                model=model,
                max_tokens=REVIEW_MAX_TOKENS,
                input_budget=REVIEW_BUDGET,
                use_cache=False,
            )
        except ValueError:
            raise LlmError("bad_response", "资料超出场景预算，已跳过复核") from None
        if usage is not None:
            usage.add(retry, messages)
        if retry.truncated:
            raise LlmError("bad_response", "大模型输出不完整，请重试") from None
        try:
            return _normalize(guard.parse_json(retry.text)), True
        except ValueError:
            raise LlmError("bad_response") from None
