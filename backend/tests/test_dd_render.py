"""Plain-text version of a due-diligence report."""

import json

from panel.dd import framework, render
from panel.library.export import source_line

SUBJECT = {"id": 1, "name": "测试基金", "kind": "public"}


def _cp(cid, status, text=None, **extra):
    cp = framework.checkpoint(cid)
    base = {"id": cid, "title": cp.title, "status": status, "text": text, "checks": [],
            "sources": [], "missing": None, "reason": None, "questions": [], "groups": [],
            "consistency": None}
    base.update(extra)
    return base


def _record(consistency=None):
    parts = []
    for key, title in framework.PARTS:
        cps = [c for c in framework.CHECKPOINTS if c.part == key]
        items = [_cp(c.id, "missing", reason="暂无资料") for c in cps]
        parts.append({"key": key, "title": title, "error": None, "checkpoints": items})
    parts[0]["checkpoints"][0] = _cp("1-1", "grounded", "经理从业十年[1]。", consistency=consistency)
    parts[0]["checkpoints"][1] = _cp(
        "1-2", "interview", None, questions=["近三年核心人员有没有离职？"], reason="需面谈")
    content = {
        "summary": {"text": "整体来看规模稳定[2]。", "checks": []},
        "parts": parts,
        "checklists": {
            "materials": [{"checkpoint": "1-3", "text": "公司股权结构图", "note": None}],
            "questions": [{"checkpoint": "1-2", "text": "近三年核心人员有没有离职？"}],
        },
        "library_refs": {1: {"item_id": 7, "page": 3}},
    }
    sources = [
        {"id": 1, "kind": "资料", "title": "年报.pdf", "time": "2026-01-01", "text": "x", "url": None},
        {"id": 2, "kind": "数据", "title": "规模", "time": "2026-11-01", "text": "y",
         "url": "http://e.example/a"},
        {"id": 3, "kind": "数据", "title": "未引用", "time": None, "text": "z", "url": None},
    ]
    # JSON round trip: library_refs keys become strings
    rec = {"status": "done", "created_at": "2026-11-15 10:00:00", "content": content,
           "sources": sources}
    return json.loads(json.dumps(rec))


def test_report_text_order_and_questions():
    text, cites = render.report_text(SUBJECT, _record())
    assert text.startswith("测试基金 尽调报告（2026-11-15）")
    marks = ["摘要", "1、团队与治理", "2、投资策略", "5、运营与合规", "待补充材料", "访谈问题\n"]
    pos = [text.index(m) for m in marks]
    assert pos == sorted(pos)
    assert "【有依据】核心人员背景：经理从业十年[1]。" in text
    assert "【需要访谈】团队稳定性：需面谈\n    访谈问题：近三年核心人员有没有离职？" in text
    assert "【待补充】股权结构与利益绑定：暂无资料" in text
    assert "- 1-3 公司股权结构图" in text
    assert [c["id"] for c in cites] == [1, 2]  # only cited sources, in id order
    assert cites[0]["page"] == 3 and cites[0]["item_id"] == 7
    assert source_line(cites[0]) == "[1] 年报.pdf 第 3 页 2026-01-01"
    assert source_line(cites[1]) == "[2] 规模 http://e.example/a 2026-11-01"


def test_report_text_marks_failed_consistency():
    text, _ = render.report_text(
        SUBJECT, _record({"consistent": False, "reason": "数字对不上"}))
    assert "经理从业十年[1]。（复核未通过）" in text
    ok, _ = render.report_text(SUBJECT, _record({"consistent": True, "reason": ""}))
    assert "复核未通过" not in ok
