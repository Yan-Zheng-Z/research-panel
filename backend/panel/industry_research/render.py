"""Plain-text version of an industry research report (for export and the archive area)."""

from panel.dd import render as dd_render
from panel.industry_research import framework, generate

FAILED_MARK = "（复核未通过）"
CHECKLIST_TITLE = "建议去找的资料"
_NOTHING = "暂无"


def _point_line(item: dict) -> str:
    label = framework.STATUS_LABELS.get(item.get("status"), framework.STATUS_LABELS["missing"])
    title = item.get("title") or item.get("id") or ""
    text = item.get("text")
    if text:
        line = f"【{label}】{title}：{text}"
        if (item.get("consistency") or {}).get("consistent") is False:
            line += FAILED_MARK
        return line
    return f"【{label}】{title}：{item.get('reason') or item.get('missing') or _NOTHING}"


def report_text(subject: dict, record: dict) -> tuple[str, list[dict]]:
    """Return ``(text, citations)``; citations match ``library.export.source_line`` input.

    ``subject`` is ``{"kind", "name", ...}``; the saved record carries everything else."""
    content = record.get("content") or {}
    day = str(record.get("created_at") or "")[:10]
    lines = [f"{subject.get('name') or ''} 行业研究（{day}）", ""]
    texts: list[str] = []

    summary = content.get("summary") or {}
    if summary.get("text"):
        default = generate.SUMMARY_TITLES.get(subject.get("kind") or "industry", "摘要")
        lines += [summary.get("title") or default, summary["text"], ""]
        texts.append(summary["text"])

    titles: dict[str, str] = {}
    for part in content.get("parts") or []:
        lines.append(f"{part.get('key')}、{part.get('title')}")
        for item in part.get("points") or []:
            titles[item.get("id")] = item.get("title") or ""
            lines.append(_point_line(item))
            if item.get("text"):
                texts.append(item["text"])
        lines.append("")

    materials = (content.get("checklists") or {}).get("materials") or []
    if materials:
        lines.append(CHECKLIST_TITLE)
        for entry in materials:
            pid = entry.get("point")
            head = " ".join(x for x in ("要点", str(pid), titles.get(pid, "")) if x)
            line = f"- {head}：{entry.get('text') or ''}"
            if entry.get("note"):
                line += f"（{entry['note']}）"
            lines.append(line)
        lines.append("")

    return "\n".join(lines).rstrip() + "\n", dd_render._citations(record, texts)
