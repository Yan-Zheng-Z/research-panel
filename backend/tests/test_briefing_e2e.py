"""End-to-end anti-hallucination acceptance for the morning briefing.

Every market input is a real fixture recorded in Task 3 (or the real stock/fund
adapter fixtures from Task 2); the model is a scripted fake.  One full service
generation must:

* retry one non-JSON classification answer exactly once and keep its news;
* verify one copied number, one changed digit, one uncited number and one
  number citing a missing source id, including an 亿 -> 元 conversion and a date;
* mark exactly one highlight inconsistent in the self-consistency review;
* never put fixture text or model text into the logs;
* save a briefing that keeps only verified numbers (user rule 2026-11-04): the
  per-number reasons are checked on the model output before cleaning.

Two fixture-selection notes:

* holding news uses two real rows of ``briefing_flash_news_em.csv`` because the
  recorded ``stock_news.csv`` rows (2026-10-29) fall outside every real-calendar
  window that also contains the 2026-10-31 flash fixtures; no data was altered;
* the macro adapter is the real one but is called with the fixture's date
  (2026-10-30) while the test clock is frozen at 2026-11-02.
"""

import json
import logging
import re
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import akshare
import httpx
import pandas as pd
import pytest

from panel import net
from panel import secrets, settings_store
from panel.ai import guard
from panel.briefing import market as briefing_market
from panel.briefing import repo, service
from panel.data import briefing_sources, store
from panel.instruments import repo as instruments_repo
from panel.ledger import repo as ledger_repo
from panel.ledger.positions import Tx
from panel.llm import client as llm_client
from panel.llm.client import ChatResult
from panel.market.calendar import load_calendar

FIX = Path(__file__).parent / "fixtures"
AK = FIX / "akshare"
TENCENT = FIX / "tencent"

DAY = "2026-11-02"
NOW = datetime(2026, 11, 2, 8, 30)
WINDOW_START = "2026-10-30T15:00:00"
WINDOW_END = "2026-11-02T08:30:00"

# The two stock news rows are real flash-news fixture rows (21:53 and 21:09 on
# 2026-10-31).  akshare_stock.fetch_news sorts newest first, so source 1 is the
# Bangladesh epidemic item and source 2 is the box-office item.
IMPACTS = {
    1: "死亡病例升至 173 例，需关注公共卫生风险[1]。",
    2: "预计减少利润 9 亿元[2]。",
}

HIGHLIGHTS = [
    "10月31日，票房 20.44 亿元（约 2,044,000,000 元）[2]。",
    "分析：若增速放缓，票房可能降至 20.54 亿元 [2]。",
    "全国影院银幕总数已超过 50000 块。",
    "预计全年票房可达 700 亿元 [999]。",
]

FALSE_REASON = "20.44 亿元被写成 20.54 亿元"
TRUE_REASON = "与资料一致"
SENTINEL = "__E2E_MODEL_CALL__"


def _result(text: str) -> ChatResult:
    return ChatResult(
        text=text,
        model="deepseek-flash",
        served_model="deepseek-flash",
        prompt_tokens=10,
        completion_tokens=5,
    )


class ScriptedModel:
    """Scripted fake for ``panel.llm.client.chat`` keyed by the prompt marker."""

    def __init__(self):
        self.calls: list[tuple[str, list[dict]]] = []
        self.classify_calls = 0
        self.api_keys: set[str | None] = set()
        self.review_indices: list[int] | None = None
        self.review_highlights: list[str] | None = None

    def __call__(self, settings, api_key, messages, **kwargs):
        user = messages[-1]["content"]
        if "【待复核要点】" in user:
            scene = "briefing.review"
        elif "请对以下每条新闻" in user:
            scene = "briefing.classify"
        elif "行业名单" in user:
            scene = "briefing.focus"
        elif "今日要点" in user:
            scene = "briefing.highlights"
        else:  # pragma: no cover - defensive
            raise AssertionError(f"unexpected model call: {user[:80]}")
        self.calls.append((scene, messages))
        self.api_keys.add(api_key)
        # Positive control for the log-leak assertion: a benign record that must
        # reach caplog before the "forbidden text absent" checks mean anything.
        logging.getLogger("panel.test.e2e").info("%s scene=%s", SENTINEL, scene)

        if scene == "briefing.classify":
            self.classify_calls += 1
            if self.classify_calls == 1:
                return _result("我不知道")
            ids = [int(value) for value in re.findall(r"【资料 (\d+)】", user)]
            answer = [
                {
                    "source": source_id,
                    "importance": "重要" if source_id == 2 else "一般",
                    "impact": IMPACTS[source_id],
                }
                for source_id in ids
            ]
            return _result(json.dumps(answer, ensure_ascii=False))
        if scene == "briefing.focus":
            # 关注列表的分析不含数字，所以清理后的 removed 计数不变
            ids = [int(value) for value in re.findall(r"【资料 (\d+)】", user)]
            answer = [
                {"source": i, "direction": "中性", "sectors": [], "analysis": f"分析：值得跟踪[{i}]"}
                for i in ids
            ]
            return _result(json.dumps(answer, ensure_ascii=False))
        if scene == "briefing.highlights":
            return _result(
                json.dumps([{"text": text} for text in HIGHLIGHTS], ensure_ascii=False)
            )

        block = user.split("【待复核要点】\n", 1)[1].split(
            "\n\n请做一次自一致性复核", 1
        )[0]
        parsed = []
        for line in block.splitlines():
            match = re.fullmatch(r"(\d+)\. (.*)", line)
            if match is None:
                raise AssertionError(f"review prompt line is not indexed: {line!r}")
            parsed.append((int(match.group(1)), match.group(2)))
        self.review_indices = [index for index, _ in parsed]
        self.review_highlights = [text for _, text in parsed]
        if self.review_indices != [1, 2, 3, 4]:
            raise AssertionError(f"review indices are not 1-based: {self.review_indices}")
        if self.review_highlights != HIGHLIGHTS:
            raise AssertionError("review prompt did not contain the indexed highlights")
        answer = [
            {
                "index": index,
                "consistent": "20.54 亿元" not in text,
                "reason": FALSE_REASON if "20.54 亿元" in text else TRUE_REASON,
            }
            for index, text in parsed
        ]
        return _result(json.dumps(answer, ensure_ascii=False))


def _wait_done(ctx, day: str, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    state = service.status(ctx, day)
    while time.monotonic() < deadline:
        state = service.status(ctx, day)
        if state["state"] != "running":
            return state
        time.sleep(0.01)
    raise AssertionError("briefing generation did not finish")


def _checks_by_raw(item: dict) -> dict[str, dict]:
    return {check["raw"]: check for check in item["checks"]}


@pytest.fixture
def seeded_portfolio(ctx):
    ctx.ensure_connection()
    with ctx.lock:
        conn = ctx.conn
        main = ledger_repo.add_account(conn, "主账户")
        fund_account = ledger_repo.add_account(conn, "基金账户")
        stock = instruments_repo.add_instrument(conn, "stock", "600519", "贵州茅台")
        sold_out = instruments_repo.add_instrument(conn, "stock", "000001", "平安银行")
        fund = instruments_repo.add_instrument(
            conn, "fund", "110022", "易方达消费行业股票"
        )
        watch = instruments_repo.add_instrument(conn, "etf", "510300", "沪深300ETF")
        ledger_repo.add_tx(
            conn,
            stock,
            main["id"],
            Tx("BUY", date(2026, 10, 20), Decimal("100"), Decimal("1500")),
        )
        ledger_repo.add_tx(
            conn,
            fund,
            fund_account["id"],
            Tx("BUY", date(2026, 10, 20), Decimal("1000"), Decimal("4.0")),
        )
        # A fully sold position must not reach the briefing at all.
        ledger_repo.add_tx(
            conn,
            sold_out,
            main["id"],
            Tx("BUY", date(2026, 10, 21), Decimal("100"), Decimal("10")),
        )
        ledger_repo.add_tx(
            conn,
            sold_out,
            main["id"],
            Tx("SELL", date(2026, 10, 22), Decimal("100"), Decimal("11")),
        )
        instruments_repo.add_watch(conn, watch)
        # Use the recorded real trade calendar so the window is calendar-driven.
        trade_days = sorted(
            pd.read_csv(AK / "trade_calendar.csv", dtype=str)["trade_date"].astype(str)
        )
        store.put_block(
            conn, "market", "", "trade_calendar", trade_days, "trade_calendar"
        )
        settings_store.set_many(
            conn,
            {
                "network.llm_enabled": True,
                "network.akshare_enabled": True,
                "consistency.scenes": ["briefing_highlights"],
            },
        )
    return ctx


@pytest.fixture
def fixture_market(monkeypatch):
    """Patch every external call so only fixtures are read (no network)."""
    us = pd.read_csv(AK / "briefing_us_indices.csv", dtype=str)
    a50 = pd.read_csv(AK / "briefing_a50.csv", dtype=str)
    commodities = pd.read_csv(AK / "briefing_commodities.csv", dtype=str)
    us10y = pd.read_csv(AK / "briefing_us10y.csv", dtype=str)
    macro = pd.read_csv(AK / "briefing_macro_calendar.csv", dtype=str)
    flash_cls = pd.read_csv(AK / "briefing_flash_news_cls.csv", dtype=str)
    flash_em = pd.read_csv(AK / "briefing_flash_news_em.csv", dtype=str)
    announcements = pd.read_csv(AK / "fund_announcement_report.csv", dtype=str)
    personnel = pd.read_csv(AK / "fund_announcement_personnel.csv", dtype=str)

    def index_us(symbol=None, **kwargs):
        rows = us[us["symbol"] == symbol].drop(columns=["symbol"])
        return rows.reset_index(drop=True)

    def stock_news(symbol=None, **kwargs):
        picked = flash_em.iloc[[2, 6]]
        return pd.DataFrame(
            {
                "新闻标题": picked["标题"].values,
                "新闻内容": picked["摘要"].values,
                "发布时间": picked["发布时间"].values,
                "文章来源": "东方财富",
                "新闻链接": picked["链接"].values,
            }
        )

    monkeypatch.setattr(akshare, "index_us_stock_sina", index_us)
    monkeypatch.setattr(akshare, "futures_foreign_hist", lambda **kw: a50)
    monkeypatch.setattr(
        akshare, "futures_foreign_commodity_realtime", lambda **kw: commodities
    )
    monkeypatch.setattr(akshare, "bond_zh_us_rate", lambda **kw: us10y)
    monkeypatch.setattr(akshare, "news_economic_baidu", lambda **kw: macro)
    monkeypatch.setattr(akshare, "stock_info_global_cls", lambda **kw: flash_cls)
    monkeypatch.setattr(akshare, "stock_info_global_em", lambda **kw: flash_em)
    monkeypatch.setattr(akshare, "stock_news_em", stock_news)
    monkeypatch.setattr(
        akshare, "fund_announcement_report_em", lambda **kw: announcements
    )
    monkeypatch.setattr(
        akshare, "fund_announcement_personnel_em", lambda **kw: personnel
    )

    # The frozen "now" is 2026-11-02 but the macro fixture was recorded for
    # 2026-10-30; call the real adapter with that date.
    real_macro = briefing_sources.fetch_macro_calendar
    monkeypatch.setattr(
        briefing_sources,
        "fetch_macro_calendar",
        lambda day: real_macro(date(2026, 10, 30)),
    )

    fx_bytes = (TENCENT / "fx_usdcny.txt").read_bytes()

    def fake_client(settings):
        return httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, content=fx_bytes))
        )

    monkeypatch.setattr(net, "httpx_client", fake_client)
    monkeypatch.setattr("panel.data.source._throttle", lambda source: None)
    return {
        "flash_titles": set(flash_em["标题"]) | set(flash_cls["标题"]),
        "flash_contents": set(flash_em["摘要"]) | set(flash_cls["内容"]),
        "macro_events": set(macro["事件"]),
        "stock_titles": set(flash_em.iloc[[2, 6]]["标题"]),
        "stock_contents": set(flash_em.iloc[[2, 6]]["摘要"]),
        "announcement_titles": set(announcements["公告标题"]) | set(personnel["公告标题"]),
    }


def test_briefing_end_to_end_anti_hallucination(
    seeded_portfolio, fixture_market, client, cn_clock, caplog, monkeypatch
):
    ctx = seeded_portfolio
    cn_clock.now = NOW
    caplog.set_level(logging.DEBUG)
    # httpx logs one INFO line per (mocked) request; it is noise, not panel output.
    monkeypatch.setattr(logging.getLogger("httpx"), "level", logging.WARNING)

    monkeypatch.setattr(secrets, "get_api_key", lambda workspace_id: "sk-test")
    monkeypatch.setattr(briefing_market, "sector_whitelist", lambda settings: (["半导体"], None))
    # 内置模板的要点条数改为 3；这条验收脚本给 4 条要点，所以存一份用户模板 highlight_count=4
    with ctx.lock:
        repo.save_template(ctx.conn, {"highlight_count": 4})
    model = ScriptedModel()
    monkeypatch.setattr(llm_client, "chat", model)
    # 保存前会清理未核实数字；逐个数字的核对原因要在清理前的输出上检查
    real_clean = service.clean.clean_record
    before_clean = []
    monkeypatch.setattr(
        service.clean, "clean_record", lambda r: before_clean.append(r) or real_clean(r)
    )

    assert service.generate_in_background(ctx, DAY, "manual") is True
    assert _wait_done(ctx, DAY)["state"] == "done"

    with ctx.lock:
        record = repo.get(ctx.conn, DAY)
    assert record is not None
    assert record["status"] == "done"
    assert record["error"] is None
    assert record["window_start"] == WINDOW_START
    assert record["window_end"] == WINDOW_END
    assert record["model"] == "deepseek-flash"
    with ctx.lock:
        calendar = load_calendar(ctx.conn)
    assert calendar.days is not None
    assert date(2026, 10, 30) in calendar.days

    saved = record["content"]
    (raw,) = before_clean
    content = raw["content"]

    # --- scripted call sequence -------------------------------------------------
    scenes = [scene for scene, _ in model.calls]
    assert scenes == [
        "briefing.classify",
        "briefing.classify",
        "briefing.highlights",
        "briefing.review",
        "briefing.focus",  # 晨报改版：要点之后多一次“值得关注”调用
    ]
    assert model.classify_calls == 2
    classify_ids = [
        [int(value) for value in re.findall(r"【资料 (\d+)】", messages[-1]["content"])]
        for scene, messages in model.calls
        if scene == "briefing.classify"
    ]
    assert classify_ids == [[1, 2], [1, 2]]
    assert model.api_keys == {"sk-test"}
    assert content["usage"]["calls"] == 5  # 加上 briefing.focus
    assert content["usage"]["cached_calls"] == 0
    assert model.review_highlights == HIGHLIGHTS

    # --- retried non-JSON batch still produces news ----------------------------
    holdings = content["holdings"]
    assert holdings[0]["error"] is None
    assert content["highlights"]["error"] is None
    news = holdings[0]["news"]
    assert [item["source"] for item in news] == [1, 2]
    assert [item["importance"] for item in news] == ["一般", "重要"]
    assert [item["impact"] for item in news] == [IMPACTS[1], IMPACTS[2]]
    assert all("我不知道" not in (item["impact"] or "") for item in news)

    # --- all fixture sections are present --------------------------------------
    assert [block["instrument"]["name"] for block in holdings] == [
        "贵州茅台",
        "易方达消费行业股票",
        "沪深300ETF",
    ]
    assert [block["group"] for block in holdings] == ["持仓", "持仓", "关注"]
    assert len(content["macro"]["items"]) == 156
    assert len(content["overnight"]["items"]) == 8
    assert len(content["market_news"]["items"]) == 10
    assert content["macro"]["items"][0]["title"] == "美国10月29日7年期国债竞拍-投标倍数(倍)"
    assert [item["title"] for item in content["overnight"]["items"]] == [
        "道琼斯",
        "纳斯达克",
        "标普 500",
        "富时中国A50期货",
        "COMEX黄金",
        "NYMEX原油",
        "10年期美债收益率",
        "美元兑人民币",
    ]
    assert {item["title"] for item in content["market_news"]["items"]} <= (
        fixture_market["flash_titles"]
    )

    # --- source table is numbered consecutively -------------------------------
    assert [source["id"] for source in record["sources"]] == list(range(1, 177))

    # --- verification totals and per-number reasons ---------------------------
    assert content["verification"] == {"total": 8, "verified": 4, "unverified": 4}

    impact_checks = _checks_by_raw(news[0])
    assert len(news[0]["checks"]) == 1
    assert impact_checks["173"]["status"] == "verified"
    impact_checks = _checks_by_raw(news[1])
    assert len(news[1]["checks"]) == 1
    assert impact_checks["9 亿元"]["status"] == "unverified"
    assert impact_checks["9 亿元"]["reason"] == guard.REASON_NOT_FOUND

    items = content["highlights"]["items"]
    assert [item["text"] for item in items] == HIGHLIGHTS
    assert [len(item["checks"]) for item in items] == [3, 1, 1, 1]

    first = _checks_by_raw(items[0])
    assert [first[raw]["status"] for raw in ("10月31日", "20.44 亿元", "2,044,000,000 元")] == [
        "verified",
        "verified",
        "verified",
    ]
    second = _checks_by_raw(items[1])
    assert second["20.54 亿元"]["status"] == "unverified"
    assert second["20.54 亿元"]["reason"] == guard.REASON_NOT_FOUND
    third = _checks_by_raw(items[2])
    assert third["50000"]["status"] == "unverified"
    assert third["50000"]["reason"] == guard.REASON_NO_CITATION
    fourth = _checks_by_raw(items[3])
    assert fourth["700 亿元"]["status"] == "unverified"
    assert fourth["700 亿元"]["reason"] == guard.REASON_MISSING_SOURCE

    # --- one and only one inconsistent highlight ------------------------------
    assert content["highlights"]["consistency_done"] is True
    assert model.review_indices == [1, 2, 3, 4]
    assert [item["consistent"] for item in items] == [True, False, True, True]
    assert items[1]["consistency_reason"] == FALSE_REASON

    # --- the saved briefing keeps only verified numbers (2026-11-04) -----------
    # removed: 要点与影响里 4 个，加复核理由里的 20.54 亿元
    assert saved["verification"] == {"total": 4, "verified": 4, "unverified": 0, "removed": 5}
    saved_items = saved["highlights"]["items"]
    assert saved_items[0]["text"] == HIGHLIGHTS[0]
    for item, bad in zip(saved_items[1:], ("20.54 亿元", "50000")):
        assert guard.DELETED_MARK in item["text"] and bad not in item["text"]
    # 第 4 条只引用了不存在的来源 [999]：整句删掉，空要点不显示（Q60）
    assert len(saved_items) == 3
    assert all("700 亿元" not in item["text"] for item in saved_items)
    saved_news = saved["holdings"][0]["news"]
    assert saved_news[0]["impact"] == IMPACTS[1]
    assert guard.DELETED_MARK in saved_news[1]["impact"] and "9 亿元" not in saved_news[1]["impact"]
    # 复核理由按要点引用的来源核对：20.44 亿元有出处保留，20.54 亿元删除
    assert saved_items[1]["consistency_reason"] == "20.44 亿元被写成 " + guard.DELETED_MARK
    assert all(c["status"] == "verified" for i in saved_items for c in i["checks"])
    assert client.get(f"/api/briefings/{DAY}").json()["content"]["verification"]["unverified"] == 0

    # --- the whole run never logs fixture text or model output ----------------
    logged = caplog.text
    # Positive control: the scripted model emitted one record per call; without
    # this the leak checks below would pass against an empty buffer.
    assert logged.count(SENTINEL) == len(model.calls)
    leaked = (
        fixture_market["flash_titles"]
        | fixture_market["flash_contents"]
        | fixture_market["macro_events"]
        | fixture_market["stock_titles"]
        | fixture_market["stock_contents"]
        | fixture_market["announcement_titles"]
    )
    for text in leaked:
        assert str(text) not in logged
    for text in [*HIGHLIGHTS, *IMPACTS.values(), "我不知道", FALSE_REASON]:
        assert text not in logged
    # Substring probes for the same leak, now meaningful thanks to the control.
    for probe in ("孟加拉国登革热", "20.44 亿元", "2,044,000,000", "20.54 亿元", "173 例"):
        assert probe not in logged
