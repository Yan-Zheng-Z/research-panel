import json
import math
from datetime import date, timedelta

import pytest

from panel.dd import public

TODAY = date(2026, 11, 15)
CODE = "110011"


def _days(n=800, end=TODAY):
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return list(reversed(out))


def _closes(seed, drift=0.0004, amp=0.01):
    v, rows = 1.0, []
    for i, d in enumerate(_days()):
        v *= 1 + drift + amp * math.sin(i * seed) + 0.004 * math.sin(i / 7 + seed)
        rows.append((d.isoformat(), v))
    return rows


def _nav_rows():
    return [{"date": d, "unit": v, "acc": v * 1.5, "daily_pct": 0.1} for d, v in _closes(0.9)]


def _idx_rows(seed):
    return [{"date": d, "close": v * 1000} for d, v in _closes(seed, drift=0.0002)]


INDEX_SEEDS = {"sh000300": 1.3, "sh000852": 1.7, "sz399370": 2.1, "sz399371": 2.9}


def _ok(data):
    return {"status": "ok", "data": data, "fetched_at": "x", "source": "t",
            "error": None, "last_success_at": "x", "stale": False}


def _err():
    return {"status": "error", "data": None, "fetched_at": None, "source": None,
            "error": "boom", "last_success_at": None, "stale": False}


def _blocks():
    return {
        (CODE, "nav"): _ok(_nav_rows()),
        (CODE, "overview"): _ok({"custodian": "某银行", "managers": "张三", "company": "某公司",
                                 "net_assets": "12.34亿元（截止至：2026年09月30日）",
                                 "benchmark": "沪深300"}),
        (CODE, "holdings"): _ok([
            {"stock_code": f"6000{i:02d}", "stock_name": f"股{i}", "weight_pct": 5.0 - i * 0.3,
             "shares": 1, "market_value": 1, "quarter": "2026Q3"} for i in range(10)]),
        (CODE, "industry"): _ok([
            {"industry": "制造业", "weight_pct": 40.0, "market_value": 1, "as_of": "2026-09-30"},
            {"industry": "金融业", "weight_pct": 20.0, "market_value": 1, "as_of": "2026-09-30"}]),
        (CODE, "announcements"): _ok([
            {"title": "基金经理变更公告", "date": "2026-01-10", "report_id": "1", "category": "人事公告"},
            {"title": "旧人事公告", "date": "2022-01-10", "report_id": "2", "category": "人事公告"},
            {"title": "季报", "date": "2026-10-20", "report_id": "3", "category": "定期报告"}]),
        ("", "managers"): _ok([
            {"name": "张三", "company": "某公司", "fund_code": CODE, "fund_name": "本基金",
             "tenure": "5年又10天", "aum": "100亿元", "best_return": "50%"},
            {"name": "张三", "company": "某公司", "fund_code": "000001", "fund_name": "另一只",
             "tenure": "5年又10天", "aum": "100亿元", "best_return": "50%"},
            {"name": "李四", "company": "某公司", "fund_code": "000002", "fund_name": "别人的",
             "tenure": "1年", "aum": "1亿元", "best_return": "5%"}]),
        **{(sym, "style_index"): _ok(_idx_rows(seed)) for sym, seed in INDEX_SEEDS.items()},
    }


@pytest.fixture
def blocks(monkeypatch):
    b = _blocks()
    calls = []

    def fake(ctx, inst, name):
        calls.append((inst["code"], name))
        return b.get((inst["code"], name), _err())

    monkeypatch.setattr(public, "refresh_block", fake)
    b["calls"] = calls
    return b


INST = {"id": 1, "kind": "fund", "code": CODE, "name": "测试基金", "exchange": None}
TEMPLATE = {"include_personnel_notices": True, "include_holdings": True}


def _gather(ctx, template=TEMPLATE):
    return public.gather_public(ctx, INST, template, today=TODAY)


def test_public_facts_cover_data_checkpoints(ctx, blocks):
    facts = _gather(ctx)
    for cid in ("1-1", "1-2", "1-4", "2-1", "2-2", "3-3", "4-1", "4-2", "4-3", "5-1", "5-3"):
        assert facts.by_checkpoint.get(cid), cid
    assert facts.errors == {}
    assert facts.series
    assert all(s.kind == "data" and s.id == 0
               for ss in facts.by_checkpoint.values() for s in ss)
    s33 = facts.by_checkpoint["3-3"][0]
    assert "最大回撤(%)" in s33.fields
    float(s33.fields["最大回撤(%)"])
    assert "2-3" not in facts.by_checkpoint  # no scale history


def test_failed_dataset_reports_error_name(ctx, blocks):
    blocks[(CODE, "nav")] = _err()
    facts = _gather(ctx)
    assert facts.errors["3-3"] == ["净值"]
    assert "3-3" not in facts.by_checkpoint
    assert facts.series is None
    assert facts.errors["2-2"] == ["净值"]
    assert facts.by_checkpoint["5-1"]


def test_failed_index_reports_index_name(ctx, blocks):
    blocks[("sh000300", "style_index")] = _err()
    facts = _gather(ctx)
    assert facts.errors["3-3"] == ["指数行情"]
    assert facts.errors["2-2"] == ["指数行情"]
    assert facts.errors["4-3"] == ["指数行情"]
    assert all("最大回撤(%)" in s.fields for s in facts.by_checkpoint["3-3"])  # drawdown needs no benchmark


def _snap(ctx, day, net_assets):
    ctx.ensure_connection()
    with ctx.lock:
        ctx.conn.execute(
            "INSERT INTO snapshots (kind, code, dataset, day, payload_json, source, recorded_at)"
            " VALUES ('fund', ?, 'overview', ?, ?, 't', 'x')",
            (CODE, day, json.dumps({"net_assets": net_assets}, ensure_ascii=False)))
        ctx.conn.commit()


def test_scale_points_from_snapshots_dedupe_by_date(ctx):
    _snap(ctx, "2026-01-01", "10.00亿元（截止至：2025年12月31日）")
    _snap(ctx, "2026-01-02", "10.50亿元（截止至：2025年12月31日）")  # same cut-off date
    _snap(ctx, "2026-04-01", "5000.00万元（截止至：2026年03月31日）")
    _snap(ctx, "2026-05-01", "无数据")
    pts = public.scale_points(ctx, CODE)
    assert [p["date"] for p in pts] == ["2025-12-31", "2026-03-31"]
    assert pts[1]["scale_yi"] == pytest.approx(0.5)
    assert pts[0]["scale_yi"] == pytest.approx(10.0)


def test_scale_segments_need_three(ctx, blocks):
    # the live overview adds one point (2026-09-30); two distinct scales -> no segments
    _snap(ctx, "2025-06-01", "5.00亿元（截止至：2025年05月31日）")
    facts = _gather(ctx)
    assert "2-3" not in facts.by_checkpoint
    for day, na in (("2025-01-01", "1.00亿元（截止至：2024年12月31日）"),
                    ("2025-09-01", "20.00亿元（截止至：2025年08月31日）"),
                    ("2026-03-01", "30.00亿元（截止至：2026年02月28日）"),
                    ("2026-06-01", "40.00亿元（截止至：2026年05月31日）")):
        _snap(ctx, day, na)
    facts = _gather(ctx)
    srcs = facts.by_checkpoint.get("2-3")
    assert srcs and any("规模分段" in s.title for s in srcs)


def test_personnel_notices_last_three_years_only(ctx, blocks):
    facts = _gather(ctx)
    srcs = facts.by_checkpoint["1-2"]
    text = " ".join(s.title + s.text + str(s.fields) for s in srcs)
    assert "基金经理变更公告" in text
    assert "旧人事公告" not in text and "季报" not in text
    count = next(s for s in srcs if s.fields)
    assert count.fields["近3年人事公告数"] == "1"


def test_template_switch_skips_holdings(ctx, blocks):
    facts = _gather(ctx, {"include_personnel_notices": False, "include_holdings": False})
    assert "2-1" not in facts.by_checkpoint and "1-2" not in facts.by_checkpoint
    names = {n for _, n in blocks["calls"]}
    assert not names & {"holdings", "industry", "announcements"}
    assert facts.errors == {}


def test_label_prefixes_titles():
    series = [{"date": d, "value": v} for d, v in _closes(0.9)]
    bench = [{"date": d, "value": v} for d, v in _closes(1.3, drift=0.0002)]
    style = {n: [{"date": d, "value": v} for d, v in _closes(s, drift=0.0002)]
             for n, s in (("沪深300", 1.3), ("中证1000", 1.7))}
    out = public.nav_facts(series, bench, style, label="产品甲")
    assert {"2-2", "3-3", "4-2", "4-3"} <= set(out)
    assert all(s.title.startswith("产品甲") for ss in out.values() for s in ss)
    plain = public.nav_facts(series, bench, style)
    assert not any(s.title.startswith("产品甲") for ss in plain.values() for s in ss)


def test_manager_share_of_aum_in_1_4(ctx, blocks):
    facts = _gather(ctx)
    s = facts.by_checkpoint["1-4"][0]
    assert s.fields["本基金占其管理总规模(%)"] == "12.34"  # 12.34 / 100
    assert "2026-09-30" in s.text
    blocks[(CODE, "overview")] = _ok({"custodian": "某银行", "net_assets": "未知"})
    s = _gather(ctx).by_checkpoint["1-4"][0]
    assert "本基金占其管理总规模(%)" not in s.fields


def test_nav_basis_not_mixed(ctx, blocks):
    rows = _nav_rows()
    rows[10]["acc"] = None
    rows = [dict(r) for r in rows]
    series = public._nav_series(rows)
    assert [p["value"] for p in series] == [r["unit"] for r in rows]
    full = public._nav_series(_nav_rows())
    assert full[0]["value"] == pytest.approx(_nav_rows()[0]["unit"] * 1.5)


def test_drawdown_without_benchmark():
    series = [{"date": d, "value": v} for d, v in _closes(0.9)]
    out = public.nav_facts(series, None, {})
    assert "最大回撤(%)" in out["3-3"][0].fields
    assert len(out["3-3"]) == 1 and "4-3" not in out
