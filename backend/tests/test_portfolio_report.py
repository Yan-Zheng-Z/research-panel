"""Weekly / monthly portfolio report (fake model, local caches only, no network)."""

import json
import time as _time
from datetime import date, datetime
from decimal import Decimal

import pytest

from panel.ai import guard
from panel.briefing import archive, clean, collect, reports_repo
from panel.briefing import report_service as rs
from panel.briefing.collect import Collected, HoldingBlock
from panel.data import store
from panel.ledger import repo as ledger
from panel.ledger.positions import Tx
from panel.llm import service as llm_service
from panel.llm.client import ChatResult
from panel.market.calendar import Calendar
from panel.monitor import portfolio_report as pr

START, END = date(2026, 11, 2), date(2026, 11, 6)
NOW = datetime(2026, 11, 6, 16, 0)
BASE_DAY, DAYS = "2026-10-30", ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]


class Model:
    """Fake chat model: one reply per scene prefix; records the scenes called."""

    def __init__(self, summary=None, mover="分析：消息面偏暖[{n}]"):
        self.scenes, self.prompts = [], []
        self.summary = summary or {"headline": "本周组合小幅跑赢", "highlights": ["要点一", "要点二", "要点三"],
                                   "watch": ["下周关注"]}
        self.mover = mover

    def __call__(self, ctx, scene, messages, **kw):
        self.scenes.append(scene)
        self.prompts.append(messages[-1]["content"])
        if scene == pr.SUMMARY_SCENE:
            text = json.dumps(self.summary, ensure_ascii=False)
        else:
            text = json.dumps({"analysis": self.mover.format(n=1)}, ensure_ascii=False)
        return ChatResult(text=text, model="deepseek-flash", served_model="deepseek-flash",
                          prompt_tokens=10, completion_tokens=5, truncated=False, cached=False)


def _inst(conn, code, name, kind="stock"):
    cur = conn.execute(
        "INSERT INTO instruments (kind, code, name, exchange) VALUES (?,?,?,NULL)", (kind, code, name)
    )
    conn.commit()
    return cur.lastrowid


def _holding(conn, code, name, pct, kind="stock"):
    """Bought long before the period at 10; the period's total move is ``pct`` (a fraction)."""
    iid = _inst(conn, code, name, kind)
    closes = {BASE_DAY: 10.0, **{d: 10.0 for d in DAYS[:-1]}, DAYS[-1]: round(10.0 * (1 + pct), 4)}
    rows = [{"date": d, "close": c} for d, c in closes.items()]
    store.put_block(conn, kind, code, "kline", rows, "test")
    ledger.add_tx(conn, iid, 1, Tx(type="BUY", trade_date=date(2026, 10, 1),
                                   quantity=Decimal("100"), price=Decimal("10")))
    return iid


def _bench(conn, first, last):
    rows = [{"date": BASE_DAY, "close": first}] + [{"date": d, "close": first} for d in DAYS[:-1]]
    rows.append({"date": DAYS[-1], "close": last})
    store.put_block(conn, "market", "000300", "index_kline", rows, "test")


def _news(code, name, n=1):
    return [
        guard.Source(id=0, kind="news", title=f"{name}新闻{i}", time=f"2026-11-0{3 + i} 09:00",
                     text=f"{name}发布利好消息", url=None)
        for i in range(n)
    ]


def _gather(monkeypatch, news_by_code):
    def fake(ctx, now, **kw):
        with ctx.lock:
            insts = [dict(r["instrument"]) if isinstance(r, dict) else dict(r.instrument)
                     for r in ledger.positions(ctx.conn)]
        blocks = [HoldingBlock(instrument=i, group=collect.GROUP_HOLDING, news=list(news_by_code.get(i["code"], [])))
                  for i in insts]
        return Collected(window_start=kw["window"][0], window_end=kw["window"][1], holdings=blocks)

    monkeypatch.setattr(collect, "gather", fake)


def _run(ctx, monkeypatch, model=None, settings=None, key="k"):
    model = model or Model()
    monkeypatch.setattr(llm_service, "call", model)
    ctx.ensure_connection()
    return pr.run(
        ctx, "weekly", START, END,
        template={"params": {"highlight_count": 3}},
        settings=settings or {"network.llm_enabled": True}, api_key=key, now=NOW,
        expected_ws=ctx.workspace_id,
    ), model


@pytest.fixture
def seven(ctx, monkeypatch):
    """Seven holdings with distinct period returns; a benchmark that rose 0.8%."""
    ctx.ensure_connection()
    returns = [("600001", "甲", 0.10), ("600002", "乙", 0.06), ("600003", "丙", 0.03), ("600004", "丁", 0.0),
               ("600005", "戊", -0.02), ("600006", "己", -0.05), ("600007", "庚", -0.09)]
    with ctx.lock:
        for code, name, pct in returns:
            _holding(ctx.conn, code, name, pct)
        _bench(ctx.conn, 4000.0, 4032.0)
    return returns


def test_signal_rule_flat_within_half_point():
    assert pr.signal(0.012, 0.008)["label"] == "持平"
    assert pr.signal(0.013, 0.008)["label"] == "持平"  # exactly 0.5 points apart
    assert pr.signal(0.0131, 0.008)["label"] == "跑赢"
    assert pr.signal(0.0, 0.006)["label"] == "跑输"
    assert pr.signal(0.012, 0.008)["basis"] == "组合 +1.20% · 沪深300 +0.80%"
    assert pr.signal(0.012, None) == {"label": None, "basis": "组合 +1.20% · 沪深300 暂无数据"}


def test_weekly_content_shape(ctx, monkeypatch, seven):
    _gather(monkeypatch, {"600001": _news("600001", "甲")})
    content, model = _run(ctx, monkeypatch)
    assert set(content) >= {"signal", "headline", "bubbles", "movers", "highlights", "watch",
                            "period", "verification", "usage", "sources"}
    assert content["period"] == {"start": "2026-11-02", "end": "2026-11-06"}
    # 组合涨幅 = 七只等权重平均 ≈ 0.43%，沪深300 +0.80%：相差约 0.37 个百分点 → 持平
    assert content["signal"]["label"] == "持平"
    assert len(content["bubbles"]) == 4
    assert [b["title"] for b in content["bubbles"]] == [
        "本周组合收益", "本周沪深300涨跌", "本周最大回撤", "本周期末组合市值"]
    assert all(b["fields"] for b in content["bubbles"])
    assert len(content["highlights"]["items"]) == 3
    assert content["headline"]["text"].startswith("本周组合")
    assert [i["text"] for i in content["watch"]["items"]] == ["下周关注"]
    assert pr.SUMMARY_SCENE in model.scenes
    ids = [s.id for s in content["sources"]]
    assert ids == list(range(1, len(ids) + 1))
    assert [s.id for s in content["sources"][:4]] == [1, 2, 3, 4]  # program numbers come first


def test_movers_top_bottom_three(ctx, monkeypatch, seven):
    _gather(monkeypatch, {})
    content, _ = _run(ctx, monkeypatch)
    movers = content["movers"]
    assert [(m["side"], m["instrument"]["name"]) for m in movers] == [
        ("top", "甲"), ("top", "乙"), ("top", "丙"), ("bottom", "庚"), ("bottom", "己"), ("bottom", "戊")]
    assert movers[0]["pct_text"] == "+10.00%" and movers[3]["pct_text"] == "-9.00%"


def test_few_holdings_do_not_repeat(ctx, monkeypatch):
    ctx.ensure_connection()
    with ctx.lock:
        _holding(ctx.conn, "600001", "甲", 0.05)
        _holding(ctx.conn, "600002", "乙", -0.05)
    _gather(monkeypatch, {})
    content, _ = _run(ctx, monkeypatch)
    assert [(m["side"], m["instrument"]["name"]) for m in content["movers"]] == [
        ("top", "甲"), ("top", "乙")]


def test_mover_without_news_says_not_mentioned(ctx, monkeypatch, seven):
    _gather(monkeypatch, {"600001": _news("600001", "甲", 2)})
    content, model = _run(ctx, monkeypatch)
    by_name = {m["instrument"]["name"]: m for m in content["movers"]}
    assert by_name["乙"]["reason"] == {"text": "资料中未提及", "checks": []}
    assert by_name["乙"]["reason_error"] is None
    # only 甲 has news: exactly one mover call, and its prompt holds no other instrument's news
    assert model.scenes.count(pr.MOVER_SCENE) == 1
    mover_prompt = model.prompts[model.scenes.index(pr.MOVER_SCENE)]
    assert "甲新闻0" in mover_prompt and "乙" not in mover_prompt.split("【资料】")[1].split("问题")[0]
    assert by_name["甲"]["reason"]["text"].startswith("分析：")


def test_no_key_marks_ai_blocks_and_skips_calls(ctx, monkeypatch, seven):
    _gather(monkeypatch, {"600001": _news("600001", "甲")})
    content, model = _run(ctx, monkeypatch, key=None)
    assert model.scenes == []
    assert content["highlights"]["error"] == "尚未设置 API Key"
    by_name = {m["instrument"]["name"]: m for m in content["movers"]}
    assert by_name["甲"]["reason"] is None and by_name["甲"]["reason_error"] == "尚未设置 API Key"
    assert by_name["乙"]["reason"]["text"] == "资料中未提及"
    assert len(content["bubbles"]) == 4  # program numbers never depend on the model


def test_period_helpers():
    cal = Calendar({date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4), date(2026, 11, 5),
                    date(2026, 11, 6), date(2026, 11, 30), date(2026, 11, 27)})
    assert pr.period(cal, "weekly", date(2026, 11, 6)) == (date(2026, 11, 2), date(2026, 11, 6))
    assert pr.period(cal, "weekly", date(2026, 11, 4)) == (date(2026, 11, 2), date(2026, 11, 4))
    assert pr.period(cal, "monthly", date(2026, 11, 30)) == (date(2026, 11, 2), date(2026, 11, 30))
    assert pr.is_period_end(cal, "weekly", date(2026, 11, 6)) and not pr.is_period_end(cal, "weekly", date(2026, 11, 5))
    assert pr.is_period_end(cal, "monthly", date(2026, 11, 30))
    assert not pr.is_period_end(cal, "monthly", date(2026, 11, 27))
    holiday_friday = Calendar({date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4), date(2026, 11, 5)})
    assert pr.is_period_end(holiday_friday, "weekly", date(2026, 11, 5))


def test_clean_handles_mover_reasons_and_missing_keys():
    source = {"id": 1, "kind": "news", "title": "t", "text": "营收 100 亿元", "fields": None}
    content = {"movers": [{"reason": {"text": "分析：增长 999 亿元[1]", "checks": []}}, {"reason": None}, {}]}
    record = {"content": content, "sources": [source]}
    once = clean.clean_record(record)
    assert "999" not in once["content"]["movers"][0]["reason"]["text"]
    assert clean.clean_record(once) == once  # idempotent
    clean.clean_record({"content": {"movers": None}, "sources": []})  # tolerant
    clean.clean_record({"content": {}, "sources": []})


def test_archive_weekly_and_monthly(ctx):
    ctx.ensure_connection()
    assert archive.KINDS["weekly"] == "周报" and archive.KINDS["monthly"] == "月报"
    record = {
        "status": "done", "created_at": "2026-11-06T16:00:00", "window_start": "2026-11-02T00:00:00",
        "window_end": "2026-11-06T23:59:59", "model": "deepseek-flash", "prompt_tokens": 0,
        "completion_tokens": 0, "template": {"params": {}}, "sources": [],
        "content": {"movers": []}, "error": None,
    }
    with ctx.lock:
        for kind, name in (("weekly", "周报"), ("monthly", "月报")):
            reports_repo.save(ctx.conn, "2026-11-06", kind, record)
            item = archive.archive_report(ctx.conn, "2026-11-06", kind)
            assert item["title"] == f"{name} 2026-11-06" and item["kind"] == kind
            assert reports_repo.get(ctx.conn, "2026-11-06", kind) is None
            restored = archive.restore(ctx.conn, item["id"])
            assert restored["status"] == "done"
            archive.archive_report(ctx.conn, "2026-11-06", kind)
            row = archive.list_items(ctx.conn, kind)[0]
            archive.remove(ctx.conn, row["id"])
            assert archive.list_items(ctx.conn, kind) == []


def test_service_generates_weekly_and_saves_cleaned(ctx, monkeypatch, cn_clock, seven):
    cn_clock.now = NOW
    _gather(monkeypatch, {"600001": _news("600001", "甲")})
    monkeypatch.setattr(llm_service, "call", Model())
    monkeypatch.setattr(rs.secrets, "get_api_key", lambda ws: "k")
    # calendar: this week's trading days; the market snapshot must not be written for a weekly

    monkeypatch.setattr(rs, "load_calendar", lambda conn: Calendar({date.fromisoformat(d) for d in DAYS}))
    assert rs.generate_in_background(ctx, "2026-11-06", "weekly", "manual") is True
    deadline = _time.monotonic() + 10
    while _time.monotonic() < deadline and rs.status(ctx, "2026-11-06", "weekly")["state"] == "running":
        _time.sleep(0.01)
    with ctx.lock:
        record = reports_repo.get(ctx.conn, "2026-11-06", "weekly")
        snapshots = ctx.conn.execute("SELECT COUNT(*) FROM market_snapshots").fetchone()[0]
    assert record["status"] == "done" and record["window_start"].startswith("2026-11-02")
    assert record["content"]["signal"]["label"] == "持平"
    assert len(record["sources"]) >= 4 and snapshots == 0


def test_weekly_record_drops_numbers_missing_from_sources(ctx, monkeypatch, cn_clock, seven):
    """Hard rule end to end: a number the model made up never reaches the stored weekly record."""
    cn_clock.now = NOW
    _gather(monkeypatch, {"600001": _news("600001", "甲")})
    model = Model(
        summary={"headline": "本周组合小幅跑赢", "highlights": ["组合本周收益 4729.5%[1]", "要点二", "要点三"],
                 "watch": ["下周关注"]},
        mover="分析：甲公司利润增长 8613 亿元[{n}]",
    )
    monkeypatch.setattr(llm_service, "call", model)
    monkeypatch.setattr(rs.secrets, "get_api_key", lambda ws: "k")
    monkeypatch.setattr(rs, "load_calendar", lambda conn: Calendar({date.fromisoformat(d) for d in DAYS}))
    assert rs.generate_in_background(ctx, "2026-11-06", "weekly", "manual") is True
    deadline = _time.monotonic() + 10
    while _time.monotonic() < deadline and rs.status(ctx, "2026-11-06", "weekly")["state"] == "running":
        _time.sleep(0.01)
    with ctx.lock:
        record = reports_repo.get(ctx.conn, "2026-11-06", "weekly")
    assert record["status"] == "done"
    assert model.scenes.count(pr.MOVER_SCENE) == 1 and pr.SUMMARY_SCENE in model.scenes
    stored = json.dumps(record["content"], ensure_ascii=False)
    assert "4729" not in stored and "8613" not in stored
    texts = [i["text"] for i in record["content"]["highlights"]["items"]]
    assert texts and "要点二" in " ".join(texts)
    reason = {m["instrument"]["name"]: m for m in record["content"]["movers"]}["甲"]["reason"]
    assert reason is not None and reason["text"].startswith("分析：")


def test_holding_without_cached_prices_not_a_mover(ctx, monkeypatch, seven):
    with ctx.lock:
        iid = _inst(ctx.conn, "600099", "无价格")
        ledger.add_tx(ctx.conn, iid, 1, Tx(type="BUY", trade_date=date(2026, 10, 1),
                                           quantity=Decimal("100"), price=Decimal("10")))
    _gather(monkeypatch, {})
    content, _ = _run(ctx, monkeypatch)
    assert "无价格" not in [m["instrument"]["name"] for m in content["movers"]]
    assert len(content["movers"]) == 6


def test_period_on_holiday_friday_and_weekend_month_end():
    holiday_friday = Calendar({date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4), date(2026, 11, 5)})
    assert pr.period(holiday_friday, "weekly", date(2026, 11, 5)) == (date(2026, 11, 2), date(2026, 11, 5))
    assert pr.period(holiday_friday, "weekly", date(2026, 11, 6)) == (date(2026, 11, 2), date(2026, 11, 5))
    # October 2026 ends on a Saturday: the month closes on Friday the 30th
    october = Calendar({date(2026, 10, 9), date(2026, 10, 29), date(2026, 10, 30), date(2026, 11, 2)})
    assert pr.is_period_end(october, "monthly", date(2026, 10, 30))
    assert not pr.is_period_end(october, "monthly", date(2026, 10, 29))
    assert pr.period(october, "monthly", date(2026, 10, 31)) == (date(2026, 10, 9), date(2026, 10, 30))


def test_empty_portfolio_skips_generation(ctx, monkeypatch):
    ctx.ensure_connection()
    monkeypatch.setattr(collect, "gather", lambda *a, **k: pytest.fail("无持仓不取新闻"))
    content, model = _run(ctx, monkeypatch)
    assert model.scenes == []
    assert content["highlights"]["error"] == pr.NO_HOLDINGS
    assert content["watch"]["error"] == pr.NO_HOLDINGS
    assert content["movers"] == [] and content["bubbles"] == []
    assert content["period"] == {"start": "2026-11-02", "end": "2026-11-06"}


def test_verification_counts_each_number_once(ctx, monkeypatch, seven):
    _gather(monkeypatch, {"600001": _news("600001", "甲"), "600007": _news("600007", "庚")})
    model = Model(summary={"headline": "本周组合收益见[1]", "highlights": ["要点一"], "watch": []},
                  mover="分析：区间涨跌幅 +10.00%[{n}]")
    content, _ = _run(ctx, monkeypatch, model=model)
    reasons = [m["reason"] for m in content["movers"] if m["reason"] and m["reason"]["checks"]]
    assert reasons  # the mover reasons cite a number
    per_part = sum(len(r["checks"]) for r in reasons)
    per_part += sum(len(i.get("checks") or []) for i in content["highlights"]["items"])
    per_part += sum(len(i.get("checks") or []) for i in content["watch"]["items"])
    per_part += len((content["headline"] or {}).get("checks") or [])
    assert content["verification"]["total"] == per_part


def test_report_numbers_ignore_live_point(ctx):
    ctx.ensure_connection()
    with ctx.lock:
        iid = _inst(ctx.conn, "600001", "甲")
        rows = [{"date": d, "close": 10.0} for d in [BASE_DAY] + DAYS[:-1]]  # no close for END yet
        store.put_block(ctx.conn, "stock", "600001", "kline", rows, "test")
        ledger.add_tx(ctx.conn, iid, 1, Tx(type="BUY", trade_date=date(2026, 10, 1),
                                           quantity=Decimal("100"), price=Decimal("10")))
        store.put_block(ctx.conn, "stock", "600001", "quote",
                        {"price": 12.0, "change": 2.0, "time": f"{DAYS[-1]} 14:00:00"}, "test")
        numbers = pr._series_numbers(ctx.conn, START, END)
    assert numbers["end_value"] == 1000.0  # last real close, not the intraday quote
    assert numbers["portfolio"] == pytest.approx(0.0)
