"""Plain-text version of a due-diligence report (for export and the archive area)."""

from panel.ai import consistency
from panel.dd import framework

FAILED_MARK = "（复核未通过）"
_NOTHING = "暂无"


def _refs(record: dict) -> dict[int, dict]:
    """``library_refs`` keys are strings after a JSON round trip."""
    out: dict[int, dict] = {}
    refs = (record.get("content") or {}).get("library_refs") or {}
    for key, value in refs.items():
        try:
            out[int(key)] = value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            continue
    return out


def _citations(record: dict, texts: list[str]) -> list[dict]:
    by_id = {}
    for source in record.get("sources") or []:
        if isinstance(source, dict) and source.get("id") is not None:
            by_id[int(source["id"])] = source
    refs = _refs(record)
    cited: set[int] = set()
    for text in texts:
        cited.update(consistency.cited_ids(text or ""))
    out = []
    for sid in sorted(cited):
        source = by_id.get(sid)
        if source is None:
            continue
        cite = {
            "id": sid,
            "title": source.get("title"),
            "time": source.get("time"),
            "url": source.get("url"),
        }
        ref = refs.get(sid)
        if ref:
            cite["item_id"] = ref.get("item_id")
            cite["page"] = ref.get("page")
        out.append(cite)
    return out


def _checkpoint_line(item: dict) -> str:
    label = framework.STATUS_LABELS.get(item.get("status"), "待补充")
    title = item.get("title") or item.get("id") or ""
    text = item.get("text")
    if text:
        line = f"【{label}】{title}：{text}"
        if (item.get("consistency") or {}).get("consistent") is False:
            line += FAILED_MARK
        return line
    return f"【{label}】{title}：{item.get('reason') or item.get('missing') or _NOTHING}"


def report_text(subject: dict, record: dict) -> tuple[str, list[dict]]:
    """Return ``(text, citations)``; citations match ``library.export.source_line`` input."""
    content = record.get("content") or {}
    day = str(record.get("created_at") or "")[:10]
    lines = [f"{subject.get('name') or ''} 尽调报告（{day}）", ""]
    texts: list[str] = []

    summary = content.get("summary") or {}
    if summary.get("text"):
        lines += ["摘要", summary["text"], ""]
        texts.append(summary["text"])

    for part in content.get("parts") or []:
        lines.append(f"{part.get('key')}、{part.get('title')}")
        for item in part.get("checkpoints") or []:
            lines.append(_checkpoint_line(item))
            if item.get("text"):
                texts.append(item["text"])
            for question in item.get("questions") or []:
                lines.append(f"    访谈问题：{question}")
        lines.append("")

    checklists = content.get("checklists") or {}
    materials = checklists.get("materials") or []
    if materials:
        lines.append("待补充材料")
        for entry in materials:
            line = f"- {entry.get('checkpoint')} {entry.get('text')}"
            if entry.get("note"):
                line += f"（{entry['note']}）"
            lines.append(line)
        lines.append("")
    questions = checklists.get("questions") or []
    if questions:
        lines.append("访谈问题")
        for entry in questions:
            lines.append(f"- {entry.get('checkpoint')} {entry.get('text')}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n", _citations(record, texts)
