"""Briefing collection and generation tests (fake adapters, fake model, no network)."""

import json
import re
from datetime import datetime

import pandas as pd
import pytest

from panel import secrets, settings_store
from panel.ai import consistency, guard
from panel.briefing import collect as briefing_collect
from panel.briefing import generate as briefing_generate
from panel.briefing import market as briefing_market
from panel.briefing import reports_repo
from panel.briefing.collect import Collected, HoldingBlock
from panel.briefing.generate import run
from panel.data.source import DataUnavailable
from panel.llm import client as llm_client
from panel.llm.client import ChatResult, LlmError, estimate_messages

NOW = datetime(2026, 10, 30, 8, 30)


def _result(text="模型输出", prompt=10, completion=5, truncated=False, cached=False):
    return ChatResult(
        text=text,
        model="deepseek-flash",
        served_model="deepseek-flash",
        prompt_tokens=prompt,
        completion_tokens=completion,
        truncated=truncated,
        cached=cached,
    )


def _source(
    sid,
    kind="news",
    title="标题",
    text="正文",
    time="2026-10-30 07:00",
    url=None,
    fields=None,
):
    return guard.Source(
        id=sid, kind=kind, title=title, time=time, text=text, url=url, fields=fields
    )


def _settings(ctx, **overrides):
    ctx.ensure_connection()
    with ctx.lock:
        values = settings_store.get_all(ctx.conn)
    values.update(overrides)
    return values


def _template(**params):
    base = {
        "highlight_count": 4,
        "tone": "简洁、客观，面向证券研究员",
        "focus": "持仓标的的风险与机会",
        "extra": "",
        "model": None,
    }
    base.update(params)
    return {"id": "briefing", "kind": "briefing", "name": "晨报", "params": base, "builtin": 1}


def _collected(
    sources,
    *,
    holdings=None,
    macro=None,
    overnight=None,
    market_news=None,
    errors=None,
):
    return Collected(
        window_start=datetime(2026, 10, 29, 15, 0),
        window_end=NOW,
        sources=list(sources),
        holdings=holdings or [],
        macro=macro or [],
        overnight=overnight or [],
        market_news=market_news or [],
        errors=dict(errors or {}),
    )


class FakeChat:
    """A scripted HTTP-level fake keyed by the instruction marker in the user message."""

    def __init__(
        self,
        *,
        highlights=None,
        classify_impact=None,
        review=None,
        error=None,
        bad_json=False,
        truncated=False,
        summary=None,
        summary_obj=None,
    ):
        self.summary_obj = summary_obj  # 汇总调用的完整 JSON 对象（headline/watch/review）
        self.highlights = highlights or ["今日要点一[1]"]
        self.classify_impact = classify_impact
        self.review = review or []
        self.error = error
        self.bad_json = bad_json
        self.truncated = truncated
        self.summary = summary  # (text, stance) → 新格式对象
        self.calls = []
        self.scenes = []

    def __call__(self, settings, api_key, messages, **kwargs):
        user = messages[-1]["content"]
        if "【待复核要点】" in user:
            scene = "briefing.review"
        elif "行业名单" in user:
            scene = "briefing.focus"
        elif "重要程度" in user:
            scene = "briefing.classify"
        elif "今日要点" in user:
            scene = "briefing.highlights"
        else:  # pragma: no cover - defensive
            scene = "unknown"
        self.calls.append((scene, messages))
        self.scenes.append(scene)

        if self.error is not None:
            raise self.error
        if self.truncated:
            return _result("半截输出", truncated=True)
        if self.bad_json and scene == "briefing.classify":
            return _result("这不是 JSON")
        if scene == "briefing.classify":
            ids = []
            for chunk in re.split(r"\n\n(?=【资料 \d+】)", user):
                match = re.search(r"【资料 (\d+)】", chunk)
                if match:
                    ids.append(
                        (int(match.group(1)), chunk.split("请对以下每条新闻")[0])
                    )
            items = []
            for sid, chunk in ids:
                importance = "一般" if "一般" in chunk else "重要"
                impact = (
                    self.classify_impact(sid)
                    if self.classify_impact
                    else f"该消息影响持仓[{sid}]"
                )
                items.append(
                    {"source": sid, "importance": importance, "impact": impact}
                )
            if self.summary is not None:
                text, stance = self.summary
                return _result(json.dumps({"summary": text, "stance": stance, "items": items}, ensure_ascii=False))
            return _result(json.dumps(items, ensure_ascii=False))
        if scene == "briefing.focus":
            ids = [int(v) for v in re.findall(r"【资料 (\d+)】", user)]
            return _result(
                json.dumps(
                    [
                        {"source": i, "direction": "中性", "sectors": ["半导体"], "analysis": f"分析：关注[{i}]"}
                        for i in ids
                    ],
                    ensure_ascii=False,
                )
            )
        if scene == "briefing.highlights":
            if self.summary_obj is not None:
                return _result(json.dumps(self.summary_obj, ensure_ascii=False))
            return _result(
                json.dumps([{"text": text} for text in self.highlights], ensure_ascii=False)
            )
        return _result(json.dumps(self.review, ensure_ascii=False))


@pytest.fixture(autouse=True)
def _sector_names(monkeypatch):
    monkeypatch.setattr(briefing_market, "sector_whitelist", lambda settings: (["半导体", "银行"], None))


@pytest.fixture
def llm_ctx(ctx, fake_keyring):
    ctx.ensure_connection()
    with ctx.lock:
        secrets.set_api_key(ctx.workspace_id, "sk-test-000000000000")
    return ctx


# --------------------------------------------------------------------------- collect


def _seed_portfolio(conn):
    conn.execute("INSERT INTO instruments (kind, code, name) VALUES ('stock', '600519', '贵州茅台')")
    conn.execute("INSERT INTO instruments (kind, code, name) VALUES ('stock', '000001', '平安银行')")
    conn.execute("INSERT INTO instruments (kind, code, name) VALUES ('etf', '510300', '沪深300ETF')")
    conn.execute("INSERT INTO instruments (kind, code, name) VALUES ('stock', '600000', '浦发银行')")
    conn.execute(
        "INSERT INTO transactions (instrument_id, account_id, type, trade_date, quantity, price, created_at)"
        " VALUES (1, 1, 'BUY', '2026-01-05', '100', '1500', '2026-01-05T10:00:00')"
    )
    conn.execute(
        "INSERT INTO transactions (instrument_id, account_id, type, trade_date, quantity, price, created_at)"
        " VALUES (2, 2, 'BUY', '2026-01-05', '100', '10', '2026-01-05T10:00:00')"
    )
    conn.execute(
        "INSERT INTO watchlist (instrument_id, note, added_at) VALUES (1, '', '2026-01-08T10:00:00')"
    )
    conn.execute(
        "INSERT INTO watchlist (instrument_id, note, added_at) VALUES (3, '', '2026-01-06T10:00:00')"
    )
    conn.execute(
        "INSERT INTO watchlist (instrument_id, note, added_at) VALUES (4, '', '2026-01-07T10:00:00')"
    )
    conn.commit()


@pytest.fixture
def collect_ctx(ctx, monkeypatch):
    ctx.ensure_connection()
    with ctx.lock:
        _seed_portfolio(ctx.conn)

    monkeypatch.setattr("panel.data.source._throttle", lambda source: None)

    news = {
        "600519": pd.DataFrame(
            [
                {
                    "title": "茅台发布三季报",
                    "content": "贵州茅台营业收入 120000000 元。",
                    "published_at": "2026-10-30 07:10:00",
                    "source": "东方财富",
                    "url": "http://example.com/1",
                },
                {
                    "title": "旧闻",
                    "content": "窗口之前",
                    "published_at": "2026-10-29 09:00:00",
                    "source": "东方财富",
                    "url": None,
                },
            ]
        ),
        "000001": pd.DataFrame(
            [
                {
                    "title": "平安银行公告",
                    "content": "平安银行发布公告。",
                    "published_at": "2026-10-30 08:00:00",
                    "source": "东方财富",
                    "url": "http://example.com/2",
                }
            ]
        ),
        "600000": pd.DataFrame(
            [
                {
                    "title": "窗口外",
                    "content": "旧闻",
                    "published_at": "2026-10-29 10:00:00",
                    "source": "东方财富",
                    "url": None,
                }
            ]
        ),
    }
    announcements = pd.DataFrame(
        [
            {
                "title": "沪深300ETF分红公告",
                "date": "2026-10-30",
                "report_id": "r1",
                "category": "定期报告",
            }
        ]
    )
    monkeypatch.setattr(
        briefing_collect.akshare_stock, "fetch_news", lambda code: news[code]
    )
    monkeypatch.setattr(
        briefing_collect.akshare_fund,
        "fetch_announcements",
        lambda code: announcements,
    )
    monkeypatch.setattr(
        briefing_collect.briefing_sources,
        "fetch_macro_calendar",
        lambda day: pd.DataFrame(
            [
                {
                    "time": "2026-10-30 09:30",
                    "region": "中国",
                    "event": "制造业 PMI",
                    "actual": "50.2",
                    "forecast": "50.0",
                    "previous": None,
                    "importance": 3,
                }
            ]
        ),
    )
    monkeypatch.setattr(
        briefing_collect.briefing_sources,
        "fetch_us_indices",
        lambda: pd.DataFrame(
            [
                {
                    "name": "道琼斯",
                    "symbol": ".DJI",
                    "date": "2026-10-29",
                    "close": 42000.0,
                    "change": 100.0,
                    "pct": 0.24,
                }
            ]
        ),
    )
    monkeypatch.setattr(
        briefing_collect.briefing_sources,
        "fetch_a50",
        lambda: pd.DataFrame(
            [
                {
                    "name": "富时中国A50期货",
                    "date": "2026-10-29",
                    "close": 15000.0,
                    "change": 50.0,
                    "pct": 0.33,
                }
            ]
        ),
    )
    monkeypatch.setattr(
        briefing_collect.briefing_sources,
        "fetch_commodities",
        lambda: pd.DataFrame(
            [
                {
                    "name": "COMEX黄金",
                    "price": 3900.0,
                    "change": -10.0,
                    "pct": -0.25,
                    "time": "2026-10-30 04:00",
                }
            ]
        ),
    )
    monkeypatch.setattr(
        briefing_collect.briefing_sources,
        "fetch_us10y",
        lambda: pd.DataFrame(
            [
                {
                    "name": "10年期美债收益率",
                    "date": "2026-10-29",
                    "value": 4.1,
                    "change_bp": 2.0,
                }
            ]
        ),
    )
    monkeypatch.setattr(
        briefing_collect.briefing_sources,
        "fetch_usdcny",
        lambda client: pd.DataFrame(
            [
                {
                    "name": "美元兑人民币",
                    "price": 7.1,
                    "change": -0.01,
                    "pct": -0.14,
                    "time": "2026-10-30 05:00",
                }
            ]
        ),
    )
    monkeypatch.setattr(
        briefing_collect.briefing_sources,
        "fetch_flash_news",
        lambda: pd.DataFrame(
            [
                {
                    "title": "贵州茅台获机构增持",
                    "content": "白酒板块走强",
                    "time": "2026-10-30 08:00",
                    "source": "财联社",
                    "url": None,
                },
                {
                    "title": "海外市场平稳",
                    "content": "美股收涨",
                    "time": "2026-10-30 06:00",
                    "source": "东方财富",
                    "url": "http://example.com/f",
                },
            ]
        ),
    )
    import contextlib

    monkeypatch.setattr(
        briefing_collect.net,
        "httpx_client",
        lambda settings: contextlib.nullcontext(),
    )
    return ctx


def test_holdings_order_and_no_news_listed(collect_ctx):
    collected = briefing_collect.gather(collect_ctx, NOW)
    assert [block.instrument["name"] for block in collected.holdings] == [
        "贵州茅台",
        "平安银行",
        "沪深300ETF",
        "浦发银行",
    ]
    assert [block.group for block in collected.holdings] == ["持仓", "持仓", "关注", "关注"]
    assert [len(block.news) for block in collected.holdings] == [1, 1, 1, 0]
    # the held stock is not duplicated even though it was also considered for watch
    assert len(collected.holdings) == 4
    assert collected.holdings[2].news[0].kind == "announcement"
    assert collected.holdings[2].news[0].url is None


def test_sources_numbered_consecutively_and_referenced(collect_ctx):
    collected = briefing_collect.gather(collect_ctx, NOW)
    ids = [source.id for source in collected.sources]
    assert ids == list(range(1, len(ids) + 1))
    assert ids  # sanity
    referenced = [
        source.id
        for block in collected.holdings
        for source in block.news
    ] + [source.id for source in collected.macro] + [
        source.id for source in collected.overnight
    ] + [source.id for source in collected.market_news]
    assert sorted(referenced) == ids
    # news titles identify the subject because one batch may mix instruments
    assert collected.holdings[0].news[0].title.startswith("【贵州茅台】")


# -------------------------------------------------------------------------- generate


def test_briefing_without_llm_still_has_data_sections(llm_ctx, monkeypatch):
    calls = []
    monkeypatch.setattr(
        llm_client, "chat", lambda *a, **k: calls.append(1) or _result()
    )
    source = _source(1, kind="news", title="【贵州茅台】业绩", text="营收 1 元")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
        macro=[_source(2, kind="macro", title="PMI", text="PMI: 50.2", fields={"PMI": "50.2"})],
        overnight=[_source(3, kind="market", title="道琼斯", text="close: 42000")],
        market_news=[_source(4, kind="flash", title="要闻", text="内容")],
    )
    content = run(
        llm_ctx,
        collected,
        _template(),
        _settings(llm_ctx, **{"network.llm_enabled": False}),
        "sk-test-000000000000",
    )
    assert calls == []
    assert content["macro"]["items"]
    assert content["overnight"]["items"]
    assert content["market_news"]["items"]
    assert content["highlights"]["error"] == "外部大模型已在设置中关闭"
    assert content["holdings"][0]["error"] == "外部大模型已在设置中关闭"


def test_briefing_llm_error_reason_shown(llm_ctx, monkeypatch):
    monkeypatch.setattr(llm_client, "chat", FakeChat(error=LlmError("balance")))
    source = _source(1, title="【贵州茅台】业绩", text="营收 1 元")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
        macro=[_source(2, kind="macro", title="PMI", text="PMI: 50.2", fields={"PMI": "50.2"})],
        overnight=[_source(3, kind="market", title="道琼斯", text="close: 42000")],
        market_news=[_source(4, kind="flash", title="要闻", text="内容")],
    )
    content = run(llm_ctx, collected, _template(), _settings(llm_ctx), "sk-test-000000000000")
    assert content["holdings"][0]["error"] == "账户余额不足"
    assert content["highlights"]["error"] == "账户余额不足"
    assert content["macro"]["items"] and content["overnight"]["items"]


def test_bad_json_retried_once_then_reported(llm_ctx, monkeypatch):
    fake = FakeChat(bad_json=True)
    monkeypatch.setattr(llm_client, "chat", fake)
    source = _source(1, title="【贵州茅台】业绩", text="营收 1 元")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
    )
    content = run(llm_ctx, collected, _template(), _settings(llm_ctx), "sk-test-000000000000")
    assert fake.scenes.count("briefing.classify") == 2
    assert content["holdings"][0]["error"] == "大模型返回内容无法解析"
    assert len(content["holdings"][0]["news"]) == 1


def test_numbers_in_ai_text_verified(llm_ctx, monkeypatch):
    fake = FakeChat(
        classify_impact=lambda sid: "营收 1.2 亿元[1]",
        highlights=["营收 1.2 亿元[1]", "利润 3.4 亿元[1]"],
    )
    monkeypatch.setattr(llm_client, "chat", fake)
    source = _source(1, title="【贵州茅台】业绩", text="营业收入 120000000")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
    )
    content = run(
        llm_ctx,
        collected,
        _template(),
        _settings(llm_ctx, **{"consistency.scenes": []}),
        "sk-test-000000000000",
    )
    news = content["holdings"][0]["news"][0]
    assert news["checks"][0]["status"] == "verified"
    items = content["highlights"]["items"]
    assert [item["checks"][0]["status"] for item in items] == ["verified", "unverified"]
    assert content["verification"] == {"total": 3, "verified": 2, "unverified": 1}


def test_consistency_skipped_when_scene_disabled(llm_ctx, monkeypatch):
    fake = FakeChat(highlights=["今日要点[1]"])
    monkeypatch.setattr(llm_client, "chat", fake)
    source = _source(1, title="【贵州茅台】业绩", text="营收 100")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
    )
    content = run(
        llm_ctx,
        collected,
        _template(),
        _settings(llm_ctx, **{"consistency.scenes": ["deep_report"]}),
        "sk-test-000000000000",
    )
    assert "briefing.review" not in fake.scenes
    assert content["highlights"]["consistency_done"] is False
    assert content["highlights"]["items"][0]["consistent"] is None


def test_consistency_review_applied(llm_ctx, monkeypatch):
    fake = FakeChat(
        highlights=["今日要点[1]"],
        review=[{"index": 1, "consistent": False, "reason": "与资料不符"}],
    )
    monkeypatch.setattr(llm_client, "chat", fake)
    source = _source(1, title="【贵州茅台】业绩", text="营收 100")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
    )
    content = run(
        llm_ctx,
        collected,
        _template(),
        _settings(llm_ctx),
        "sk-test-000000000000",
    )
    assert "briefing.review" in fake.scenes
    assert content["highlights"]["consistency_done"] is True
    item = content["highlights"]["items"][0]
    assert item["consistent"] is False
    assert item["consistency_reason"] == "与资料不符"


def test_consistency_not_done_when_review_could_not_run(llm_ctx, monkeypatch):
    """No cited source is available, so the review model is never called."""
    fake = FakeChat(highlights=["今日要点[99]"])
    monkeypatch.setattr(llm_client, "chat", fake)
    source = _source(1, title="【贵州茅台】业绩", text="营收 100")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
    )
    content = run(
        llm_ctx,
        collected,
        _template(),
        _settings(llm_ctx),
        "sk-test-000000000000",
    )
    assert "briefing.review" not in fake.scenes
    assert content["highlights"]["consistency_done"] is False
    assert content["highlights"]["items"][0]["consistent"] is None


def test_quota_reached_reason_shown(llm_ctx, monkeypatch):
    monkeypatch.setattr(llm_client, "chat", FakeChat(error=LlmError("quota")))
    source = _source(1, title="【贵州茅台】业绩", text="营收 100")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
        macro=[_source(2, kind="macro", title="PMI", text="PMI: 50.2", fields={"PMI": "50.2"})],
    )
    content = run(llm_ctx, collected, _template(), _settings(llm_ctx), "sk-test-000000000000")
    assert content["holdings"][0]["error"] == "已达今日 token 上限（可在设置中调整）"
    assert content["highlights"]["error"] == "已达今日 token 上限（可在设置中调整）"
    assert content["macro"]["items"]


def test_truncated_output_reported(llm_ctx, monkeypatch):
    fake = FakeChat(truncated=True)
    monkeypatch.setattr(llm_client, "chat", fake)
    source = _source(1, title="【贵州茅台】业绩", text="营收 100")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
    )
    content = run(llm_ctx, collected, _template(), _settings(llm_ctx), "sk-test-000000000000")
    assert "不完整" in content["holdings"][0]["error"]
    assert len(content["holdings"][0]["news"]) == 1


def test_highlights_receive_digest_not_raw_news(llm_ctx, monkeypatch):
    fake = FakeChat(highlights=["今日要点[1]"])
    monkeypatch.setattr(llm_client, "chat", fake)
    important = _source(1, title="【贵州茅台】重要消息", text="重要新闻正文。")
    ordinary = _source(
        2,
        title="【贵州茅台】一般消息",
        text="一般新闻正文XYZ。" + "无关内容。" * 100,
    )
    collected = _collected(
        [important, ordinary],
        holdings=[
            HoldingBlock(
                {"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"},
                "持仓",
                [important, ordinary],
            )
        ],
    )
    run(
        llm_ctx,
        collected,
        _template(),
        _settings(llm_ctx, **{"consistency.scenes": []}),
        "sk-test-000000000000",
    )
    highlights_messages = [m for scene, m in fake.calls if scene == "briefing.highlights"]
    assert len(highlights_messages) == 1
    user = highlights_messages[0][-1]["content"]
    assert "一般新闻正文XYZ" not in user
    assert "重要新闻正文" in user
    assert "该消息影响持仓[1]" in user


def test_every_request_within_budget(llm_ctx, monkeypatch):
    fake = FakeChat()
    monkeypatch.setattr(llm_client, "chat", fake)

    sources = []
    holdings = []
    sid = 1
    for stock in range(40):
        news = []
        for item in range(50):
            title = f"【标的{stock}】{'重要' if stock == 0 and item == 0 else '一般'}消息{item}"
            source = _source(
                sid,
                title=title,
                text=("正文包含数字 12.34% 和行业关键词。" * 30),
                time="2026-10-30 07:00",
            )
            sources.append(source)
            news.append(source)
            sid += 1
        holdings.append(
            HoldingBlock(
                {"id": stock, "kind": "stock", "code": f"{stock:06d}", "name": f"标的{stock}"},
                "持仓",
                news,
            )
        )
    collected = _collected(sources, holdings=holdings)
    content = run(
        llm_ctx,
        collected,
        _template(),
        _settings(llm_ctx, **{"consistency.scenes": []}),
        "sk-test-000000000000",
    )

    budgets = {
        "briefing.classify": 12000,
        "briefing.highlights": 24000,
        "briefing.review": 16000,
    }
    assert fake.calls
    for scene, messages in fake.calls:
        assert estimate_messages(messages) <= budgets[scene], scene
    assert set(content["omitted"]) == {"classify", "highlights", "review"}
    assert content["holdings"][0]["error"] is None


def test_usage_aggregated(llm_ctx, monkeypatch):
    fake = FakeChat(
        highlights=["今日要点[1]"],
        review=[{"index": 1, "consistent": True, "reason": "一致"}],
    )
    monkeypatch.setattr(llm_client, "chat", fake)
    source = _source(1, title="【贵州茅台】业绩", text="营收 100")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
    )
    content = run(llm_ctx, collected, _template(), _settings(llm_ctx), "sk-test-000000000000")
    assert content["usage"]["calls"] == 3
    assert content["usage"]["cached_calls"] == 0
    assert content["usage"]["prompt_tokens"] > 0


def test_review_prompt_contains_indexed_highlights(llm_ctx, monkeypatch):
    seen = {}

    def fake_chat(settings, api_key, messages, **kwargs):
        user = messages[-1]["content"]
        if "重要程度" in user:
            return _result('[{"source": 1, "importance": "重要", "impact": "影响[1]"}]')
        if "今日要点" in user:
            return _result('[{"text": "第一条要点[1]"}, {"text": "第二条要点[1]"}]')
        seen["review_prompt"] = user
        assert "【待复核要点】" in user
        lines = [
            line for line in user.splitlines() if re.match(r"^\d+\. ", line)
        ]
        assert lines == ["1. 第一条要点[1]", "2. 第二条要点[1]"]
        return _result(
            '[{"index": 1, "consistent": true, "reason": "一致"},'
            ' {"index": 2, "consistent": false, "reason": "夸大"}]'
        )

    monkeypatch.setattr(llm_client, "chat", fake_chat)
    source = _source(1, title="【贵州茅台】业绩", text="营收 100")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
    )
    content = run(llm_ctx, collected, _template(), _settings(llm_ctx), "sk-test-000000000000")
    assert "第一条要点[1]" in seen["review_prompt"]
    assert "第二条要点[1]" in seen["review_prompt"]
    items = content["highlights"]["items"]
    assert [item["consistent"] for item in items] == [True, False]
    assert items[1]["consistency_reason"] == "夸大"


def test_omitted_classify_count(llm_ctx, monkeypatch):
    monkeypatch.setattr(briefing_generate, "CLASSIFY_BUDGET", 20)
    fake = FakeChat()
    monkeypatch.setattr(llm_client, "chat", fake)
    # a non-brief kind keeps the whole body, so this one article alone overflows
    huge = _source(1, kind="market", title="超大资料", text="长" * 5000)
    collected = _collected(
        [huge],
        holdings=[
            HoldingBlock(
                {"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"},
                "持仓",
                [huge],
            )
        ],
    )
    content = run(
        llm_ctx,
        collected,
        _template(),
        _settings(llm_ctx, **{"consistency.scenes": []}),
        "sk-test-000000000000",
    )
    assert content["omitted"]["classify"] == 1
    assert fake.scenes == []
    assert len(content["holdings"][0]["news"]) == 1


def test_omitted_highlights_count(llm_ctx, monkeypatch):
    monkeypatch.setattr(briefing_generate, "HIGHLIGHTS_BUDGET", 100)
    monkeypatch.setattr(llm_client, "chat", FakeChat())
    sources = [
        _source(
            sid,
            kind="market",
            title=f"隔夜{sid}",
            text="长" * 1000,
            fields={"数值": "1" * 1000},
        )
        for sid in (1, 2, 3)
    ]
    collected = _collected(sources, overnight=sources)
    content = run(
        llm_ctx,
        collected,
        _template(),
        _settings(llm_ctx, **{"consistency.scenes": []}),
        "sk-test-000000000000",
    )
    assert content["omitted"]["highlights"] == 3
    assert content["highlights"]["items"] == []


def test_omitted_review_count(llm_ctx, monkeypatch):
    monkeypatch.setattr(consistency, "REVIEW_BUDGET", 100)
    sources = [
        _source(sid, kind="market", title=f"资料{sid}", text="长" * 1000)
        for sid in (1, 2, 3)
    ]
    omitted = {"classify": 0, "highlights": 0, "review": 0}
    out, ran = consistency.review_highlights(
        llm_ctx,
        _settings(llm_ctx),
        "sk-test-000000000000",
        sources,
        [{"text": "要点[1][2][3]"}],
        omitted=omitted,
    )
    assert out == []
    assert ran is False
    assert omitted["review"] == 3


def test_empty_macro_frame_is_not_a_failure(collect_ctx, monkeypatch):
    monkeypatch.setattr(
        briefing_collect.briefing_sources,
        "fetch_macro_calendar",
        lambda day: pd.DataFrame(),
    )
    collected = briefing_collect.gather(collect_ctx, NOW)
    assert "macro" not in collected.errors
    assert collected.macro == []


def test_collect_failure_is_isolated(collect_ctx, monkeypatch):
    real_fetch = briefing_collect.fetch_frame

    def fake_fetch(source, fn, **kwargs):
        if source == "briefing.news:600519":
            raise DataUnavailable(source, "新闻源超时")
        if source == "briefing.macro":
            raise DataUnavailable(source, "宏观源超时")
        return real_fetch(source, fn, **kwargs)

    monkeypatch.setattr(briefing_collect, "fetch_frame", fake_fetch)
    collected = briefing_collect.gather(collect_ctx, NOW)

    assert collected.errors["stock:600519"] == "贵州茅台新闻取数失败：新闻源超时"
    assert collected.errors["macro"] == "宏观日历取数失败：宏观源超时"
    assert collected.holdings[0].error == "贵州茅台新闻取数失败：新闻源超时"
    assert collected.holdings[1].news  # other instruments still collected
    assert collected.overnight and collected.market_news

    content = run(
        collect_ctx,
        collected,
        _template(),
        _settings(collect_ctx, **{"network.llm_enabled": False}),
        None,
    )
    assert content["macro"]["error"] == "宏观日历取数失败：宏观源超时"
    assert content["macro"]["items"] == []
    assert content["holdings"][0]["error"] == "贵州茅台新闻取数失败：新闻源超时"
    assert content["overnight"]["items"] and content["market_news"]["items"]


# ---- 改版（计划 2026-11-03）：要闻合并 / 分组 / 新；持仓涨跌与交易规则 ----


def test_market_news_merged_grouped_and_fresh(collect_ctx, monkeypatch):
    monkeypatch.setattr(
        briefing_collect.briefing_sources,
        "fetch_flash_news",
        lambda: pd.DataFrame(
            [
                {"title": "【快讯】贵州茅台获机构增持", "content": "财联社正文", "time": "2026-10-30 08:00",
                 "source": "财联社", "url": None},
                {"title": "贵州茅台获机构增持", "content": "东财正文", "time": "2026-10-30 07:50",
                 "source": "东方财富", "url": "http://example.com/m"},
                {"title": "央行开展逆回购操作", "content": "公开市场", "time": "2026-10-30 04:00",
                 "source": "财联社", "url": None},
            ]
        ),
    )
    collected = briefing_collect.gather(collect_ctx, NOW)
    assert [s.title for s in collected.market_news] == ["【快讯】贵州茅台获机构增持", "央行开展逆回购操作"]
    assert collected.market_meta == [
        {"group": "与持仓相关", "outlets": ["财联社", "东方财富"], "fresh": True},
        {"group": "宏观政策", "outlets": ["财联社"], "fresh": False},  # 08:30 前 4.5 小时
    ]
    merged = collected.market_news[0]
    assert "【财联社 08:00】财联社正文" in merged.text and "【东方财富 07:50】东财正文" in merged.text
    assert merged.url == "http://example.com/m"

    content = run(collect_ctx, collected, _template(),
                  _settings(collect_ctx, **{"network.llm_enabled": False}), None)
    first = content["market_news"]["items"][0]
    assert first["group"] == "与持仓相关" and first["outlets"] == ["财联社", "东方财富"] and first["fresh"]


def test_holding_blocks_carry_quote_and_settle(collect_ctx):
    from panel.data.store import put_block

    with collect_ctx.lock:
        put_block(collect_ctx.conn, "stock", "600519", "quote",
                  {"price": 1500, "pct": 1.5, "time": "2026-10-29 15:00:00"}, "tx")
    collected = briefing_collect.gather(collect_ctx, NOW)
    maotai = collected.holdings[0]
    assert maotai.quote == {"pct": 1.5, "kind": "quote", "as_of": "2026-10-29 15:00:00"}
    assert maotai.settle["label"] == "T+1"
    assert collected.holdings[1].quote is None  # 没有行情缓存就不显示

    content = run(collect_ctx, collected, _template(),
                  _settings(collect_ctx, **{"network.llm_enabled": False}), None)
    assert content["holdings"][0]["quote"]["pct"] == 1.5
    assert content["holdings"][0]["settle"]["label"] == "T+1"
    assert content["holdings"][0]["news"][0]["kind"] == "news"
    assert content["holdings"][2]["news"][0]["kind"] == "announcement"


def test_fund_quote_prefers_today_estimate_then_latest_nav():
    from panel.briefing.collect import _fund_quote

    nav = [{"date": "2026-10-28", "unit": 2.0, "daily_pct": -0.5}, {"date": "2026-10-29", "unit": 2.1, "daily_pct": 1.2}]
    est_today = {"estimate": 2.2, "estimate_pct": 0.8, "as_of": "2026-10-30 14:30:00"}
    est_old = {"estimate": 2.2, "estimate_pct": 0.8, "as_of": "2026-10-29 14:30:00"}
    assert _fund_quote(est_today, nav, "2026-10-30") == {"pct": 0.8, "kind": "estimate", "as_of": "2026-10-30 14:30:00"}
    assert _fund_quote(est_old, nav, "2026-10-30") == {"pct": 1.2, "kind": "nav", "as_of": "2026-10-29"}
    assert _fund_quote(None, [], "2026-10-30") is None


def test_holding_summary_and_stance_verified(llm_ctx, monkeypatch):
    fake = FakeChat(
        classify_impact=lambda sid: "营收 1.2 亿元[1]",
        summary=("营收 1.2 亿元，利润 9.9 亿元[1]", "利好"),
    )
    monkeypatch.setattr(llm_client, "chat", fake)
    source = _source(1, title="【贵州茅台】业绩", text="营业收入 120000000")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
    )
    content = run(llm_ctx, collected, _template(),
                  _settings(llm_ctx, **{"consistency.scenes": []}), "sk-test-000000000000")
    summary = content["holdings"][0]["summary"]
    assert summary["text"] == "营收 1.2 亿元，利润 9.9 亿元[1]" and summary["stance"] == "利好"
    assert [c["status"] for c in summary["checks"]] == ["verified", "unverified"]
    assert fake.scenes.count("briefing.classify") == 1  # 不增加模型调用（R1）


def test_legacy_classify_array_has_no_summary(llm_ctx, monkeypatch):
    monkeypatch.setattr(llm_client, "chat", FakeChat())
    source = _source(1, title="【贵州茅台】业绩", text="正文")
    collected = _collected(
        [source],
        holdings=[HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [source])],
    )
    content = run(llm_ctx, collected, _template(),
                  _settings(llm_ctx, **{"consistency.scenes": []}), "sk-test-000000000000")
    assert content["holdings"][0]["summary"] is None
    assert content["holdings"][0]["news"][0]["importance"] == "重要"


# ------------------------------------------------------------------- morning redesign


def _morning_collected(market_news=(), meta=None, holdings=None):
    overnight = [_source(1, title="美股收涨", text="道指 上涨", kind="market")]
    macro = [_source(2, kind="macro", title="CPI", text="CPI: 1", fields={"重要性": "3"})]
    collected = _collected(
        overnight + macro + list(market_news),
        holdings=holdings,
        macro=macro,
        overnight=overnight,
        market_news=list(market_news),
    )
    collected.market_meta = meta or [{"group": "其他要闻"} for _ in market_news]
    return collected


def test_morning_content_has_new_sections(llm_ctx, monkeypatch):
    obj = {
        "headline": "美股收涨[1]",
        "highlights": ["要点一[1]", "要点二[1]", "要点三[1]", "要点四[1]"],
        "watch": ["关注后续[2]"],
        "review": [],
    }
    monkeypatch.setattr(llm_client, "chat", FakeChat(summary_obj=obj))
    content = run(
        llm_ctx, _morning_collected(), _template(highlight_count=3), _settings(llm_ctx), "sk-test-000000000000"
    )
    for key in ("signal", "headline", "focus", "watch", "review"):
        assert key in content
    assert len(content["highlights"]["items"]) == 3
    assert content["headline"]["text"] == "美股收涨[1]"
    assert content["watch"]["items"][0]["text"] == "关注后续[2]"
    assert content["focus"]["items"][0]["analysis"]["text"].startswith("分析：")
    assert content["signal"] == {"label": None, "basis": None}


def test_morning_fatal_summary_skips_focus(llm_ctx, monkeypatch):
    class QuotaOnSummary(FakeChat):
        def __call__(self, settings, api_key, messages, **kwargs):
            if "今日要点" in messages[-1]["content"]:
                self.scenes.append("briefing.highlights")
                raise LlmError("quota")
            return super().__call__(settings, api_key, messages, **kwargs)

    fake = QuotaOnSummary()
    monkeypatch.setattr(llm_client, "chat", fake)
    content = run(
        llm_ctx, _morning_collected(), _template(), _settings(llm_ctx), "sk-test-000000000000"
    )
    assert "briefing.focus" not in fake.scenes
    assert content["highlights"]["error"]
    assert content["focus"]["error"] == content["highlights"]["error"]


def test_morning_focus_candidates_priority(llm_ctx, monkeypatch):
    monkeypatch.setattr(llm_client, "chat", FakeChat())
    news = [
        _source(10 + i, kind="flash", title=f"要闻{i}", time=f"2026-10-30 07:{i:02d}")
        for i in range(10)
    ]
    content = run(
        llm_ctx, _morning_collected(market_news=news), _template(), _settings(llm_ctx), "sk-test-000000000000"
    )
    items = content["focus"]["items"]
    assert len(items) == 8
    assert items[0]["source"] == 2  # 三星宏观排在要闻前面
    assert [i["source"] for i in items[1:]] == [19, 18, 17, 16, 15, 14, 13]  # 同级按时间新的在前


def test_focus_candidates_order_by_kind():
    macro3 = _source(1, kind="macro", fields={"重要性": "3"})
    macro2 = _source(2, kind="macro", fields={"重要性": "2"})
    macro1 = _source(3, kind="macro", fields={"重要性": "1"})
    notice = _source(4, kind="announcement")
    ordinary = _source(5, kind="news")
    hold = _source(6, kind="flash")
    policy = _source(7, kind="flash")
    other = _source(8, kind="flash")
    block = HoldingBlock({"id": 1, "kind": "stock", "code": "600519", "name": "贵州茅台"}, "持仓", [notice, ordinary])
    collected = _collected(
        [], holdings=[block], macro=[macro1, macro2, macro3], market_news=[other, policy, hold]
    )
    collected.market_meta = [{"group": "其他要闻"}, {"group": "宏观政策"}, {"group": "与持仓相关"}]
    classified = {4: {"importance": "重要"}, 5: {"importance": "重要"}}
    pairs = briefing_generate._focus_candidates(collected, classified)
    assert [s.id for s, _ in sorted(pairs, key=lambda p: p[1])] == [1, 2, 4, 6, 7, 8]


def test_morning_watch_empty_on_non_trading_day(llm_ctx, monkeypatch):
    fake = FakeChat(summary_obj={"headline": "标题[1]", "highlights": ["要点[1]"], "watch": ["不该出现[1]"]})
    monkeypatch.setattr(llm_client, "chat", fake)
    collected = _morning_collected()
    collected.window_end = datetime(2026, 10, 31, 8, 30)  # 周六
    content = run(llm_ctx, collected, _template(), _settings(llm_ctx), "sk-test-000000000000")
    assert content["watch"] == {"items": [], "error": None}
    prompt = [m for scene, m in fake.calls if scene == "briefing.highlights"][0][-1]["content"]
    assert "后续值得关注" not in prompt


def _save_close(ctx, day, watch):
    with ctx.lock:
        reports_repo.save(
            ctx.conn,
            day,
            "close",
            {
                "status": "done",
                "created_at": f"{day} 16:00:00",
                "window_start": f"{day}T09:00:00",
                "window_end": f"{day}T16:00:00",
                "model": "deepseek-flash",
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "template": {},
                "sources": [],
                "content": {"watch": {"items": [{"text": t, "checks": []} for t in watch], "error": None}},
                "error": None,
            },
        )


def test_morning_reviews_previous_close_watch(llm_ctx, monkeypatch):
    llm_ctx.ensure_connection()
    _save_close(llm_ctx, "2026-10-29", ["看北向资金回流", "看消费板块修复"])
    obj = {
        "headline": "标题[1]",
        "highlights": ["要点[1]"],
        "watch": [],
        "review": [
            {"index": 1, "verdict": "应验", "reason": "北向净流入[1]"},
            {"index": 2, "verdict": "无法判断", "reason": "资料不足[1]"},
        ],
    }
    monkeypatch.setattr(llm_client, "chat", FakeChat(summary_obj=obj))
    content = run(llm_ctx, _morning_collected(), _template(), _settings(llm_ctx), "sk-test-000000000000")
    items = content["review"]["items"]
    assert len(items) == 2
    assert all(item["from"] == "close" for item in items)
    assert items[0]["text"] == "看北向资金回流" and items[0]["verdict"] == "应验"
    assert items[0]["reason"]["text"] == "北向净流入[1]"


def test_morning_review_empty_without_previous_close(llm_ctx, monkeypatch):
    monkeypatch.setattr(llm_client, "chat", FakeChat())
    content = run(llm_ctx, _morning_collected(), _template(), _settings(llm_ctx), "sk-test-000000000000")
    assert content["review"] == {"items": [], "error": None}


def test_morning_new_sections_carry_reason_when_model_off(llm_ctx, monkeypatch):
    monkeypatch.setattr(llm_client, "chat", FakeChat())
    content = run(
        llm_ctx,
        _morning_collected(),
        _template(),
        _settings(llm_ctx, **{"network.llm_enabled": False}),
        "sk-test-000000000000",
    )
    reason = "外部大模型已在设置中关闭"
    assert content["focus"]["error"] == reason
    assert content["watch"]["error"] == reason
    assert content["headline"] is None
    assert "signal" in content


def test_verification_counts_new_ai_texts(llm_ctx, monkeypatch):
    obj = {"headline": "标题 1 元[1]", "highlights": ["要点[1]"], "watch": ["关注[1]"], "review": []}
    monkeypatch.setattr(llm_client, "chat", FakeChat(summary_obj=obj))
    collected = _morning_collected()
    collected.sources[0] = _source(1, title="美股收涨", text="道指 上涨 1 元", kind="market")
    content = run(llm_ctx, collected, _template(), _settings(llm_ctx), "sk-test-000000000000")
    assert content["verification"]["total"] == 1


def test_morning_review_strips_foreign_markers(llm_ctx, monkeypatch):
    llm_ctx.ensure_connection()
    _save_close(llm_ctx, "2026-10-29", ["看北向资金回流[3]"])
    fake = FakeChat(summary_obj={"headline": "标题[1]", "highlights": ["要点[1]"], "watch": [], "review": []})
    monkeypatch.setattr(llm_client, "chat", fake)
    content = run(llm_ctx, _morning_collected(), _template(), _settings(llm_ctx), "sk-test-000000000000")
    prompt = [m for scene, m in fake.calls if scene == "briefing.highlights"][0][-1]["content"]
    assert "看北向资金回流" in prompt and "回流[3]" not in prompt
    assert content["review"]["items"][0]["text"] == "看北向资金回流"


def test_morning_review_skipped_on_non_trading_day(llm_ctx, monkeypatch):
    llm_ctx.ensure_connection()
    _save_close(llm_ctx, "2026-10-30", ["看北向资金回流"])
    fake = FakeChat(summary_obj={"headline": "标题[1]", "highlights": ["要点[1]"], "watch": []})
    monkeypatch.setattr(llm_client, "chat", fake)
    collected = _morning_collected()
    collected.window_end = datetime(2026, 10, 31, 8, 30)  # 周六
    content = run(llm_ctx, collected, _template(), _settings(llm_ctx), "sk-test-000000000000")
    assert content["review"] == {"items": [], "error": None}
    prompt = [m for scene, m in fake.calls if scene == "briefing.highlights"][0][-1]["content"]
    assert "此前的待验证事项" not in prompt


def test_morning_highlights_with_placeholder_answers(llm_ctx, monkeypatch):
    from panel.briefing import clean

    overnight = [_source(1, title="美股三大指数", text="", kind="market", fields={"道琼斯": "+0.85%"})]
    collected = _collected(overnight, overnight=overnight)
    obj = {"headline": "道指涨〔F1-1〕", "highlights": ["道指〔F1-1〕收涨", "b", "c"], "watch": [], "review": []}
    monkeypatch.setattr(llm_client, "chat", FakeChat(summary_obj=obj))
    content = run(llm_ctx, collected, _template(highlight_count=3), _settings(llm_ctx), "sk-test-000000000000")
    saved = clean.clean_record({"sources": [s.__dict__ for s in collected.sources], "content": content})["content"]
    assert saved["headline"]["text"] == "道指涨0.85%[1]"
    assert saved["highlights"]["items"][0]["text"] == "道指+0.85%[1]收涨"
    assert [c["status"] for c in saved["highlights"]["items"][0]["checks"]] == ["verified"]


def test_consistency_review_sees_placeholder_sources(llm_ctx, monkeypatch):
    overnight = [_source(1, title="美股三大指数", text="", kind="market", fields={"道琼斯": "+0.85%"})]
    collected = _collected(overnight, overnight=overnight)
    obj = {"headline": "h", "highlights": ["道指〔F1-1〕收涨", "b", "c"], "watch": [], "review": []}
    fake = FakeChat(summary_obj=obj, review=[{"index": 1, "consistent": True, "reason": "一致"}])
    monkeypatch.setattr(llm_client, "chat", fake)
    settings = _settings(llm_ctx)
    settings["consistency.scenes"] = ["briefing_highlights"]
    content = run(llm_ctx, collected, _template(highlight_count=3), settings, "sk-test-000000000000")
    assert "briefing.review" in fake.scenes
    assert content["highlights"]["consistency_done"] is True
    assert content["highlights"]["items"][0]["text"] == "道指+0.85%[1]收涨"
