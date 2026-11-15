import threading
from datetime import date

import pandas as pd
import pytest

from panel.ai import guard
from panel.industry_research import sources

TODAY = date(2026, 11, 15)
PARAMS = {"include_market": True, "include_report_heat": True, "include_library": True}


class _Ctx:
    conn = object()
    lock = threading.RLock()

    def ensure_connection(self):
        pass


class _Row(dict):
    pass


INSTRUMENTS = {
    7: _Row(id=7, kind="stock", code="600519", name="某公司", exchange="SH"),
    8: _Row(id=8, kind="fund", code="000001", name="某基金", exchange=None),
}


def _chunk(cid, title="研报甲", page=3):
    return {"chunk_id": cid, "item_id": cid * 10, "title": title, "page": page,
            "doc_date": "2026-11-01", "body": f"正文{cid}"}


@pytest.fixture
def calls(monkeypatch):
    calls = {"search": [], "market": []}
    monkeypatch.setattr(sources.settings_store, "get_all", lambda conn: {})
    monkeypatch.setattr(sources, "fetch_frame", lambda source, fn, settings=None, retries=0: fn())
    monkeypatch.setattr(sources.inst_repo, "get_instrument", lambda conn, i: INSTRUMENTS.get(i))

    def fake_market(ctx, name, params, *, today):
        calls["market"].append(name)
        return [guard.Source(id=0, kind="data", title="板块表现", time="2026-11-15", text="",
                             fields={"近1个月涨跌幅": "3.21%"})], []

    monkeypatch.setattr(sources.market, "market_sources", fake_market)
    monkeypatch.setattr(sources.akshare_stock, "fetch_profile", lambda code: pd.DataFrame([{
        "company": "某某股份", "industry": "白酒", "market": "上交所", "listed_date": "2001-08-27",
        "main_business": "白酒生产与销售", "indices": ""}]))
    monkeypatch.setattr(sources.search, "search_ctx",
                        lambda ctx, q, **f: calls["search"].append(f) or {"chunks": [_chunk(1)]})
    return calls


def test_industry_points_get_library_hits_by_industry(calls):
    g = sources.gather(_Ctx(), "industry", "半导体", PARAMS, today=TODAY)
    assert g.subject == {"kind": "industry", "target": "半导体", "name": "半导体", "industry": "半导体"}
    assert calls["search"] and all(f["industry"] == "半导体" for f in calls["search"])
    assert all(f["exclude_dd_roles"] == ["nav", "custody"] for f in calls["search"])
    assert "1-4" not in g.by_point
    assert g.by_point["1-1"] == g.by_point["2-1"]  # one deduped chunk source
    sid = g.by_point["1-1"][0]
    assert g.sources[sid - 1].title == "《研报甲》第3页"
    assert g.library_refs[sid] == {"item_id": 10, "page": 3}
    assert g.by_point["4-3"] and g.sources[g.by_point["4-3"][0] - 1].title == "板块表现"
    assert calls["market"] == ["半导体"]


def test_no_library_items_marks_points_missing(calls, monkeypatch):
    monkeypatch.setattr(sources.search, "search_ctx", lambda ctx, q, **f: {"chunks": []})
    g = sources.gather(_Ctx(), "industry", "半导体", PARAMS, today=TODAY)
    for pid, ids in g.by_point.items():
        if pid == "4-3":
            assert ids
        else:
            assert ids == []
            assert g.notes[pid] == "资料库中暂无该行业资料"
    assert "4-3" not in g.notes


def test_stock_company_point_searches_instrument(calls):
    g = sources.gather(_Ctx(), "stock", "7", PARAMS, today=TODAY, resolved={"industry": "白酒"})
    assert g.subject == {"kind": "stock", "target": "7", "name": "某公司", "code": "600519",
                         "industry": "白酒"}
    assert any(f.get("instrument_id") == 7 for f in calls["search"])
    ids = g.by_point["1-4"]
    prof = g.sources[ids[0] - 1]
    assert prof.title == "公司资料" and prof.kind == "data"
    assert prof.fields == {"公司名称": "某某股份", "所属行业": "白酒"}
    assert prof.text == "白酒生产与销售"
    assert len(ids) == 2  # profile + deduped library chunk


def test_stock_profile_failure_is_recorded(calls, monkeypatch):
    def boom(code):
        raise RuntimeError("x")

    monkeypatch.setattr(sources.akshare_stock, "fetch_profile", boom)
    monkeypatch.setattr(sources.search, "search_ctx", lambda ctx, q, **f: {"chunks": []})
    g = sources.gather(_Ctx(), "stock", "7", PARAMS, today=TODAY, resolved={"industry": "白酒"})
    assert g.errors["1-4"] == ["公司资料"]


def test_fund_sections_and_weight_source(calls):
    resolved = {"as_of": "2026Q3", "industries": [
        {"name": "白酒", "weight_pct": 12.5, "stocks": [{"code": "1", "name": "甲", "weight_pct": 12.5}]},
        {"name": "银行", "weight_pct": 6.0, "stocks": [{"code": "2", "name": "乙", "weight_pct": 6.0}]},
    ], "unmatched": [{"code": "3", "name": "丙", "weight_pct": 4.0}]}
    g = sources.gather(_Ctx(), "fund", "8", PARAMS, today=TODAY, resolved=resolved)
    assert g.subject == {"kind": "fund", "target": "8", "name": "某基金", "code": "000001"}
    assert g.sections == [{"index": 1, "industry": "白酒", "weight_pct": 12.5},
                          {"index": 2, "industry": "银行", "weight_pct": 6.0}]
    assert set(g.by_point) == {f"{i}-{n}" for i in (1, 2) for n in (1, 2, 3, 4)}
    assert calls["market"] == ["白酒", "银行"]
    assert {f.get("industry") for f in calls["search"]} == {"白酒", "银行"}
    (sid,) = g.summary_sources
    w = g.sources[sid - 1]
    assert w.title == "行业权重"
    assert w.fields == {"白酒合计占比": "12.50%", "银行合计占比": "6.00%", "未识别持仓合计占比": "4.00%"}
    assert "甲" in w.text and "丙" in w.text
    assert all(sid not in ids for ids in g.by_point.values())


def test_stock_without_industry_raises(calls):
    with pytest.raises(ValueError, match="请先选择所属行业"):
        sources.gather(_Ctx(), "stock", "7", PARAMS, today=TODAY, resolved={"industry": None})
    with pytest.raises(ValueError, match="前十大持仓都没有对应到同花顺行业"):
        sources.gather(_Ctx(), "fund", "8", PARAMS, today=TODAY,
                       resolved={"industries": [], "unmatched": []})
    with pytest.raises(ValueError, match="标的不存在"):
        sources.gather(_Ctx(), "stock", "8", PARAMS, today=TODAY, resolved={"industry": "白酒"})


def test_library_failure_is_recorded_not_raised(calls, monkeypatch):
    n = []

    def boom(ctx, q, **f):
        n.append(1)
        raise RuntimeError("no model")

    monkeypatch.setattr(sources.search, "search_ctx", boom)
    g = sources.gather(_Ctx(), "industry", "半导体", PARAMS, today=TODAY)
    assert g.library_error == "资料库检索不可用"
    assert len(n) == 1
    assert g.notes["1-1"] == "资料库检索不可用" and "4-3" not in g.notes
    assert g.by_point["4-3"]


def test_sources_numbered_from_one(calls):
    g = sources.gather(_Ctx(), "stock", "7", PARAMS, today=TODAY, resolved={"industry": "白酒"})
    assert [s.id for s in g.sources] == list(range(1, len(g.sources) + 1))
    for ids in g.by_point.values():
        assert all(1 <= i <= len(g.sources) for i in ids)
    perf = g.sources[g.by_point["4-3"][0] - 1]
    assert perf.fields == {"近1个月涨跌幅": "3.21%"}


def test_market_errors_attach_to_market_point(calls, monkeypatch):
    monkeypatch.setattr(sources.market, "market_sources",
                        lambda ctx, name, params, *, today: ([], ["板块表现", "研报热度"]))

    def boom(code):
        raise RuntimeError("x")

    monkeypatch.setattr(sources.akshare_stock, "fetch_profile", boom)
    g = sources.gather(_Ctx(), "stock", "7", PARAMS, today=TODAY, resolved={"industry": "白酒"})
    assert g.errors["4-3"] == ["板块表现", "研报热度"]
    assert "1-4" not in g.errors and g.notes["1-4"] == "公司资料暂时取不到"
    assert set(g.errors) == {"4-3"}


def test_library_failure_notes_every_non_market_point(calls, monkeypatch):
    monkeypatch.setattr(sources.search, "search_ctx",
                        lambda ctx, q, **f: (_ for _ in ()).throw(RuntimeError("no model")))
    g = sources.gather(_Ctx(), "industry", "半导体", PARAMS, today=TODAY)
    for pid, ids in g.by_point.items():
        if pid == "4-3":
            assert pid not in g.notes
        else:
            assert ids == [] and g.notes[pid] == "资料库检索不可用"


def test_profile_failure_with_library_hits_is_a_note(calls, monkeypatch):
    def boom(code):
        raise RuntimeError("x")

    monkeypatch.setattr(sources.akshare_stock, "fetch_profile", boom)
    g = sources.gather(_Ctx(), "stock", "7", PARAMS, today=TODAY, resolved={"industry": "白酒"})
    assert "1-4" not in g.errors
    assert g.by_point["1-4"] and g.notes["1-4"] == "公司资料暂时取不到"
