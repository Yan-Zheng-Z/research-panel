"""Turn a :class:`~panel.briefing.collect.Collected` snapshot into briefing content.

Steps: classify holding news in budget-sized batches, generate today's highlights from
a digest (not raw news), run a self-consistency review when the scene is enabled, and
verify every number the model wrote against the numbered sources. Model failures never
raise: the affected section records a Chinese reason while the data sections remain.
"""

import re
from dataclasses import asdict
from datetime import datetime, timedelta

from panel.ai import consistency, facts, guard
from panel.ai.guard import Source
from panel.briefing import market
from panel.llm import service as llm_service
from panel.llm.client import LlmError, estimate_messages, estimate_tokens

CLASSIFY_BUDGET = 12000
CLASSIFY_MAX_TOKENS = 2000
HIGHLIGHTS_BUDGET = 24000
HIGHLIGHTS_MAX_TOKENS = 1500

FATAL_KINDS = frozenset({"disabled", "no_key", "auth", "balance", "quota"})
INCOMPLETE = "大模型输出不完整，请重试"
UNPARSEABLE = "大模型返回内容无法解析"

CLASSIFY_INSTRUCTION = (
    "请对以下每条新闻判断其对该持仓的重要程度，并写一句话影响；"
    "再用一句话总结这些资料对该持仓的整体影响，并给出倾向。\n"
    "只输出 JSON 对象，不要输出其他文字，格式："
    '{"summary": "一句话总结，带来源编号，例如 [3]", '
    '"stance": "利好" 或 "利空" 或 "中性", '
    '"items": [{"source": 资料编号, "importance": "重要" 或 "一般", '
    '"impact": "一句话说明对该持仓的影响，带来源编号，例如 [3]"}]}。\n'
    "每条新闻都要在 items 里有一条结果，source 必须是资料编号。"
)
STANCES = ("利好", "利空", "中性")


class _OutputError(Exception):
    pass


class WorkspaceChanged(Exception):
    """The user switched workspace while generation was running; discard this result."""


def _ensure_workspace(ctx, expected_ws: str | None) -> None:
    if expected_ws is None:
        return
    with ctx.lock:
        if ctx.workspace_id != expected_ws or ctx.conn is None:
            raise WorkspaceChanged()


class _Usage:
    def __init__(self):
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.calls = 0
        self.cached_calls = 0

    def add(self, result, messages: list[dict]) -> None:
        self.calls += 1
        if result.cached:
            self.cached_calls += 1
            return
        self.prompt_tokens += (
            result.prompt_tokens
            if result.prompt_tokens is not None
            else estimate_messages(messages)
        )
        self.completion_tokens += (
            result.completion_tokens
            if result.completion_tokens is not None
            else estimate_tokens(result.text)
        )

    def as_dict(self) -> dict:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "calls": self.calls,
            "cached_calls": self.cached_calls,
        }


def _unavailable(settings: dict, api_key: str | None) -> str | None:
    if not settings.get("network.llm_enabled", True):
        return "外部大模型已在设置中关闭"
    if not api_key:
        return "尚未设置 API Key"
    return None


def _time_key(text: str | None) -> float:
    """Sort key for "newest first" without local-timezone ``timestamp()`` semantics."""
    if not text:
        return 0.0
    raw = str(text)[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return -float(datetime.strptime(raw, fmt).strftime("%Y%m%d%H%M%S"))
        except ValueError:
            continue
    return 0.0


def _messages(user: str) -> list[dict]:
    return [
        {"role": "system", "content": guard.SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


def _classify_messages(batch: list[Source]) -> list[dict]:
    return _messages(
        "【资料】\n" + guard.format_sources(batch) + "\n\n" + CLASSIFY_INSTRUCTION
    )


def _classify_result(data) -> tuple[dict[int, dict], dict | None]:
    """Parse the classify answer: ``{"summary","stance","items"}``, or a bare items array
    (the pre-redesign format, still accepted so cached answers stay usable)."""
    summary = None
    if isinstance(data, dict):
        text = data.get("summary")
        if isinstance(text, str) and text.strip():
            stance = data.get("stance")
            summary = {"text": text.strip(), "stance": stance if stance in STANCES else None}
        data = data.get("items")
    return _classify_items(data), summary


def _classify_items(data) -> dict[int, dict]:
    if not isinstance(data, list):
        raise ValueError("分类结果不是数组")
    out: dict[int, dict] = {}
    for item in data:
        if not isinstance(item, dict):
            continue
        source_id = item.get("source")
        if isinstance(source_id, bool) or not isinstance(source_id, int):
            continue
        importance = item.get("importance")
        if importance not in ("重要", "一般"):
            continue
        impact = item.get("impact")
        if not isinstance(impact, str) or not impact.strip():
            impact = None
        out[source_id] = {"importance": importance, "impact": impact}
    if not out:
        raise ValueError("分类结果为空")
    return out


def _classify_batches(sources: list[Source], omitted: dict):
    base = estimate_messages(_classify_messages([]))
    current: list[Source] = []
    used = base
    for source in sources:
        cost = estimate_tokens(guard.format_sources([source])) + 2
        if current and used + cost > CLASSIFY_BUDGET:
            yield current
            current = []
            used = base
        if not current and base + cost > CLASSIFY_BUDGET:
            # one article alone cannot fit: never exceed the scene budget
            omitted["classify"] = omitted.get("classify", 0) + 1
            continue
        current.append(source)
        used += cost
    if current:
        yield current


def _json_call(
    ctx,
    scene: str,
    messages: list[dict],
    *,
    model: str | None,
    max_tokens: int,
    budget: int,
    validate,
    usage: _Usage,
):
    """Call the model, retry an unparseable answer once, reject truncated output."""
    try:
        result = llm_service.call(
            ctx,
            scene,
            messages,
            model=model,
            max_tokens=max_tokens,
            input_budget=budget,
        )
    except ValueError:
        # The scene budget assertion is a safety net; treat it as a section failure
        # instead of letting it abort the whole briefing.
        raise _OutputError("资料超出场景预算，已跳过大模型调用") from None
    usage.add(result, messages)
    if result.truncated:
        raise _OutputError(INCOMPLETE)
    try:
        return validate(guard.parse_json(result.text))
    except ValueError:
        try:
            result = llm_service.call(
                ctx,
                scene,
                messages,
                model=model,
                max_tokens=max_tokens,
                input_budget=budget,
                use_cache=False,
            )
        except ValueError:
            raise _OutputError("资料超出场景预算，已跳过大模型调用") from None
        usage.add(result, messages)
        if result.truncated:
            raise _OutputError(INCOMPLETE) from None
        try:
            return validate(guard.parse_json(result.text))
        except ValueError:
            raise _OutputError(UNPARSEABLE) from None


def _classify(
    ctx, collected, model, usage, omitted, expected_ws: str | None = None, summaries=None
) -> tuple[dict[int, dict], str | None]:
    """``summaries`` (optional) is filled with ``id(block) -> {"text","stance"}``: the
    first summary a block's batches return."""
    classified: dict[int, dict] = {}
    fatal: str | None = None
    if summaries is None:
        summaries = {}
    for block in collected.holdings:
        if fatal is not None:
            if block.news and block.error is None:
                block.error = fatal
            continue
        if not block.news:
            continue
        for batch in _classify_batches(block.news, omitted):
            _ensure_workspace(ctx, expected_ws)
            try:
                data = _json_call(
                    ctx,
                    "briefing.classify",
                    _classify_messages(batch),
                    model=model,
                    max_tokens=CLASSIFY_MAX_TOKENS,
                    budget=CLASSIFY_BUDGET,
                    validate=_classify_result,
                    usage=usage,
                )
            except LlmError as exc:
                if block.error is None:
                    block.error = exc.message
                if exc.kind in FATAL_KINDS:
                    fatal = exc.message
                break
            except _OutputError as exc:
                if block.error is None:
                    block.error = str(exc)
                break
            items, summary = data
            classified.update(items)
            if summary is not None and id(block) not in summaries:
                summaries[id(block)] = summary
    return classified, fatal


def _highlights_instruction(params: dict, important: list[Source], classified: dict) -> str:
    count = params.get("highlight_count") or 4
    tone = params.get("tone") or ""
    focus = params.get("focus") or ""
    extra = params.get("extra") or ""
    parts = [
        f"请根据资料生成今日要点，共 {count} 条。",
        f"口吻：{tone}。" if tone else "",
        f"关注重点：{focus}。" if focus else "",
        '只输出 JSON 数组，不要输出其他文字，格式：[{"text": "要点文字，必须带来源编号 [n]"}]。',
    ]
    if extra:
        parts.append(f"补充要求：{extra}")
    impacts = []
    for source in important:
        impact = (classified.get(source.id) or {}).get("impact")
        if impact:
            impacts.append(f"- 资料 {source.id}：{impact}")
    if impacts:
        parts.append("已判为重要的新闻及其影响判断：\n" + "\n".join(impacts))
    return "\n".join(part for part in parts if part)


def _highlights_messages(
    params: dict, selected: list[Source], classified: dict
) -> list[dict]:
    instruction = _highlights_instruction(params, selected, classified)
    return _messages("【资料】\n" + guard.format_sources(selected) + "\n\n" + instruction)


def _highlight_items(data) -> list[str]:
    if not isinstance(data, list):
        raise ValueError("要点结果不是数组")
    out = []
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip():
            out.append(item["text"].strip())
    if not out:
        raise ValueError("要点结果为空")
    return out


def _digest_candidates(collected, classified: dict):
    candidates: list[Source] = []
    priority: dict[int, tuple] = {}
    for block in collected.holdings:
        rank = 0 if block.group == "持仓" else 4
        for source in block.news:
            meta = classified.get(source.id)
            if meta and meta.get("importance") == "重要":
                candidates.append(source)
                priority[source.id] = (rank, _time_key(source.time))
    for source in collected.overnight:
        candidates.append(source)
        priority[source.id] = (1, _time_key(source.time))
    for source in collected.macro:
        importance = (source.fields or {}).get("重要性")
        try:
            important = int(importance) >= 2
        except (TypeError, ValueError):
            important = False
        if important:
            candidates.append(source)
            priority[source.id] = (2, _time_key(source.time))
    for source in collected.market_news:
        candidates.append(source)
        priority[source.id] = (3, _time_key(source.time))
    return candidates, priority


def _select_digest(params, candidates, priority, classified, omitted) -> list[Source]:
    empty = _highlights_messages(params, [], classified)
    reserve = estimate_messages(empty) + 64
    budget = max(HIGHLIGHTS_BUDGET - reserve, 1)
    selected, dropped = guard.select_sources(
        candidates, budget, lambda source: priority.get(source.id, (9, 0.0))
    )
    selected.sort(key=lambda source: priority.get(source.id, (9, 0.0)))
    for _ in range(len(selected) + 1):
        if not selected:
            break
        if estimate_messages(_highlights_messages(params, selected, classified)) <= HIGHLIGHTS_BUDGET:
            break
        selected.pop()
        dropped += 1
    omitted["highlights"] = omitted.get("highlights", 0) + dropped
    return selected


def _verify_cited(text: str, by_id: dict[int, Source]) -> list:
    """Verify against only the sources the sentence cites (same result, far cheaper).

    ``guard.verify`` only compares numbers with the cited sources anyway; passing that
    subset keeps a 2000-article briefing linear instead of quadratic. A cited id that
    does not exist globally is still reported as "来源编号不存在".
    """
    cited = consistency.cited_ids(text)
    subset = [by_id[source_id] for source_id in cited if source_id in by_id]
    return guard.verify(text, subset)


def _summary_context(params: dict, selected: list[Source], classified: dict) -> list[str]:
    """Template wishes and the classify impacts as lines for the shared summary prompt."""
    lines = []
    if params.get("tone"):
        lines.append(f"口吻：{params['tone']}")
    if params.get("focus"):
        lines.append(f"关注重点：{params['focus']}")
    if params.get("extra"):
        lines.append(f"补充要求：{params['extra']}")
    for source in selected:
        impact = (classified.get(source.id) or {}).get("impact")
        if impact:
            lines.append(f"已判为重要的新闻 资料 {source.id} 的影响判断：{impact}")
    return lines


def _highlight_section(
    ctx,
    collected,
    params,
    settings,
    api_key,
    classified,
    model,
    usage,
    omitted,
    expected_ws: str | None = None,
    *,
    want_watch: bool = False,
    review_items: list[str] | None = None,
) -> dict:
    """Run the shared summary call, then the consistency review of the highlights.

    Returns the :func:`~panel.briefing.ai_parts.summary_section` result
    (``headline``, ``highlights``, ``watch``, ``review``).
    """
    from panel.briefing import ai_parts

    review_items = review_items or []
    candidates, priority = _digest_candidates(collected, classified)
    selected = _select_digest(params, candidates, priority, classified, omitted)
    result = ai_parts.summary_section(
        ctx,
        selected,
        model=model,
        usage=usage,
        count=params.get("highlight_count") or 4,
        want_watch=want_watch,
        review_items=review_items,
        extra_context=_summary_context(params, selected, classified),
        scene="briefing.highlights",
        expected_ws=expected_ws,
    )
    section = result["highlights"]
    if section["error"] is not None or not section["items"]:
        return result
    # 先把〔F编号〕填成“数值[来源]”：复核看到的是最终文字，也能按编号拿到对应来源（Q56）
    for item in section["items"]:
        item["text"] = facts.fill(item["text"], collected.sources)[0]

    if "briefing_highlights" not in (settings.get("consistency.scenes") or []):
        return result
    if not any(consistency.cited_ids(item["text"]) for item in section["items"]):
        return result
    _ensure_workspace(ctx, expected_ws)
    try:
        results, reviewed = consistency.review_highlights(
            ctx,
            settings,
            api_key,
            collected.sources,
            section["items"],
            model=model,
            omitted=omitted,
            usage=usage,
        )
    except LlmError as exc:
        section["error"] = exc.message
        return result
    if reviewed:
        section["consistency_done"] = True
    by_index = {item["index"]: item for item in results}
    for index, item in enumerate(section["items"], start=1):
        verdict = by_index.get(index)
        if verdict is not None:
            item["consistent"] = verdict["consistent"]
            item["consistency_reason"] = verdict["reason"]
    return result


def _focus_candidates(collected, classified: dict) -> list[tuple[Source, tuple]]:
    """Macro (>= 2 stars) first, then important holding notices, then the day's news."""
    out: list[tuple[Source, tuple]] = []
    for source in collected.macro:
        try:
            stars = int((source.fields or {}).get("重要性"))
        except (TypeError, ValueError):
            continue
        if stars >= 2:
            out.append((source, (0 if stars >= 3 else 1, _time_key(source.time))))
    for block in collected.holdings:
        if block.group != "持仓":
            continue
        for source in block.news:
            meta = classified.get(source.id) or {}
            if source.kind == "announcement" and meta.get("importance") == "重要":
                out.append((source, (2, _time_key(source.time))))
    meta_list = list(collected.market_meta or [])
    for index, source in enumerate(collected.market_news):
        group = (meta_list[index] if index < len(meta_list) else {}).get("group")
        rank = 3 if group == "与持仓相关" else 4 if group == "宏观政策" else 5
        out.append((source, (rank, _time_key(source.time))))
    return out


_FOREIGN_MARKER = re.compile(r"\s*\[\d+\]")


def strip_foreign_markers(text: str) -> str:
    """Drop ``[n]`` markers of another report's numbering (they would cite the wrong source here)."""
    return _FOREIGN_MARKER.sub("", text).strip()


def _previous_close_watch(ctx, today) -> list[str]:
    """Watch-item texts of the previous trading day's close report (empty when none)."""
    from panel.briefing import reports_repo
    from panel.market.calendar import load_calendar

    with ctx.lock:
        if ctx.conn is None:
            return []
        calendar = load_calendar(ctx.conn)
        previous = calendar.last_trading_day(today - timedelta(days=1))
        record = reports_repo.get(ctx.conn, previous.isoformat(), "close")
    if record is None or record.get("status") == "running":
        return []
    watch = (record.get("content") or {}).get("watch") or {}
    texts = []
    for item in watch.get("items") or []:
        text = item.get("text") if isinstance(item, dict) else None
        if isinstance(text, str) and text.strip():
            cleaned = strip_foreign_markers(text)
            if cleaned:
                texts.append(cleaned)
    return texts


def _is_trading_day(ctx, today) -> bool:
    from panel.market.calendar import load_calendar

    with ctx.lock:
        if ctx.conn is None:
            return today.weekday() < 5
        return load_calendar(ctx.conn).is_trading_day(today)


def _section_items(sources: list[Source]) -> list[dict]:
    return [
        {
            "source": source.id,
            "title": source.title,
            "time": source.time,
            "url": source.url,
            "fields": source.fields,
        }
        for source in sources
    ]


def _market_items(collected) -> list[dict]:
    items = _section_items(collected.market_news)
    meta = list(collected.market_meta or [])
    for index, item in enumerate(items):
        extra = meta[index] if index < len(meta) else {}
        item["group"] = extra.get("group") or "其他要闻"
        item["outlets"] = list(extra.get("outlets") or [])
        item["fresh"] = bool(extra.get("fresh"))
    return items


def _holdings_content(collected, classified, by_id, summaries=None) -> tuple[list[dict], list]:
    holdings = []
    checks = []
    summaries = summaries or {}
    for block in collected.holdings:
        news = []
        for source in block.news:
            meta = classified.get(source.id) or {}
            impact = meta.get("impact")
            item_checks = _verify_cited(impact, by_id) if impact else []
            checks.extend(item_checks)
            news.append(
                {
                    "source": source.id,
                    "kind": source.kind,
                    "title": source.title,
                    "time": source.time,
                    "url": source.url,
                    "importance": meta.get("importance"),
                    "impact": impact,
                    "checks": [asdict(check) for check in item_checks],
                }
            )
        summary = None
        found = summaries.get(id(block))
        if found and block.news:
            summary_checks = _verify_cited(found["text"], by_id)
            checks.extend(summary_checks)
            summary = {
                "text": found["text"],
                "stance": found.get("stance"),
                "checks": [asdict(check) for check in summary_checks],
            }
        holdings.append(
            {
                "instrument": block.instrument,
                "group": block.group,
                "news": news,
                "error": block.error,
                "quote": getattr(block, "quote", None),
                "settle": getattr(block, "settle", None),
                "summary": summary,
            }
        )
    return holdings, checks


def run(
    ctx,
    collected,
    template: dict,
    settings: dict,
    api_key: str | None,
    *,
    expected_ws: str | None = None,
) -> dict:
    """Generate the content dict for one briefing (never raises for model failures)."""
    params = dict(template.get("params") or {})
    model = params.get("model") or None
    usage = _Usage()
    omitted = {"classify": 0, "highlights": 0, "review": 0}
    summaries: dict[int, dict] = {}
    _ensure_workspace(ctx, expected_ws)

    today = collected.window_end.date()
    want_watch = _is_trading_day(ctx, today)
    review_items = _previous_close_watch(ctx, today) if want_watch else []

    headline = None
    focus = {"items": [], "error": None}
    watch = {"items": [], "error": None}
    review = {"items": [], "error": None}
    highlights = {"items": [], "error": None, "consistency_done": False}

    def unavailable(message: str) -> None:
        highlights["error"] = message
        focus["error"] = message
        if want_watch:
            watch["error"] = message
        if review_items:
            review["error"] = message

    reason = _unavailable(settings, api_key)
    if reason is not None:
        classified = {}
        for block in collected.holdings:
            if block.news and block.error is None:
                block.error = reason
        unavailable(reason)
    else:
        classified, fatal = _classify(
            ctx, collected, model, usage, omitted, expected_ws=expected_ws, summaries=summaries
        )
        if fatal is not None:
            for block in collected.holdings:
                if block.news and block.error is None:
                    block.error = fatal
            unavailable(fatal)
        else:
            from panel.briefing import ai_parts

            result = _highlight_section(
                ctx,
                collected,
                params,
                settings,
                api_key,
                classified,
                model,
                usage,
                omitted,
                expected_ws=expected_ws,
                want_watch=want_watch,
                review_items=review_items,
            )
            highlights = result["highlights"]
            headline = result["headline"]
            watch = result["watch"]
            review = {
                "items": [{**item, "from": "close"} for item in result["review"]["items"]],
                "error": result["review"]["error"],
            }
            picked = ai_parts.pick_focus(_focus_candidates(collected, classified))
            if result.get("fatal"):  # quota/auth: no more model calls
                focus["error"] = highlights["error"]
            elif picked:
                sectors, sector_error = market.sector_whitelist(settings)  # network: no lock
                focus = ai_parts.focus_section(
                    ctx, picked, sectors, model=model, usage=usage, expected_ws=expected_ws
                )
                if sector_error and focus["error"] is None:
                    focus["error"] = sector_error

    by_id = {source.id: source for source in collected.sources}
    holdings, impact_checks = _holdings_content(collected, classified, by_id, summaries)
    all_checks = list(impact_checks)
    texts = [item["text"] for item in highlights["items"]]
    texts += [item["text"] for item in watch["items"]]
    if headline:
        texts.append(headline["text"])
    for item in focus["items"]:
        if item.get("analysis"):
            texts.append(item["analysis"]["text"])
    for item in review["items"]:
        if item.get("reason"):
            texts.append(item["reason"]["text"])
    for text in texts:
        all_checks.extend(_verify_cited(text, by_id))

    return {
        "signal": market.overnight_signal_of(collected),
        "headline": headline,
        "highlights": highlights,
        "focus": focus,
        "watch": watch,
        "review": review,
        "holdings": holdings,
        "macro": {
            "items": _section_items(collected.macro),
            "error": collected.errors.get("macro"),
        },
        "overnight": {
            "items": _section_items(collected.overnight),
            "error": collected.errors.get("overnight"),
        },
        "market_news": {
            "items": _market_items(collected),
            "error": collected.errors.get("market_news"),
        },
        "verification": guard.summary(all_checks),
        "omitted": omitted,
        "usage": usage.as_dict(),
    }
