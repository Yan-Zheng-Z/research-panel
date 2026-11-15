"""Due-diligence report generation (fake model only, never a real call)."""

import json
import re

import pytest

from panel.ai import consistency, guard
from panel.dd import framework, generate, template
from panel.dd.sources import Gathered
from panel.llm import service as llm_service
from panel.llm.client import ChatResult, LlmError

CIDS = [c.id for c in framework.CHECKPOINTS]


def _num(cid: str) -> int:
    return 10 + CIDS.index(cid)


def _sid(cid: str) -> int:
    return CIDS.index(cid) + 1


def _gathered(kind="public", empty=(), errors=None, notes=None, groups=None) -> Gathered:
    sources, by = [], {}
    for cid in CIDS:
        if cid in empty:
            by[cid] = []
            continue
        sid = _sid(cid)
        sources.append(guard.Source(
            id=sid, kind="数据", title=f"{cid} 资料", time="2026-11-01",
            text=f"{framework.checkpoint(cid).title}相关规模 {_num(cid)} 亿元。"))
        by[cid] = [sid]
    # keep ids contiguous like Task 5 does not matter for the generator; ids are stable
    return Gathered(
        subject={"kind": kind, "name": "测试基金"}, sources=sources, by_checkpoint=by,
        errors=errors or {}, notes=notes or {}, groups=groups or {})


def _grounded(cid: str) -> dict:
    return {"id": cid, "status": "有依据", "text": f"规模{_num(cid)}亿元[{_sid(cid)}]", "missing": ""}


def _part_ids(prompt: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"检查点 (\d-\d)", prompt)))


def _part_no(prompt: str) -> str:
    return _part_ids(prompt)[0].split("-")[0]


class FakeModel:
    """``parts`` maps part key -> reply (list/str/exception/callable(prompt)); default all grounded."""

    def __init__(self, parts=None, review=None, summary=None):
        self.parts = parts or {}
        self.review = review
        self.summary = summary
        self.scenes = []
        self.prompts = []

    def _reply(self, scene, prompt):
        if scene == "dd_part":
            reply = self.parts.get(_part_no(prompt))
            if reply is None:
                return [_grounded(cid) for cid in _part_ids(prompt)]
        elif scene in ("dd_review", "briefing.review"):
            reply = self.review
            if reply is None:
                count = len(re.findall(r"^\d+\. ", prompt.split("【待复核要点】")[1], re.M))
                return [{"index": i, "consistent": True, "reason": "一致"} for i in range(1, count + 1)]
        else:
            reply = self.summary if self.summary is not None else {"summary": "资料覆盖较完整[1]"}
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


def _run(ctx, monkeypatch, gathered=None, progress=None, **kw):
    fake = FakeModel(**kw)
    monkeypatch.setattr(llm_service, "call", fake)
    content = generate.run(
        ctx, gathered or _gathered(), {"params": dict(template.DEFAULT_PARAMS)},
        on_progress=progress.append if progress is not None else None)
    return content, fake


def _cp(content, cid) -> dict:
    for part in content["parts"]:
        for item in part["checkpoints"]:
            if item["id"] == cid:
                return item
    raise KeyError(cid)


def _part(content, key) -> dict:
    return next(p for p in content["parts"] if p["key"] == key)


def test_five_part_calls_and_one_summary(ctx, monkeypatch):
    progress = []
    review = [{"index": 1, "consistent": True, "reason": "一致"},
              {"index": 2, "consistent": False, "reason": "夸大"}]
    content, fake = _run(ctx, monkeypatch, progress=progress, review=review)
    assert content["usage"]["calls"] == 7
    assert fake.scenes == ["dd_part"] * 5 + ["dd_review", "dd_summary"]
    assert progress == ["第 1 部分", "第 2 部分", "第 3 部分", "第 4 部分", "第 5 部分", "复核", "摘要"]
    assert [p["key"] for p in content["parts"]] == ["1", "2", "3", "4", "5"]
    assert all(p["error"] is None for p in content["parts"])
    one = _cp(content, "1-1")
    assert one["status"] == "grounded"
    assert one["text"] == f"规模{_num('1-1')}亿元[1]"
    assert one["sources"] == [1]
    assert one["missing"] is None and one["reason"] is None
    assert one["checks"] and one["checks"][0]["status"] == "verified"
    assert one["consistency"] == {"consistent": True, "reason": "一致"}
    assert _cp(content, "1-2")["consistency"] == {"consistent": False, "reason": "夸大"}
    assert _cp(content, "1-2")["status"] == "grounded"  # review never changes status
    assert content["consistency_done"] is True
    assert content["summary"]["text"] == "资料覆盖较完整[1]"
    assert content["summary_error"] is None
    assert content["verification"]["unverified"] == 0
    assert content["verification"]["total"] >= 16
    # prompt carries the template wishes, the checkpoint question and its source ids
    first = fake.prompts[0]
    assert "结论先行" in first and "150" in first and "客观、简洁" in first
    assert framework.checkpoint("1-1").question in first
    assert "【资料 1】" in first and "【资料 5】" not in first
    assert generate.ESTIMATE_TOKENS == 108300


def test_checkpoint_without_sources_uses_default_and_skips_model(ctx, monkeypatch):
    part1 = ["1-1", "1-2", "1-3", "1-4"]
    gathered = _gathered(empty=part1, notes={"1-1": "公开资料里没有经理履历"})
    content, fake = _run(ctx, monkeypatch, gathered=gathered)
    assert fake.scenes.count("dd_part") == 4
    assert not any("检查点 1-" in p for s, p in zip(fake.scenes, fake.prompts) if s == "dd_part")
    one = _cp(content, "1-1")  # public default grounded -> missing
    assert one["status"] == "missing"
    assert one["text"] is None
    assert one["reason"] == "公开资料里没有经理履历"
    assert one["sources"] == []
    two = _cp(content, "1-2")  # default interview stays interview
    assert two["status"] == "interview"
    assert two["questions"] == [framework.checkpoint("1-2").question]
    assert _cp(content, "1-3")["status"] == "missing"
    # private: default interview for 1-1
    content, _ = _run(ctx, monkeypatch, gathered=_gathered(kind="product", empty=part1))
    assert _cp(content, "1-1")["status"] == "interview"


def test_grounded_without_valid_citation_becomes_missing(ctx, monkeypatch):
    parts = {"1": [
        {"id": "1-1", "status": "有依据", "text": f"规模{_num('1-2')}亿元[2]"},  # cites 1-2's source
        {"id": "1-2", "status": "有依据", "text": "团队稳定"},  # no citation at all
        {"id": "1-3", "status": "有依据", "text": "规模99亿元[77]"},  # unknown id: clause dropped
        _grounded("1-4"),
    ]}
    content, _ = _run(ctx, monkeypatch, parts=parts)
    for cid in ("1-1", "1-2", "1-3"):
        item = _cp(content, cid)
        assert item["status"] == "missing", cid
        assert item["reason"] == generate.NO_CITATION
        assert item["text"] is None and item["checks"] == []  # unsourced text never shown
    assert _cp(content, "1-4")["status"] == "grounded"


def test_fetch_error_blocks_grounded_status(ctx, monkeypatch):
    gathered = _gathered(errors={"1-1": ["基金经理", "人事公告"]}, notes={"1-1": "只取到部分数据"})
    content, _ = _run(ctx, monkeypatch, gathered=gathered)
    item = _cp(content, "1-1")
    assert item["status"] == "missing"
    assert item["reason"] == "数据暂时取不到：基金经理、人事公告；只取到部分数据"
    assert item["questions"] == [framework.checkpoint("1-1").question]
    assert _cp(content, "1-2")["status"] == "grounded"


def test_part_result_with_bad_ids_and_status_is_normalised(ctx, monkeypatch):
    parts = {"1": [
        {"id": "9-9", "status": "有依据", "text": "无关[1]"},
        {"id": "1-1", "status": " 有依据。 ", "text": f"规模{_num('1-1')}亿元[1]"},
        {"id": "1-1", "status": "待补充", "text": "重复"},
        {"id": "1-2", "status": "很好", "text": "x[2]"},
        {"id": "1-3", "status": "interview", "text": ""},
        "垃圾",
    ]}
    content, _ = _run(ctx, monkeypatch, parts=parts)
    assert _cp(content, "1-1")["status"] == "grounded"
    assert _cp(content, "1-2")["status"] == "missing"
    assert _cp(content, "1-2")["reason"] == generate.NO_RESULT
    assert _cp(content, "1-3")["status"] == "interview"
    assert _cp(content, "1-3")["text"] is None
    assert _cp(content, "1-4")["status"] == "missing"
    assert _cp(content, "1-4")["reason"] == generate.NO_RESULT
    assert [c["id"] for c in _part(content, "1")["checkpoints"]] == ["1-1", "1-2", "1-3", "1-4"]


def test_part_ids_with_checkpoint_prefix_are_accepted(ctx, monkeypatch):
    # Real DeepSeek output echoed the prompt's "检查点 1-1" label as the id (2026-11-15 trial).
    parts = {"1": "[" + ",".join([
        '{"id": "检查点 1-1", "status": "有依据", "text": "有资料[1]"}',
        '{"id": "检查点1-2", "status": "待补充", "text": "", "missing": "人事材料"}',
        '{"id": " 1-3 ", "status": "需要访谈", "text": ""}',
    ]) + "]\n\n注：上述结论未复述具体数字。"}
    content, _ = _run(ctx, monkeypatch, parts=parts)
    assert _cp(content, "1-1")["status"] == "grounded"
    assert _cp(content, "1-2")["status"] == "missing"
    assert _cp(content, "1-2")["reason"] != generate.PART_FAILED
    assert _cp(content, "1-3")["status"] == "interview"
    assert _cp(content, "1-4")["reason"] == generate.NO_RESULT


def test_part_failure_marks_all_part_checkpoints(ctx, monkeypatch):
    content, fake = _run(ctx, monkeypatch, parts={"2": "不是 JSON"})
    part = _part(content, "2")
    assert part["error"] == generate.UNPARSEABLE
    for item in part["checkpoints"]:
        assert item["status"] == "missing"
        assert item["reason"] == generate.PART_FAILED
        assert item["text"] is None
    assert _part(content, "3")["error"] is None
    assert _cp(content, "3-3")["status"] == "grounded"
    assert content["usage"]["calls"] == 8  # one retry for the unparseable part
    assert content["summary"] is not None


def test_fatal_error_stops_remaining_parts(ctx, monkeypatch):
    error = LlmError("quota", "今日额度已用完")
    content, fake = _run(ctx, monkeypatch, parts={"2": error})
    assert fake.scenes == ["dd_part", "dd_part"]
    assert _part(content, "1")["error"] is None
    assert _cp(content, "1-1")["status"] == "grounded"
    for key in ("2", "3", "4", "5"):
        part = _part(content, key)
        assert part["error"] == "今日额度已用完"
        for item in part["checkpoints"]:
            assert item["status"] == "missing"
            assert item["reason"] == "今日额度已用完"
    assert content["summary"] is None
    assert content["summary_error"] == "今日额度已用完"
    assert content["consistency_done"] is False


def test_unverified_numbers_removed_from_conclusion(ctx, monkeypatch):
    parts = {"1": [
        {"id": "1-1", "status": "有依据", "text": f"规模{_num('1-1')}亿元[1]，年化收益99%[1]"},
        {"id": "1-2", "status": "待补充", "text": "", "missing": "缺近3年离职名单，流失率88%"},
        _grounded("1-3"), _grounded("1-4"),
    ]}
    content, _ = _run(ctx, monkeypatch, parts=parts)
    one = _cp(content, "1-1")
    assert one["status"] == "grounded"
    assert str(_num("1-1")) in one["text"]
    assert "99" not in one["text"]
    two = _cp(content, "1-2")
    assert "88" not in two["missing"]
    assert content["verification"]["unverified"] == 0
    assert content["verification"]["removed"] >= 2


def test_checklists_use_appendix_text_only(ctx, monkeypatch):
    parts = {
        "1": [
            {"id": "1-1", "status": "待补充", "missing": "经理是否跟投？请提供早期业绩"},
            {"id": "1-2", "status": "需要访谈", "text": ""},
            _grounded("1-3"), _grounded("1-4"),
        ],
        "4": [
            {"id": "4-1", "status": "待补充", "missing": "缺估值表"},
            _grounded("4-2"), _grounded("4-3"),
        ],
    }
    content, _ = _run(ctx, monkeypatch, parts=parts)
    lists = content["checklists"]
    fixed_questions = {c.question for c in framework.CHECKPOINTS}
    assert all(q["text"] in fixed_questions for q in lists["questions"])
    assert not any("跟投？请提供" in q["text"] for q in lists["questions"])
    assert [q["checkpoint"] for q in lists["questions"]] == ["1-1", "1-2"]
    assert [m["checkpoint"] for m in lists["materials"]] == ["1-1", "4-1"]
    first = lists["materials"][0]
    assert first["text"] == framework.checkpoint("1-1").materials
    assert first["note"] == "经理是否跟投？请提供早期业绩"
    assert _cp(content, "1-1")["missing"] == "经理是否跟投？请提供早期业绩"
    assert _cp(content, "4-1")["questions"] == []  # ask_when_missing False
    assert _cp(content, "1-2")["questions"] == [framework.checkpoint("1-2").question]


def test_no_grounded_summary_without_model_call(ctx, monkeypatch):
    def all_missing(prompt):
        return [{"id": cid, "status": "待补充", "missing": "缺资料"} for cid in _part_ids(prompt)]

    parts = {key: all_missing for key, _ in framework.PARTS}
    content, fake = _run(ctx, monkeypatch, parts=parts)
    assert "dd_summary" not in fake.scenes and "dd_review" not in fake.scenes
    assert content["summary"] == {"text": generate.NO_GROUNDED_SUMMARY, "checks": []}
    assert content["summary_error"] is None
    assert content["consistency_done"] is False
    assert content["usage"]["calls"] == 5


def test_consistency_failure_keeps_status(ctx, monkeypatch):
    content, fake = _run(ctx, monkeypatch, review=LlmError("network", "网络异常"))
    assert "dd_review" in fake.scenes
    assert content["consistency_done"] is False
    item = _cp(content, "1-1")
    assert item["status"] == "grounded" and item["consistency"] is None
    assert content["summary"]["text"]


def test_manager_report_groups_kept(ctx, monkeypatch):
    groups = {"4-1": [{"name": "产品甲", "sources": [_sid("4-1")]}, {"name": "产品乙", "sources": []}]}
    gathered = _gathered(kind="manager", empty=("1-1",), groups=groups)
    content, _ = _run(ctx, monkeypatch, gathered=gathered)
    assert _cp(content, "4-1")["groups"] == groups["4-1"]
    assert _cp(content, "4-2")["groups"] == []
    assert _cp(content, "1-1")["status"] == "interview"  # private default


def test_workspace_change_propagates(ctx, monkeypatch):
    ctx.ensure_connection()
    monkeypatch.setattr(llm_service, "call", FakeModel())
    with pytest.raises(generate.WorkspaceChanged):
        generate.run(ctx, _gathered(), {"params": {}}, expected_ws="other")


def test_workspace_change_before_summary_propagates(ctx, monkeypatch):
    ctx.ensure_connection()

    def switch(prompt):
        ctx.workspace_id = "other"  # user switches workspace while the review runs
        return [{"index": 1, "consistent": True, "reason": "一致"}]

    fake = FakeModel(review=switch)
    monkeypatch.setattr(llm_service, "call", fake)
    try:
        with pytest.raises(generate.WorkspaceChanged):
            generate.run(ctx, _gathered(), {"params": {}}, expected_ws="personal")
    finally:
        ctx.workspace_id = "personal"
    assert "dd_review" in fake.scenes and "dd_summary" not in fake.scenes


def test_summary_skips_conclusions_flagged_by_review(ctx, monkeypatch):
    review = [{"index": 1, "consistent": False, "reason": "夸大"}]
    content, fake = _run(ctx, monkeypatch, review=review)
    summary_prompt = fake.prompts[fake.scenes.index("dd_summary")]
    conclusions = summary_prompt.split("【已核实结论】")[1]
    assert "- 1-1 " not in conclusions
    assert "- 1-2 " in conclusions
    assert _cp(content, "1-1")["status"] == "grounded"  # status unchanged

    def only_one(prompt):  # a single grounded conclusion, flagged -> no summary call
        return [_grounded(cid) if cid == "1-1" else {"id": cid, "status": "待补充"}
                for cid in _part_ids(prompt)]

    parts = {key: only_one for key, _ in framework.PARTS}
    content, fake = _run(ctx, monkeypatch, parts=parts, review=review)
    assert "dd_summary" not in fake.scenes
    assert content["summary"] == {"text": generate.NO_GROUNDED_SUMMARY, "checks": []}


def test_review_uses_dd_review_scene(ctx, monkeypatch):
    fake = FakeModel(review=[{"index": 1, "consistent": True, "reason": "一致"}])
    monkeypatch.setattr(llm_service, "call", fake)
    src = [guard.Source(id=1, kind="数据", title="t", time=None, text="规模 10 亿元")]
    highlights = [{"text": "规模10亿元[1]"}]
    consistency.review_highlights(ctx, {}, None, src, highlights, scene="dd_review")
    consistency.review_highlights(ctx, {}, None, src, highlights)
    assert fake.scenes == ["dd_review", "briefing.review"]
