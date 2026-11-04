"""Market data gathering for the midday/close reports (fake adapters, no network)."""

import contextlib
from datetime import datetime

import pandas as pd
import pytest

from panel.ai.guard import Source
from panel.briefing import collect, market, reports_repo
from panel.data.source import DataUnavailable

NOW = datetime(2026, 11, 4, 11, 30)
TODAY = "2026-11-04"


def _indices(client=None):
    rows = [
        ("sh000001", "上证指数", 4000.0, 10.0, 0.25, 9000.0),
        ("sz399001", "深证成指", 13000.0, 50.0, 0.39, 7200.0),
        ("sz399006", "创业板指", 3000.0, 30.0, 1.00, 2000.0),
        ("sh000688", "科创50", 1000.0, 5.0, 0.50, 500.0),
        ("sh000300", "沪深300", 4500.0, 9.0, 0.20, 3000.0),
        ("sh000852", "中证1000", 7000.0, 70.0, 1.01, 1800.0),
        ("sh000016", "上证50", 3000.0, -3.0, -0.10, 900.0),
    ]
    return pd.DataFrame(
        [
            {
                "symbol": s, "name": n, "price": p, "change": c, "pct": pct,
                "amount_yi": a, "time": "2026-11-04 11:30:00",
            }
            for s, n, p, c, pct, a in rows
        ]
    )


def _breadth():
    return pd.DataFrame(
        [
            {
                "up": 4331.0, "down": 764.0, "flat": 100.0, "limit_up": 121.0,
                "limit_down": 11.0, "real_limit_up": 100.0, "real_limit_down": 8.0,
                "suspended": 5.0, "activity_pct": 80.0, "as_of": "2026-11-04 11:30:00",
            }
        ]
    )


NAMES = ["半导体", "白酒", "银行", "煤炭", "电力", "钢铁", "汽车", "软件"]


def _industries():
    pcts = [4.1, 3.0, 2.0, 1.0, 0.5, 0.0, -1.0, -2.5]
    return pd.DataFrame(
        {
            "name": NAMES, "pct": pcts, "amount_yi": 100.0, "net_inflow_yi": 1.0,
            "up": 10.0, "down": 5.0, "leader": "龙头", "leader_pct": 9.0,
        }
    )


def _flow():
    nets = [9.0, 5.0, 3.0, 1.0, 0.5, -0.5, -4.0, -8.0]
    return pd.DataFrame(
        {
            "name": NAMES, "pct": 1.0, "inflow_yi": 10.0, "outflow_yi": 5.0, "net_yi": nets,
        }
    )


def _concepts():
    return pd.DataFrame(
        {
            "name": ["芯片", "AI", "光伏", "锂电", "军工", "医药", "消费"],
            "pct": [5.0, 4.0, 3.0, 2.0, 1.0, -1.0, -2.0],
            "count": 50.0,
        }
    )


def _zt(day):
    return pd.DataFrame(
        {
            "code": ["600001", "600002", "600003"], "name": ["甲", "乙", "丙"],
            "pct": [10.0, 10.0, 10.0], "boards": [1.0, 4.0, 2.0],
        }
    )


def _margin(day):
    return pd.DataFrame(
        {"date": ["2026-11-03", "2026-11-04"], "margin_balance_yi": [1000.0, 1012.5]}
    )


@pytest.fixture
def patched(monkeypatch):
    ms = market.market_sources
    monkeypatch.setattr(ms, "fetch_index_quotes", _indices)
    monkeypatch.setattr(ms, "fetch_breadth", _breadth)
    monkeypatch.setattr(ms, "fetch_ths_industries", _industries)
    monkeypatch.setattr(ms, "fetch_ths_fund_flow", _flow)
    monkeypatch.setattr(ms, "fetch_sina_concepts", _concepts)
    monkeypatch.setattr(ms, "fetch_zt_pool", _zt)
    monkeypatch.setattr(ms, "fetch_margin_sse", _margin)
    monkeypatch.setattr(market.net, "httpx_client", lambda settings: contextlib.nullcontext())
    monkeypatch.setattr("panel.data.source.time.sleep", lambda s: None)
    return ms


def test_gather_market_midday_keys(ctx, patched):
    data = market.gather_market(ctx, NOW, "midday")
    for key in ("turnover", "breadth", "industry_top", "flow_top", "style"):
        assert key in data.by_key
    assert "index:sh000001" in data.by_key
    for key in ("concept_top", "margin", "limit_up", "streaks"):
        assert key not in data.by_key
    assert data.errors == {}
    assert all(s.id == 0 and s.kind == "market" for s in data.sources)
    assert data.signal["label"] == "偏暖"
    assert data.signal["basis"] == "上涨 4331 · 下跌 764 · 涨停 121 / 跌停 11"


def test_gather_market_close_keys(ctx, patched):
    data = market.gather_market(ctx, NOW, "close")
    expected = {
        "turnover", "breadth", "industry_top", "flow_top", "style",
        "concept_top", "limit_up", "margin", "streaks",
    }
    assert expected <= set(data.by_key)
    assert "hsgt" not in data.by_key
    assert sum(1 for k in data.by_key if k.startswith("index:")) == 7
    assert data.errors == {}
    assert data.by_key["margin"].fields["较前一日变化(亿元)"] == "+12.50"
    assert data.by_key["limit_up"].fields["最高连板"] == 4
    assert data.sector_names == NAMES
    assert data.snapshot["industry_top5"] == NAMES[:5]
    assert data.snapshot["concept_top5"] == ["芯片", "AI", "光伏", "锂电", "军工"]
    assert data.snapshot["turnover_yi"] == 16200.0
    assert len(data.sources) == len(data.by_key)


def test_market_no_previous_snapshot_omits_comparisons(ctx, patched):
    data = market.gather_market(ctx, NOW, "close")
    assert "比上一交易日同时段" not in data.by_key["turnover"].fields
    assert data.by_key["turnover"].fields["成交额(亿元)"] == "16200.00"
    assert set(data.by_key["streaks"].fields.values()) == {"连续1天"}
    assert data.errors == {}


def test_market_turnover_compares_previous_slot(ctx, patched):
    ctx.ensure_connection()
    with ctx.lock:
        reports_repo.add_snapshot(
            ctx.conn, "2026-11-03", "midday",
            {"turnover_yi": 14464.29, "captured_at": "2026-11-03 11:35:00"},
        )
    data = market.gather_market(ctx, NOW, "midday")
    assert data.by_key["turnover"].fields["比上一交易日同时段"] == "+12.0%"


def test_market_streaks_use_stored_close_snapshots(ctx, patched):
    ctx.ensure_connection()
    with ctx.lock:
        reports_repo.add_snapshot(ctx.conn, "2026-11-03", "close",
            {"industry_top5": ["半导体", "白酒", "x"], "captured_at": "2026-11-03 15:10:00"})
        reports_repo.add_snapshot(ctx.conn, "2026-11-02", "close",
            {"industry_top5": ["半导体", "y"], "captured_at": "2026-11-02 15:10:00"})
        reports_repo.add_snapshot(ctx.conn, TODAY, "close", {"industry_top5": ["半导体"]})
    fields = market.gather_market(ctx, NOW, "close").by_key["streaks"].fields
    assert fields["半导体"] == "连续3天"
    assert fields["白酒"] == "连续2天"
    assert fields["银行"] == "连续1天"


def test_market_one_source_failing_keeps_others(ctx, patched, monkeypatch):
    def boom():
        raise RuntimeError("down")

    monkeypatch.setattr(patched, "fetch_breadth", boom)
    data = market.gather_market(ctx, NOW, "midday")
    assert "breadth" in data.errors and "取数失败" in data.errors["breadth"]
    assert data.signal["label"] is None
    assert "breadth" not in data.by_key
    for key in ("turnover", "industry_top", "flow_top", "style"):
        assert key in data.by_key


def test_industry_values_text_format(ctx, patched):
    fields = market.gather_market(ctx, NOW, "midday").by_key["industry_top"].fields
    assert fields["领涨1"] == "半导体 +4.10%"
    assert fields["领跌1"] == "软件 -2.50%"


def test_overnight_signal_of():
    def src(name, pct):
        return Source(id=1, kind="market", title=name, time="x", text="", fields={"涨跌幅": f"{pct}%"})

    c = collect.Collected(
        window_start=NOW, window_end=NOW,
        overnight=[src("道琼斯", 0.5), src("纳斯达克", 1.2), src("标普 500", -0.6), src("富时中国A50期货", 9.0)],
    )
    out = market.overnight_signal_of(c)
    assert out == {"label": "隔夜偏强", "basis": "美股三大指数 2 涨 1 跌"}
    assert market.overnight_signal_of(collect.Collected(window_start=NOW, window_end=NOW)) == {
        "label": None, "basis": None,
    }


def test_sector_whitelist(ctx, patched):
    names, reason = market.sector_whitelist({})
    assert names == NAMES and reason is None


def test_sector_whitelist_failure(monkeypatch):
    def boom():
        raise RuntimeError("x")

    monkeypatch.setattr(market.market_sources, "fetch_ths_industries", boom)
    monkeypatch.setattr("panel.data.source.time.sleep", lambda s: None)
    names, reason = market.sector_whitelist({})
    assert names == [] and reason


# ----------------------------------------------------------------- collect.gather


@pytest.fixture
def gather_env(ctx, monkeypatch):
    bs = collect.briefing_sources
    monkeypatch.setattr("panel.data.source.time.sleep", lambda s: None)
    monkeypatch.setattr(
        bs, "fetch_macro_calendar",
        lambda day: pd.DataFrame(
            [{"time": f"{day} 09:30", "region": "中国", "event": "PMI", "actual": "50",
              "forecast": "50", "previous": None, "importance": 3}]
        ),
    )
    monkeypatch.setattr(
        bs, "fetch_us_indices",
        lambda: pd.DataFrame(
            [{"name": "道琼斯", "symbol": ".DJI", "date": "2026-11-03", "close": 1.0,
              "change": 1.0, "pct": 0.2}]
        ),
    )
    monkeypatch.setattr(
        bs, "fetch_a50",
        lambda: pd.DataFrame(
            [{"name": "A50", "date": "2026-11-03", "close": 1.0, "change": 1.0, "pct": 0.3}]
        ),
    )
    monkeypatch.setattr(
        bs, "fetch_commodities",
        lambda: pd.DataFrame(
            [{"name": "黄金", "price": 1.0, "change": 1.0, "pct": 0.3, "time": "2026-11-04 04:00"}]
        ),
    )
    monkeypatch.setattr(
        bs, "fetch_us10y",
        lambda: pd.DataFrame(
            [{"name": "美债", "date": "2026-11-03", "value": 4.0, "change_bp": 1.0}]
        ),
    )
    monkeypatch.setattr(
        bs, "fetch_usdcny",
        lambda client: pd.DataFrame(
            [{"name": "美元兑人民币", "price": 7.1, "change": 0.0, "pct": 0.0, "time": "2026-11-04 05:00"}]
        ),
    )
    monkeypatch.setattr(
        bs, "fetch_flash_news",
        lambda: pd.DataFrame(
            [
                {"title": "窗口内快讯", "content": "内容", "time": "2026-11-04 08:00",
                 "source": "财联社", "url": None},
                {"title": "窗口外快讯", "content": "内容", "time": "2026-11-04 12:00",
                 "source": "财联社", "url": None},
            ]
        ),
    )
    monkeypatch.setattr(collect.net, "httpx_client", lambda settings: contextlib.nullcontext())
    return ctx


def test_gather_default_unchanged(gather_env):
    c = collect.gather(gather_env, datetime(2026, 11, 4, 8, 30))
    assert len(c.macro) == 1 and c.macro[0].time == "2026-11-04 09:30"
    assert len(c.overnight) >= 4
    assert [s.title for s in c.market_news]
    assert [s.id for s in c.sources] == list(range(1, len(c.sources) + 1))
    assert c.errors == {}


def test_gather_window_and_include(gather_env):
    now = datetime(2026, 11, 4, 8, 30)
    only_flash = collect.gather(gather_env, now, include=frozenset({"flash"}))
    assert only_flash.macro == [] and only_flash.overnight == []
    assert only_flash.market_news

    start, end = datetime(2026, 11, 4, 7, 0), datetime(2026, 11, 4, 9, 0)
    c = collect.gather(gather_env, now, window=(start, end), include=frozenset({"flash"}))
    assert c.window_start == start and c.window_end == end
    assert [s.title for s in c.market_news] == ["窗口内快讯"]

    c = collect.gather(
        gather_env, now, include=frozenset({"macro"}), macro_day=datetime(2026, 11, 3).date()
    )
    assert c.macro[0].time == "2026-11-03 09:30"


def _seed_midday(ctx, captured_at):
    ctx.ensure_connection()
    with ctx.lock:
        reports_repo.add_snapshot(
            ctx.conn, "2026-11-03", "midday", {"turnover_yi": 14464.29, "captured_at": captured_at}
        )


def test_market_turnover_ignores_off_window_previous_snapshot(ctx, patched):
    _seed_midday(ctx, "2026-11-03 15:40:00")  # captured after the close, not a midday value
    data = market.gather_market(ctx, NOW, "midday")
    assert "比上一交易日同时段" not in data.by_key["turnover"].fields


def test_market_turnover_ignores_snapshot_without_capture_time(ctx, patched):
    ctx.ensure_connection()
    with ctx.lock:
        reports_repo.add_snapshot(ctx.conn, "2026-11-03", "midday", {"turnover_yi": 14464.29})
    data = market.gather_market(ctx, NOW, "midday")
    assert "比上一交易日同时段" not in data.by_key["turnover"].fields


def test_market_snapshot_records_capture_time(ctx, patched):
    data = market.gather_market(ctx, NOW, "midday")
    assert data.snapshot["captured_at"] == "2026-11-04 11:30:00"


def test_snapshot_window_rules():
    assert market.snapshot_in_window("midday", datetime(2026, 11, 4, 11, 30))
    assert market.snapshot_in_window("midday", datetime(2026, 11, 4, 12, 59))
    assert not market.snapshot_in_window("midday", datetime(2026, 11, 4, 13, 0))
    assert not market.snapshot_in_window("midday", datetime(2026, 11, 4, 11, 29))
    assert market.snapshot_in_window("close", datetime(2026, 11, 4, 15, 0))
    assert not market.snapshot_in_window("close", datetime(2026, 11, 4, 14, 59))


def test_breadth_source_carries_activity(ctx, patched):
    data = market.gather_market(ctx, NOW, "midday")
    assert data.by_key["breadth"].fields["活跃度"] == "80.00%"
