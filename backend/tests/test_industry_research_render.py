"""Industry research plain-text version."""

from panel.industry_research import render


def _record():
    return {
        "created_at": "2026-11-15 09:00:00",
        "sources": [{"id": 1, "title": "研报A", "time": "2026-11-01", "url": "http://x"}],
        "content": {
            "summary": {"title": "摘要", "text": "行业整体平稳[1]。", "checks": []},
            "parts": [
                {"key": "1", "title": "产业链", "points": [
                    {"id": "1-1", "title": "产业链结构", "status": "grounded",
                     "text": "上游集中[1]。", "reason": None, "missing": None,
                     "consistency": {"consistent": False, "reason": "x"}},
                    {"id": "1-2", "title": "成本与价格传导", "status": "missing", "text": None,
                     "reason": "资料库中暂无该行业资料", "missing": None, "consistency": None},
                ]},
                {"key": "2", "title": "供需", "points": [
                    {"id": "2-1", "title": "需求驱动", "status": "grounded",
                     "text": "需求回暖。", "reason": None, "missing": None, "consistency": None},
                ]},
            ],
            "checklists": {"materials": [
                {"point": "1-2", "text": "主要原材料价格走势", "note": "资料库中暂无该行业资料"},
                {"point": "3-1", "text": "行业内主要公司营收", "note": None},
            ]},
            "library_refs": {"1": {"item_id": 3, "page": 2}},
        },
    }


def test_report_text_sections_and_checklist():
    text, cites = render.report_text({"kind": "industry", "name": "半导体"}, _record())
    lines = text.splitlines()
    assert lines[0] == "半导体 行业研究（2026-11-15）"
    assert "摘要" in lines and "行业整体平稳[1]。" in lines
    assert "1、产业链" in lines and "2、供需" in lines
    assert "【有依据】产业链结构：上游集中[1]。（复核未通过）" in lines
    assert "【资料不足】成本与价格传导：资料库中暂无该行业资料" in lines
    assert "【有依据】需求驱动：需求回暖。" in lines
    assert "建议去找的资料" in lines
    assert "- 要点 1-2 成本与价格传导：主要原材料价格走势（资料库中暂无该行业资料）" in lines
    assert "- 要点 3-1 ：行业内主要公司营收" in lines
    assert cites == [{"id": 1, "title": "研报A", "time": "2026-11-01", "url": "http://x",
                      "item_id": 3, "page": 2}]


def test_stock_summary_uses_kind_title():
    rec = _record()
    rec["content"]["summary"].pop("title")
    text, _ = render.report_text({"kind": "stock", "name": "某公司"}, rec)
    assert "对这家公司意味着什么" in text.splitlines()
