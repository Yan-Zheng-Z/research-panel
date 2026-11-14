"""晨报只保留已核实数字（用户 2026-11-04 决定）。

所有 AI 文字（今日要点、复核理由、每条新闻的影响、持仓一句话结论）都用来源
重新核对一遍：未核实的数字替换为删除标记，剩下的数字全部已核实。生成晨报时、
读取旧晨报时、归档时都经过这里。清理是幂等的，不修改传入的记录。
"""

import copy
import re

from panel.ai import facts, guard
from panel.ai.consistency import cited_ids


def _sources(raw) -> dict[int, guard.Source]:
    out = {}
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        try:
            source = guard.Source(
                id=int(item["id"]),
                kind=str(item.get("kind") or ""),
                title=str(item.get("title") or ""),
                time=item.get("time"),
                text=str(item.get("text") or ""),
                url=item.get("url"),
                fields=item.get("fields"),
                keywords=list(item.get("keywords") or []),
            )
        except (KeyError, TypeError, ValueError):
            continue
        out[source.id] = source
    return out


def _with_citations(text: str, fallback: list[int]) -> tuple[str, int]:
    """复核理由通常不标来源：按它所复核的要点引用的来源核对（在句尾临时补上编号）。"""
    if cited_ids(text) or not fallback:
        return text, 0
    suffix = "".join(f"[{i}]" for i in fallback)
    return text + suffix, len(suffix)


def _clean_text(
    text: str, by_id: dict[int, guard.Source], fallback: list[int] | None = None
) -> tuple[str, list[dict], int]:
    """Return ``(cleaned text, checks of the cleaned text, numbers removed)``."""
    # 先把模型写的〔F编号〕换成程序数值 + 来源编号（数字由程序填写，Q52–Q54）
    text, unknown = facts.fill(text, list(by_id.values()))
    text, dropped = drop_clauses_citing_missing(text, by_id)
    cleaned, checks, removed = _verify_and_strip(text, by_id, fallback)
    return cleaned, checks, removed + unknown + dropped


_CLAUSE = re.compile(r"[^，,；;。！？\n]*[，,；;。！？\n]?")


def drop_clauses_citing_missing(text: str, by_id: dict[int, guard.Source]) -> tuple[str, int]:
    """引用了不存在的来源编号的分句是编造的：整句删掉，而不只是删其中的数字（Q60）。

    Returns ``(text, numbers removed with the dropped clauses)``.
    """
    if not by_id or not cited_ids(text):
        return text, 0
    kept, dropped = [], 0
    for clause in _CLAUSE.findall(text):
        if clause and any(i not in by_id for i in cited_ids(clause)):
            dropped += len(guard.extract_numbers(clause))
            continue
        kept.append(clause)
    out = "".join(kept)
    return (out.rstrip("，,；;、") if out != text else text), dropped


_drop_clauses_citing_missing = drop_clauses_citing_missing  # 旧名，保留兼容
clean_text = _clean_text  # 公开名：尽调报告复用同一条清洗链


def _verify_and_strip(
    text: str, by_id: dict[int, guard.Source], fallback: list[int] | None = None
) -> tuple[str, list[dict], int]:
    text, added = _with_citations(text, fallback or [])
    subset = [by_id[i] for i in cited_ids(text) if i in by_id]
    checks = guard.verify(text, subset)
    if added:
        # 临时补的编号只用于核对，不留在文字里
        removed = sum(1 for c in checks if c.status == "unverified")
        if removed:
            text = guard.strip_unverified(text, checks)
        return text[:-added], [], removed
    removed = sum(1 for c in checks if c.status == "unverified")
    if removed:
        text = guard.strip_unverified(text, checks)
        checks = guard.verify(text, subset)  # 删除标记里没有数字：剩下的都已核实
    return text, [c.__dict__.copy() for c in checks if c.status == "verified"], removed


def clean_content(content: dict, sources) -> dict:
    """A cleaned copy of a briefing ``content`` dict."""
    out = copy.deepcopy(content or {})
    by_id = _sources(sources)
    kept = 0
    removed = int((out.get("verification") or {}).get("removed") or 0)

    def fix(item: dict, key: str, *, store_checks: bool = True, fallback=None) -> None:
        nonlocal kept, removed
        text = item.get(key)
        if not isinstance(text, str) or not text:
            return
        cleaned, checks, gone = _clean_text(text, by_id, fallback)
        item[key] = cleaned
        removed += gone
        if store_checks:
            item["checks"] = checks
            kept += len(checks)
        item.pop("stripped_text", None)

    for item in (out.get("highlights") or {}).get("items") or []:
        fix(item, "text")
        fix(item, "consistency_reason", store_checks=False, fallback=cited_ids(item.get("text") or ""))
    if isinstance(out.get("highlights"), dict) and out["highlights"].get("items"):
        # 整条都是编造的（分句全部引用不存在的来源）：不显示空要点
        out["highlights"]["items"] = [i for i in out["highlights"]["items"] if (i.get("text") or "").strip()]
    for holding in out.get("holdings") or []:
        for news in holding.get("news") or []:
            fix(news, "impact")
        if isinstance(holding.get("summary"), dict):
            fix(holding["summary"], "text")
    def fix_text_dict(parent, key: str) -> None:
        if isinstance(parent, dict) and isinstance(parent.get(key), dict):
            fix(parent[key], "text")

    fix_text_dict(out, "headline")
    for item in (out.get("focus") or {}).get("items") or []:
        fix_text_dict(item, "analysis")
    for item in (out.get("watch") or {}).get("items") or []:
        if isinstance(item, dict):
            fix(item, "text")
    for item in (out.get("review") or {}).get("items") or []:
        fix_text_dict(item, "reason")
    for angle in out.get("angles") or []:
        fix_text_dict(angle, "analysis")
    movers = out.get("movers")  # 周报 / 月报：涨跌前后三的持仓，每只带“异常波动原因”
    for mover in movers if isinstance(movers, list) else []:
        fix_text_dict(mover, "reason")
    out["verification"] = {"total": kept, "verified": kept, "unverified": 0, "removed": removed}
    out.pop("stripped", None)
    return out


def clean_record(record: dict) -> dict:
    """A copy of a stored briefing record whose content has no unverified numbers."""
    out = dict(record)
    out["content"] = clean_content(record.get("content") or {}, record.get("sources"))
    return out
