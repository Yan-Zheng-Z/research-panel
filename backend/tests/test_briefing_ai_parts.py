"""Shared AI parts: focus list, per-angle analysis, summary (fake model, no network)."""

import json

import pytest

from panel.ai import guard
from panel.briefing import ai_parts
from panel.briefing.generate import WorkspaceChanged, _Usage
from panel.llm import service as llm_service
from panel.llm.client import ChatResult, LlmError


def _src(sid, title="标题", text="正文", kind="news", time="2026-11-04 08:00", url=None):
    return guard.Source(id=sid, kind=kind, title=title, time=time, text=text, url=url)


class FakeModel:
    def __init__(self, reply=None, error=None):
        self.reply = reply
        self.error = error
        self.scenes = []
        self.prompts = []

    def __call__(self, ctx, scene, messages, **kwargs):
        self.scenes.append(scene)
        self.prompts.append(messages[-1]["content"])
        if self.error is not None:
            raise self.error
        text = self.reply if isinstance(self.reply, str) else json.dumps(self.reply, ensure_ascii=False)
        return ChatResult(
            text=text, model="deepseek-flash", served_model="deepseek-flash",
            prompt_tokens=10, completion_tokens=5, truncated=False, cached=False,
        )


def _patch(monkeypatch, **kw):
    fake = FakeModel(**kw)
    monkeypatch.setattr(llm_service, "call", fake)
    return fake


def test_pick_focus_limit_and_order():
    cands = [(_src(i), (10 - i,)) for i in range(1, 11)]
    picked = ai_parts.pick_focus(cands)
    assert len(picked) == 8
    assert [s.id for s in picked] == [10, 9, 8, 7, 6, 5, 4, 3]


def _focus(monkeypatch, ctx, reply, sources=None, sectors=("半导体",)):
    fake = _patch(monkeypatch, reply=reply)
    sources = sources or [_src(1, "芯片利好")]
    return ai_parts.focus_section(ctx, sources, list(sectors), model=None, usage=_Usage()), fake


def test_focus_drops_unknown_sectors(ctx, monkeypatch):
    out, fake = _focus(monkeypatch, ctx, [
        {"source": 1, "direction": "利好", "sectors": ["半导体", "火星矿业"], "analysis": "分析：利好半导体[1]"}])
    assert out["error"] is None
    assert out["items"][0]["sectors"] == ["半导体"]
    assert "半导体" in fake.prompts[0]
    assert fake.scenes == ["briefing.focus"]


def test_focus_bad_direction_is_none(ctx, monkeypatch):
    out, _ = _focus(monkeypatch, ctx, [
        {"source": 1, "direction": "大涨", "sectors": [], "analysis": "分析：x[1]"}])
    assert out["items"][0]["direction"] is None


def test_focus_missing_item_keeps_title(ctx, monkeypatch):
    out, _ = _focus(monkeypatch, ctx, [
        {"source": 1, "direction": "利好", "sectors": ["半导体"], "analysis": "分析：好[1]"}],
        sources=[_src(1, "甲"), _src(2, "乙")])
    assert out["items"][1]["title"] == "乙"
    assert out["items"][1]["analysis"] is None
    assert out["items"][1]["direction"] is None


def test_focus_strips_uncited_numbers(ctx, monkeypatch):
    out, _ = _focus(monkeypatch, ctx, [
        {"source": 1, "direction": "利好", "sectors": ["半导体"], "analysis": "分析：利好半导体，涨幅或达 5%"}])
    checks = out["items"][0]["analysis"]["checks"]
    assert checks and all(c["status"] == "unverified" for c in checks)


def test_focus_empty_sources_no_call(ctx, monkeypatch):
    fake = _patch(monkeypatch, reply=[])
    out = ai_parts.focus_section(ctx, [], ["半导体"], model=None, usage=_Usage())
    assert out == {"items": [], "error": None, "fatal": False}
    assert fake.scenes == []


def test_angle_analysis_scene_name(ctx, monkeypatch):
    fake = _patch(monkeypatch, reply={"analysis": "分析：资金流入[1]"})
    out = ai_parts.angle_analysis(ctx, "funds", "资金面如何？", [_src(1)], model=None, usage=_Usage())
    assert fake.scenes == ["briefing.angle.funds"]
    assert out["analysis"]["text"].startswith("分析：")
    assert out["error"] is None


def _summary(ctx, **kw):
    args = dict(model=None, usage=_Usage(), count=2, want_watch=True,
                review_items=[], extra_context=[], scene="briefing.highlights")
    args.update(kw)
    return ai_parts.summary_section(ctx, [_src(1)], **args)


def test_summary_review_maps_index(ctx, monkeypatch):
    _patch(monkeypatch, reply={"headline": "标题[1]", "highlights": ["a[1]", "b[1]"], "watch": ["w[1]"],
                               "review": [{"index": 2, "verdict": "未应验", "reason": "没有[1]"}]})
    out = _summary(ctx, review_items=["半导体涨幅居前", "券商跟涨"])
    items = out["review"]["items"]
    assert items[1]["verdict"] == "未应验"
    assert items[0]["verdict"] == "无法判断" and items[0]["reason"] is None
    assert items[1]["text"] == "券商跟涨"
    assert out["headline"]["text"] == "标题[1]"
    assert len(out["highlights"]["items"]) == 2
    assert out["watch"]["items"][0]["text"] == "w[1]"


def test_summary_without_watch(ctx, monkeypatch):
    fake = _patch(monkeypatch, reply={"headline": "h", "highlights": ["a[1]"], "watch": ["w[1]"]})
    out = _summary(ctx, want_watch=False)
    assert out["watch"]["items"] == []
    assert out["review"]["items"] == []
    assert "watch" not in fake.prompts[0]


def test_summary_accepts_legacy_array(ctx, monkeypatch):
    _patch(monkeypatch, reply=[{"text": "要点一[1]"}, {"text": "要点二[1]"}])
    out = _summary(ctx)
    assert [i["text"] for i in out["highlights"]["items"]] == ["要点一[1]", "要点二[1]"]
    assert out["headline"] is None


def test_llm_error_fills_section_error(ctx, monkeypatch):
    err = LlmError("quota")
    _patch(monkeypatch, error=err)
    out = _summary(ctx)
    assert out["highlights"]["error"] == err.message
    assert out["highlights"]["items"] == []
    f = ai_parts.focus_section(ctx, [_src(1, "甲")], ["半导体"], model=None, usage=_Usage())
    assert f["items"][0]["title"] == "甲" and f["items"][0]["analysis"] is None
    assert f["error"] == err.message
    a = ai_parts.angle_analysis(ctx, "k", "q", [_src(1)], model=None, usage=_Usage())
    assert a["analysis"] is None and a["error"] == err.message


def test_workspace_changed_propagates(ctx, monkeypatch):
    ctx.ensure_connection()
    _patch(monkeypatch, reply={"analysis": "x"})
    with pytest.raises(WorkspaceChanged):
        ai_parts.angle_analysis(ctx, "k", "q", [_src(1)], model=None, usage=_Usage(), expected_ws="other")


def test_summary_no_sources(ctx, monkeypatch):
    fake = _patch(monkeypatch, reply={})
    out = ai_parts.summary_section(ctx, [], model=None, usage=_Usage(), count=2, want_watch=True,
                                   review_items=[], extra_context=[], scene="s")
    assert out["highlights"]["error"] == "没有可用于生成要点的资料"
    assert fake.scenes == []


def test_budget_trimming_keeps_earliest_and_fits(ctx, monkeypatch):
    from panel.llm.client import estimate_messages

    monkeypatch.setattr(ai_parts, "SUMMARY_BUDGET", 900)
    fake = _patch(monkeypatch, reply={"headline": "h", "highlights": ["a[1]"]})
    sizes = []
    orig = fake.__call__

    def spy(ctx_, scene, messages, **kw):
        sizes.append(estimate_messages(messages))
        return orig(ctx_, scene, messages, **kw)

    monkeypatch.setattr(llm_service, "call", spy)
    sources = [_src(i, text="长" * 300) for i in range(1, 21)]
    ai_parts.summary_section(ctx, sources, model=None, usage=_Usage(), count=1, want_watch=False,
                             review_items=[], extra_context=[], scene="s")
    assert sizes and all(n <= 900 for n in sizes)
    import re
    kept = [int(x) for x in re.findall(r"【资料 (\d+)】", fake.prompts[0])]
    assert 0 < len(kept) < 20
    assert kept == list(range(1, len(kept) + 1))


def test_all_sources_trimmed_skips_model(ctx, monkeypatch):
    monkeypatch.setattr(ai_parts, "SUMMARY_BUDGET", 300)
    monkeypatch.setattr(ai_parts, "FOCUS_BUDGET", 300)
    monkeypatch.setattr(ai_parts, "ANGLE_BUDGET", 300)
    fake = _patch(monkeypatch, reply={})
    big = [_src(1, text="长" * 5000)]
    s = ai_parts.summary_section(ctx, big, model=None, usage=_Usage(), count=1, want_watch=True,
                                 review_items=[], extra_context=["背景"], scene="s")
    assert s["highlights"]["error"] == "没有可用于生成要点的资料"
    f = ai_parts.focus_section(ctx, big, ["半导体"], model=None, usage=_Usage())
    assert f["error"] is None and f["items"][0]["analysis"] is None
    a = ai_parts.angle_analysis(ctx, "k", "q", big, model=None, usage=_Usage())
    assert a["error"] == "没有可用于生成要点的资料"
    assert fake.scenes == []


def test_summary_prompt_asks_judgement_not_data_lists():
    from panel.briefing import ai_parts as ap

    msgs = ap._summary_messages([], 3, False, [], [])
    assert ap.SUMMARY_STYLE in msgs[-1]["content"]
    assert "不要罗列行情数据" in ap.SUMMARY_STYLE
