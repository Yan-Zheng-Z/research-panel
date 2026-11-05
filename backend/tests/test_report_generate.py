"""Midday / close report generation (fake model, no network)."""

import json
import re
from datetime import datetime

import pytest

from panel import settings_store
from panel.ai import guard
from panel.briefing import report_generate as rg
from panel.briefing.collect import Collected
from panel.briefing.market import MarketData
from panel.llm import service as llm_service
from panel.llm.client import ChatResult, LlmError

NOW = datetime(2026, 11, 4, 15, 5)


def _src(sid, title="标题", kind="news", fields=None, time="2026-11-04 11:00"):
    return guard.Source(id=sid, kind=kind, title=title, time=time, text="正文", fields=fields)


def _msrc(title, fields):
    text = "\n".join(f"{k}: {v}" for k, v in fields.items())
    return guard.Source(id=0, kind="market", title=title, time="2026-11-04 15:00", text=text, fields=fields)


def _market(close=True):
    m = MarketData()

    def add(key, source):
        m.by_key[key] = source
        m.sources.append(source)

    add("index:sh000001", _msrc("上证指数", {"最新价": "4000.12", "涨跌幅": "+0.50%"}))
    add("turnover", _msrc("两市成交额", {"成交额(亿元)": "16200.00", "比上一交易日同时段": "+12.0%"}))
    add("breadth", _msrc("涨跌家数", {"上涨家数": 3000, "下跌家数": 2000, "涨停": 80, "跌停": 5}))
    add("industry_top", _msrc("行业板块涨跌幅排名", {"领涨1": "半导体 +3.20%", "领涨2": "银行 +2.10%"}))
    add("flow_top", _msrc("行业资金流向排名", {"净流入1": "半导体 +12.30亿元", "净流出1": "银行 -8.00亿元"}))
    add("style", _msrc("风格差", {"大盘-小盘": "+0.80个百分点"}))
    if close:
        add("concept_top", _msrc("概念板块涨幅排名", {"领涨1": "机器人 +4.00%"}))
        add("limit_up", _msrc("涨停池", {"涨停数": 80, "最高连板": 5}))
        add("margin", _msrc("上交所融资余额", {"融资余额(亿元)": "18000.00"}))
    m.signal = {"label": "偏强", "basis": "上涨 3000 · 下跌 2000"}
    m.sector_names = ["半导体", "银行"]
    m.industries = [{"name": "半导体"}]
    return m


def _collected(news=(), macro=(), errors=None):
    sources = list(news) + list(macro)
    return Collected(
        window_start=datetime(2026, 11, 4, 9, 0), window_end=NOW,
        sources=sources, market_news=list(news), macro=list(macro),
        errors=errors or {}, market_meta=[{} for _ in news],
    )


class FakeModel:
    def __init__(self, fail_scene=None, fail_kind="server"):
        self.fail_kind = fail_kind
        self.scenes = []
        self.fail_scene = fail_scene

    def __call__(self, ctx, scene, messages, **kw):
        self.scenes.append(scene)
        if scene == self.fail_scene:
            raise LlmError(self.fail_kind, "上游错误")
        if scene.endswith(".summary"):
            data = {"headline": "标题[1]", "highlights": ["a[1]", "b[1]", "c[1]"], "watch": ["w1[1]"],
                    "review": [{"index": 1, "verdict": "应验", "reason": "依据[1]"},
                               {"index": 2, "verdict": "未应验", "reason": "依据[1]"}]}
        elif ".focus" in scene:
            ids = re.findall(r"资料 (\d+)", messages[-1]["content"])
            ids = [int(i) for i in ids]
            data = [{"source": i, "direction": "利好", "sectors": ["半导体"], "analysis": f"分析：好[{i}]"}
                    for i in ids]
        elif scene.startswith("briefing.angle."):
            data = {"analysis": "分析：说明[1]"}
        else:
            data = []
        return ChatResult(text=json.dumps(data, ensure_ascii=False), model="deepseek-flash",
                          served_model="deepseek-flash", prompt_tokens=1, completion_tokens=1,
                          truncated=False, cached=False)


def _go(ctx, monkeypatch, kind="close", *, collected=None, earlier=None, api_key="k", model=None,
        market=None, params=None):
    fake = model or FakeModel()
    monkeypatch.setattr(llm_service, "call", fake)
    ctx.ensure_connection()
    with ctx.lock:
        settings = settings_store.get_all(ctx.conn)
    content = rg.run(
        ctx, kind, collected or _collected([_src(1, "芯片新闻")]), market or _market(kind == "close"),
        {"params": params or {}}, settings, api_key, earlier=earlier or {"morning": None, "midday": None},
    )
    return content, fake


def _record(titles=(), watch=()):
    return {"content": {"watch": {"items": [{"text": t} for t in watch]}},
            "sources": [{"title": t} for t in titles]}


def test_midday_content_shape(ctx, monkeypatch):
    c, fake = _go(ctx, monkeypatch, "midday")
    for key in ("signal", "headline", "bubbles", "highlights", "angles", "focus", "holdings", "review",
                "watch", "more", "verification", "omitted", "usage"):
        assert key in c
    assert "tomorrow" not in c and "nav_updated" not in c
    assert [a["key"] for a in c["angles"]] == ["sectors"]
    assert c["angles"][0]["title"] == "上午板块"
    assert "briefing.midday.summary" in fake.scenes and "briefing.midday.focus" in fake.scenes


def test_close_has_six_angles_in_order(ctx, monkeypatch):
    c, fake = _go(ctx, monkeypatch)
    assert [a["key"] for a in c["angles"]] == ["index", "sentiment", "sectors", "funds", "style", "news"]
    assert c["nav_updated"] is False
    assert all(a["analysis"] for a in c["angles"])
    assert "briefing.angle.funds" in fake.scenes and "briefing.close.summary" in fake.scenes


def test_close_angle_failure_isolated(ctx, monkeypatch):
    c, _ = _go(ctx, monkeypatch, model=FakeModel(fail_scene="briefing.angle.funds"))
    errors = {a["key"]: a["error"] for a in c["angles"]}
    assert errors["funds"]
    assert all(v is None for k, v in errors.items() if k != "funds")


def test_angle_line_is_program_text(ctx, monkeypatch):
    c, _ = _go(ctx, monkeypatch)
    by_key = {a["key"]: a for a in c["angles"]}
    assert by_key["index"]["line"] == "两市 16200.00 亿元，比上一交易日同时段 +12.0%"
    market = _market()
    for angle in c["angles"]:
        if angle["key"] == "news":
            continue
        field_text = " ".join(
            str(v) for s in market.sources for v in (s.fields or {}).values()
        )
        for number in re.findall(r"\d+(?:\.\d+)?", angle["line"]):
            assert number in field_text, (angle["key"], number)


def test_missing_key_gives_error_without_call(ctx, monkeypatch):
    market = _market()
    del market.by_key["flow_top"]
    market.sources = [s for s in market.sources if s.title != "行业资金流向排名"]
    market.errors["flow_top"] = "行业资金流取数失败：超时"
    c, fake = _go(ctx, monkeypatch, market=market)
    funds = next(a for a in c["angles"] if a["key"] == "funds")
    assert funds["line"] == "" and funds["error"] == "行业资金流取数失败：超时"
    assert "briefing.angle.funds" not in fake.scenes


def test_midday_reviews_morning_watch(ctx, monkeypatch):
    c, _ = _go(ctx, monkeypatch, "midday", earlier={"morning": _record(watch=["甲", "乙"]), "midday": None})
    assert len(c["review"]["items"]) == 2
    assert all(i["from"] == "morning" for i in c["review"]["items"])
    assert c["review"]["items"][0]["verdict"] == "应验"


def test_close_reviews_morning_and_midday(ctx, monkeypatch):
    c, _ = _go(ctx, monkeypatch, earlier={"morning": _record(watch=["甲"]), "midday": _record(watch=["乙"])})
    assert [i["from"] for i in c["review"]["items"]] == ["morning", "midday"]


def test_midday_focus_excludes_morning_titles(ctx, monkeypatch):
    col = _collected([_src(1, "旧闻"), _src(2, "新闻")])
    c, _ = _go(ctx, monkeypatch, "midday", collected=col,
               earlier={"morning": _record(titles=["旧闻"]), "midday": None})
    assert [i["title"] for i in c["focus"]["items"]] == ["新闻"]


def test_close_tomorrow_macro_next_trading_day(ctx, monkeypatch):
    macro = [_src(1, "数据甲", "macro", {"重要性": "3"}), _src(2, "数据乙", "macro", {"重要性": "1"})]
    col = _collected([_src(3, "新闻")], macro=macro)
    c, _ = _go(ctx, monkeypatch, collected=col)
    assert [i["title"] for i in c["tomorrow"]["macro"]] == ["数据甲"]
    assert all(i["title"] != "数据甲" for i in c["focus"]["items"])


def test_no_api_key_keeps_data_blocks(ctx, monkeypatch):
    c, fake = _go(ctx, monkeypatch, api_key=None)
    assert c["bubbles"] and fake.scenes == []
    assert all(a["line"] for a in c["angles"] if a["key"] != "news")
    assert next(a for a in c["angles"] if a["key"] == "news")["line"] == ""
    assert c["highlights"]["error"] == "尚未设置 API Key"
    assert c["watch"]["error"] == "尚未设置 API Key"
    assert c["more"]["industries"]


def test_sources_numbered_contiguously(ctx):
    col = _collected([_src(1), _src(2)])
    market = _market()
    sources = rg.section_sources("close", col, market)
    assert [s.id for s in sources] == list(range(1, len(sources) + 1))
    assert market.by_key["turnover"].id > 2
    again = rg.section_sources("close", col, market)
    assert [s.id for s in again] == [s.id for s in sources]


def test_fatal_summary_stops_all_further_calls(ctx, monkeypatch):
    fake = FakeModel(fail_scene="briefing.close.summary", fail_kind="quota")
    c, _ = _go(ctx, monkeypatch, model=fake, earlier={"morning": _record(watch=["甲"]), "midday": None})
    assert not [s for s in fake.scenes if s.startswith("briefing.angle.")]
    assert c["highlights"]["error"]
    assert all(a["error"] == c["highlights"]["error"] for a in c["angles"])
    news = next(a for a in c["angles"] if a["key"] == "news")
    assert news["line"] == ""
    assert c["review"]["error"] == c["highlights"]["error"]


def test_fatal_angle_stops_remaining_angles(ctx, monkeypatch):
    fake = FakeModel(fail_scene="briefing.angle.sentiment", fail_kind="auth")
    c, _ = _go(ctx, monkeypatch, model=fake)
    angle_scenes = [s for s in fake.scenes if s.startswith("briefing.angle.")]
    assert angle_scenes == ["briefing.angle.index", "briefing.angle.sentiment"]
    errors = {a["key"]: a["error"] for a in c["angles"]}
    assert errors["index"] is None
    assert all(errors[k] for k in ("sentiment", "sectors", "funds", "style", "news"))


def test_midday_sectors_angle_includes_fund_flow(ctx, monkeypatch):
    c, _ = _go(ctx, monkeypatch, "midday")
    angle = c["angles"][0]
    assert "净流入：半导体 +12.30亿元" in angle["line"]
    market = _market(False)
    rg.section_sources("midday", _collected([_src(1)]), market)
    assert market.by_key["flow_top"] in rg._angle_sources("sectors", market, True)


def test_sentiment_line_includes_activity(ctx, monkeypatch):
    market = _market()
    market.by_key["breadth"].fields["活跃度"] = "82.91%"
    c, _ = _go(ctx, monkeypatch, market=market)
    sentiment = next(a for a in c["angles"] if a["key"] == "sentiment")
    assert "活跃度 82.91%" in sentiment["line"]


def test_earlier_watch_foreign_markers_stripped(ctx, monkeypatch):
    seen = []
    base = FakeModel()

    def spy(ctx_, scene, messages, **kw):
        if scene.endswith(".summary"):
            seen.append(messages[-1]["content"])
        return base(ctx_, scene, messages, **kw)

    spy.scenes = base.scenes
    c, _ = _go(
        ctx, monkeypatch, "midday", model=spy,
        earlier={"morning": _record(watch=["看北向回流[3] 与消费[12]"]), "midday": None},
    )
    assert seen and "[3]" not in seen[0].split("此前的待验证事项")[1]
    assert "[12]" not in seen[0].split("此前的待验证事项")[1]
    assert c["review"]["items"][0]["text"] == "看北向回流 与消费"


class PlaceholderModel(FakeModel):
    """Answers with the 〔F〕 placeholder the prompt shows for 半导体's industry move."""

    def __call__(self, ctx, scene, messages, **kw):
        prompt = messages[-1]["content"]
        found = re.search(r"领涨1: 半导体 \+3\.20%(〔F\d+-\d+〕)", prompt)
        if found and (scene.startswith("briefing.angle.") or scene.endswith(".summary")):
            self.scenes.append(scene)
            ph = found.group(1)
            if scene.endswith(".summary"):
                data = {"headline": f"半导体涨{ph}领涨", "highlights": [f"半导体{ph}领涨"], "watch": []}
            else:
                data = {"analysis": f"分析：半导体涨{ph}，主线延续"}
            return ChatResult(text=json.dumps(data, ensure_ascii=False), model="deepseek-flash",
                              served_model="deepseek-flash", prompt_tokens=1, completion_tokens=1,
                              truncated=False, cached=False)
        return super().__call__(ctx, scene, messages, **kw)


def test_close_report_with_placeholder_answers(ctx, monkeypatch):
    from panel.briefing import clean

    collected = _collected([_src(1, "芯片新闻")])
    market = _market()
    c, _ = _go(ctx, monkeypatch, collected=collected, market=market, model=PlaceholderModel())
    sources = [s.__dict__ for s in collected.sources + market.sources]
    saved = clean.clean_record({"sources": sources, "content": c})["content"]
    sectors = next(a for a in saved["angles"] if a["key"] == "sectors")
    sid = market.by_key["industry_top"].id
    assert sectors["analysis"]["text"] == f"分析：半导体涨3.20%[{sid}]，主线延续"
    assert [ch["status"] for ch in sectors["analysis"]["checks"]] == ["verified"]
    assert saved["headline"]["text"] == f"半导体涨3.20%[{sid}]领涨"
    assert "〔F" not in json.dumps(saved, ensure_ascii=False)


def test_midday_reviews_previous_close_and_morning(ctx, monkeypatch):
    c, _ = _go(ctx, monkeypatch, "midday", earlier={
        "morning": _record(watch=["晨报待验证"]), "midday": None,
        "previous_close": _record(watch=["昨日明日关注[7]"]),
    })
    items = c["review"]["items"]
    assert [i["from"] for i in items] == ["close", "morning"]
    assert items[0]["text"] == "昨日明日关注"
