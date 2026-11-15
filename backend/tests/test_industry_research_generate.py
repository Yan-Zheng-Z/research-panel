"""Industry research report generation (fake model only, never a real call)."""

import json
import re

import pytest

from panel.ai import guard
from panel.industry_research import framework, generate, template
from panel.industry_research.sources import Gathered
from panel.llm import service as llm_service
from panel.llm.client import ChatResult, LlmError


def _points(kind):
    if kind == "fund":
        return [p for i in (1, 2) for p in framework.fund_points(i)]
    return framework.points_for(kind)


def _num(pid: str) -> int:
    return 10 + int(pid[0]) * 10 + int(pid[2])


def _gathered(kind="industry", empty=(), errors=None, notes=None) -> Gathered:
    points = _points(kind)
    sources, by = [], {}
    for n, p in enumerate(points, start=1):
        if p.id in empty:
            by[p.id] = []
            continue
        sources.append(guard.Source(
            id=n, kind="数据", title=f"{p.id} 资料", time="2026-11-01",
            text=f"{p.title}相关规模 {_num(p.id)} 亿元。"))
        by[p.id] = [n]
    g = Gathered(subject={"kind": kind, "name": "电子"}, sources=sources, by_point=by,
                 errors=errors or {}, notes=notes or {})
    if kind == "fund":
        g.sections = [{"index": 1, "industry": "电子", "weight_pct": 23.4512},
                      {"index": 2, "industry": "医药", "weight_pct": 10.0}]
        g.sources.append(guard.Source(id=len(g.sources) + 1, kind="数据", title="行业权重", time=None,
                                      text="电子合计占比 23.45%"))
        g.summary_sources = [g.sources[-1].id]
    return g


def _grounded(g, pid) -> dict:
    return {"id": pid, "status": "有依据", "text": f"规模{_num(pid)}亿元[{g.by_point[pid][0]}]",
            "missing": ""}


def _ids(prompt: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"要点 (\d-\d)", prompt)))


class FakeModel:
    def __init__(self, g, parts=None, review=None, summary=None):
        self.g, self.parts, self.review, self.summary = g, parts or {}, review, summary
        self.scenes, self.prompts = [], []

    def _reply(self, scene, prompt):
        if scene == "industry_part":
            reply = self.parts.get(_ids(prompt)[0][0])
            if reply is None:
                return [_grounded(self.g, pid) for pid in _ids(prompt)]
        elif scene in ("industry_review", "briefing.review"):
            reply = self.review
            if reply is None:
                count = len(re.findall(r"^\d+\. ", prompt.split("【待复核要点】")[1], re.M))
                return [{"index": i, "consistent": True, "reason": "一致"} for i in range(1, count + 1)]
        else:
            reply = self.summary if self.summary is not None else {"summary": "整体概括[1]"}
        if callable(reply) and not isinstance(reply, Exception):
            reply = reply(prompt)
        return reply

    def __call__(self, ctx, scene, messages, **kwargs):
        prompt = messages[-1]["content"]
        self.scenes.append(scene)
        self.prompts.append(prompt)
        reply = self._reply(scene, prompt)
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        return ChatResult(
            text=text, model="deepseek-flash", served_model="deepseek-flash",
            prompt_tokens=10, completion_tokens=5, truncated=False, cached=False)


def _run(ctx, monkeypatch, gathered=None, progress=None, params=None, **kw):
    g = gathered or _gathered()
    fake = FakeModel(g, **kw)
    monkeypatch.setattr(llm_service, "call", fake)
    content = generate.run(
        ctx, g, {"params": {**template.DEFAULT_PARAMS, **(params or {})}},
        on_progress=progress.append if progress is not None else None)
    return content, fake


def _pt(content, pid) -> dict:
    for part in content["parts"]:
        for item in part["points"]:
            if item["id"] == pid:
                return item
    raise KeyError(pid)


def _part(content, key) -> dict:
    return next(p for p in content["parts"] if p["key"] == key)


def test_four_part_calls_and_one_summary(ctx, monkeypatch):
    progress = []
    content, fake = _run(ctx, monkeypatch, progress=progress,
                         params={"writing": "结论先行", "tone": "客观、简洁"})
    assert fake.scenes == ["industry_part"] * 4 + ["industry_review", "industry_summary"]
    assert progress == ["第 1 部分", "第 2 部分", "第 3 部分", "第 4 部分", "复核", "摘要"]
    assert content["usage"]["calls"] == 6
    assert [p["key"] for p in content["parts"]] == ["1", "2", "3", "4"]
    assert [p["title"] for p in content["parts"]] == [t for _, t in framework.PARTS]
    one = _pt(content, "1-1")
    assert one["status"] == "grounded" and one["text"] == f"规模{_num('1-1')}亿元[1]"
    assert one["sources"] == [1] and one["missing"] is None and one["reason"] is None
    assert one["checks"] and one["checks"][0]["status"] == "verified"
    assert one["consistency"] == {"consistent": True, "reason": "一致"}
    assert content["summary"]["title"] == "摘要" and content["summary"]["text"] == "整体概括[1]"
    assert content["summary_error"] is None and content["consistency_done"] is True
    first = fake.prompts[0]
    assert "结论先行" in first and "150" in first and "客观、简洁" in first
    assert framework.point("1-1").question in first
    assert "只用【资料】回答" in first and "不给买卖建议" in first and "不做盈利预测" in first
    assert "资料不足" in first and "id 只写编号（如 1-1）" in first
    assert "【资料 1】" in first and "【资料 5】" not in first
    assert generate.ESTIMATE == {"industry": 91800, "stock": 91800, "fund": 75300}


def test_point_without_sources_skips_model(ctx, monkeypatch):
    part1 = ["1-1", "1-2", "1-3"]
    content, fake = _run(ctx, monkeypatch, gathered=_gathered(
        empty=part1, notes={"1-1": "资料库中暂无该行业资料"}))
    assert fake.scenes.count("industry_part") == 3
    assert not any("要点 1-" in p for s, p in zip(fake.scenes, fake.prompts) if s == "industry_part")
    one = _pt(content, "1-1")
    assert one["status"] == "missing" and one["text"] is None
    assert one["reason"] == "资料库中暂无该行业资料" and one["sources"] == []
    assert _part(content, "1")["error"] is None


def test_grounded_without_valid_citation_becomes_missing(ctx, monkeypatch):
    parts = {"1": [
        {"id": "1-1", "status": "有依据", "text": f"规模{_num('1-2')}亿元[2]"},  # another point's source
        {"id": "1-2", "status": "有依据", "text": "团队稳定"},
        {"id": "1-3", "status": "有依据", "text": "规模99亿元[77]"},
    ]}
    content, _ = _run(ctx, monkeypatch, parts=parts)
    for pid in ("1-1", "1-2", "1-3"):
        item = _pt(content, pid)
        assert item["status"] == "missing", pid
        assert item["reason"] == generate.NO_CITATION
        assert item["text"] is None and item["checks"] == []
    assert _pt(content, "2-1")["status"] == "grounded"


def test_fetch_error_blocks_grounded_status(ctx, monkeypatch):
    g = _gathered(errors={"4-3": ["板块表现", "当日行情"]})
    content, _ = _run(ctx, monkeypatch, gathered=g)
    item = _pt(content, "4-3")
    assert item["status"] == "missing"
    assert item["reason"] == "数据暂时取不到：板块表现、当日行情"
    assert item["text"] is None
    assert _pt(content, "4-1")["status"] == "grounded"


def test_prefixed_point_ids_are_accepted(ctx, monkeypatch):
    parts = {"1": "[" + ",".join([
        '{"id": "检查点 1-1", "status": "有依据", "text": "有资料[1]"}',
        '{"id": "要点1-2", "status": "资料不足", "text": "", "missing": "价格走势"}',
        '{"id": " 1-3 ", "status": "待补充", "text": "", "missing": "毛利率"}',
    ]) + "]\n\n注：以上未复述数字。"}
    content, _ = _run(ctx, monkeypatch, parts=parts)
    assert _pt(content, "1-1")["status"] == "grounded"
    assert _pt(content, "1-2")["status"] == "missing"
    assert _pt(content, "1-2")["reason"] is None
    assert _pt(content, "1-2")["missing"] == "价格走势"
    assert _pt(content, "1-3")["status"] == "missing" and _pt(content, "1-3")["missing"] == "毛利率"


def test_invalid_status_becomes_no_result(ctx, monkeypatch):
    parts = {"1": [{"id": "1-1", "status": "很好", "text": "x[1]"}]}
    content, _ = _run(ctx, monkeypatch, parts=parts)
    assert _pt(content, "1-1")["status"] == "missing"
    assert _pt(content, "1-1")["reason"] == generate.NO_RESULT
    assert _pt(content, "1-2")["reason"] == generate.NO_RESULT


def test_part_failure_marks_all_part_points(ctx, monkeypatch):
    content, fake = _run(ctx, monkeypatch, parts={"2": "不是 JSON"})
    part = _part(content, "2")
    assert part["error"] == generate.UNPARSEABLE
    for item in part["points"]:
        assert item["status"] == "missing" and item["reason"] == generate.PART_FAILED
        assert item["text"] is None
    assert _part(content, "3")["error"] is None
    assert content["usage"]["calls"] == 7  # one retry
    assert content["summary"] is not None


def test_fatal_error_stops_remaining_parts(ctx, monkeypatch):
    content, fake = _run(ctx, monkeypatch, parts={"2": LlmError("quota", "今日额度已用完")})
    assert fake.scenes == ["industry_part", "industry_part"]
    assert _part(content, "1")["error"] is None
    for key in ("2", "3", "4"):
        part = _part(content, key)
        assert part["error"] == "今日额度已用完"
        for item in part["points"]:
            assert item["status"] == "missing" and item["reason"] == "今日额度已用完"
    assert content["summary"] is None and content["summary_error"] == "今日额度已用完"
    assert content["consistency_done"] is False


def test_no_grounded_summary_without_model_call(ctx, monkeypatch):
    def all_missing(prompt):
        return [{"id": pid, "status": "资料不足", "missing": "缺资料"} for pid in _ids(prompt)]

    content, fake = _run(ctx, monkeypatch, parts={k: all_missing for k, _ in framework.PARTS})
    assert "industry_summary" not in fake.scenes and "industry_review" not in fake.scenes
    assert content["summary"] == {"title": "摘要", "text": generate.NO_GROUNDED_SUMMARY, "checks": []}
    assert content["summary_error"] is None and content["consistency_done"] is False
    assert content["usage"]["calls"] == 4


def test_library_error_summary_text(ctx, monkeypatch):
    def all_missing(prompt):
        return [{"id": pid, "status": "资料不足", "missing": "缺资料"} for pid in _ids(prompt)]

    g = _gathered()
    g.library_error = "资料库检索不可用"
    content, _ = _run(ctx, monkeypatch, gathered=g, parts={k: all_missing for k, _ in framework.PARTS})
    assert content["summary"]["text"] == generate.LIBRARY_DOWN_SUMMARY
    assert content["library_error"] == "资料库检索不可用"


def test_summary_skips_review_flagged_conclusions(ctx, monkeypatch):
    review = [{"index": 1, "consistent": False, "reason": "夸大"}]
    content, fake = _run(ctx, monkeypatch, review=review)
    conclusions = fake.prompts[fake.scenes.index("industry_summary")].split("【已核实结论】")[1]
    assert "- 1-1 " not in conclusions and "- 1-2 " in conclusions
    assert _pt(content, "1-1")["status"] == "grounded"


def test_fund_sections_titled_by_industry(ctx, monkeypatch):
    content, fake = _run(ctx, monkeypatch, gathered=_gathered("fund"))
    assert fake.scenes == ["industry_part"] * 2 + ["industry_review", "industry_summary"]
    assert [p["key"] for p in content["parts"]] == ["1", "2"]
    assert [p["title"] for p in content["parts"]] == ["电子（合计占比 23.45%）", "医药（合计占比 10.00%）"]
    assert [i["id"] for i in _part(content, "2")["points"]] == ["2-1", "2-2", "2-3", "2-4"]
    assert "电子（合计占比 23.45%）" in fake.prompts[0]
    summary_prompt = fake.prompts[fake.scenes.index("industry_summary")]
    assert "【资料 9】" in summary_prompt  # the weight source rides along for fund summaries
    assert content["summary"]["title"] == "这只基金的行业押注"
    assert "押注了哪些行业" in summary_prompt


def test_summary_title_by_kind(ctx, monkeypatch):
    for kind, title in generate.SUMMARY_TITLES.items():
        content, fake = _run(ctx, monkeypatch, gathered=_gathered(kind))
        assert content["summary"]["title"] == title
        assert title in fake.prompts[fake.scenes.index("industry_summary")]
    stock, fake = _run(ctx, monkeypatch, gathered=_gathered("stock"))
    assert len(stock["parts"][0]["points"]) == 4  # 1-4 only for stock
    assert "不给买卖建议" in fake.prompts[fake.scenes.index("industry_summary")]


def test_materials_use_appendix_text_only(ctx, monkeypatch):
    g = _gathered()
    parts = {
        "1": [{"id": "1-1", "status": "资料不足", "missing": "请提供产业链图"},
              _grounded(g, "1-2"), _grounded(g, "1-3")],
        "4": [{"id": "4-1", "status": "资料不足", "missing": "缺月度库存"},
              {"id": "4-2", "status": "资料不足"},
              {"id": "4-3", "status": "资料不足", "missing": "无"}],
    }
    content, _ = _run(ctx, monkeypatch, gathered=g, parts=parts)
    materials = content["checklists"]["materials"]
    assert [m["point"] for m in materials] == ["1-1", "4-1", "4-2"]  # 4-3 never listed
    assert materials[0]["text"] == framework.point("1-1").materials
    assert materials[0]["note"] == "请提供产业链图"
    assert materials[2]["text"] == framework.point("4-2").materials
    # fund points keep the union of the non-market materials; empty text is never listed
    def miss(prompt):
        return [{"id": pid, "status": "资料不足"} for pid in _ids(prompt)]

    content, _ = _run(ctx, monkeypatch, gathered=_gathered("fund"), parts={"1": miss, "2": miss})
    listed = [m["point"] for m in content["checklists"]["materials"]]
    assert listed == ["1-1", "1-2", "1-3", "1-4", "2-1", "2-2", "2-3", "2-4"]
    assert all(m["text"] for m in content["checklists"]["materials"])


def test_review_uses_industry_review_scene(ctx, monkeypatch):
    content, fake = _run(ctx, monkeypatch)
    assert "industry_review" in fake.scenes and "briefing.review" not in fake.scenes
    assert not any(s.startswith("briefing") for s in fake.scenes)


def test_workspace_change_propagates(ctx, monkeypatch):
    ctx.ensure_connection()
    g = _gathered()
    monkeypatch.setattr(llm_service, "call", FakeModel(g))
    with pytest.raises(generate.WorkspaceChanged):
        generate.run(ctx, g, {"params": {}}, expected_ws="other")


def test_model_missing_answer_keeps_partial_text(ctx, monkeypatch):
    parts = {"1": [{"id": "1-1", "status": "资料不足", "text": "资料仅列示规模21亿元[1]，未涉及下游",
                    "missing": "缺下游数据"}]}
    content, _ = _run(ctx, monkeypatch, parts=parts)
    item = _pt(content, "1-1")
    assert item["status"] == "missing"
    assert item["text"] and "未涉及下游" in item["text"]
    assert item["missing"] == "缺下游数据"
    assert item["checks"]
    assert "1-1" in [m["point"] for m in content["checklists"]["materials"]]


def test_summary_source_wording_by_kind(ctx, monkeypatch):
    _, fake = _run(ctx, monkeypatch)
    assert "只能使用这些结论里的内容" in fake.prompts[fake.scenes.index("industry_summary")]
    _, fake = _run(ctx, monkeypatch, gathered=_gathered("fund"))
    assert "只能使用这些结论和资料里的内容" in fake.prompts[fake.scenes.index("industry_summary")]


def test_prose_source_references_become_citations():
    # Real trial 2026-11-15: "资料2、3" and "CR4" were stripped as unverified numbers.
    assert generate.normalize_refs("资料2、3为法律声明；资料20仅列风险；未给出CR4数值") == \
        "[2][3]为法律声明；[20]仅列风险；未给出前四家集中度数值"
    assert generate.normalize_refs("营收增长 20%[1]") == "营收增长 20%[1]"


def test_space_between_placeholder_and_citation_is_removed():
    assert generate.normalize_refs("回撤〔F22-4〕 [22]；") == "回撤〔F22-4〕[22]；"
