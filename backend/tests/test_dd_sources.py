import datetime as dt
import io
import math
from datetime import date, timedelta

import openpyxl
import pytest

from panel.dd import public, repo, sources
from panel.library import embed, ingest

TODAY = date(2026, 11, 15)
SYMBOLS = {"sh000300": 1.3, "sh000852": 1.7, "sz399370": 2.1, "sz399371": 2.9, "sh000905": 0.5}


def _days(n=500):
    out, d = [], TODAY
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return list(reversed(out))


def _nav_points(seed=0.9):
    v, out = 1.0, []
    for i, d in enumerate(_days()):
        v *= 1 + 0.0004 + 0.01 * math.sin(i * seed)
        out.append((d, v))
    return out


def _xlsx(rows) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _nav_xlsx(points=None, header=("净值日期", "单位净值", "累计净值")):
    points = points or _nav_points()
    return _xlsx([list(header)] + [[dt.datetime(d.year, d.month, d.day), round(v, 4), round(v + 1, 4)]
                                   for d, v in points])


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(ingest, "_extract", lambda c, item_id: None)
    calls = []

    def fake_index(ctx, symbol):
        calls.append(symbol)
        if symbol not in SYMBOLS:
            return None, "boom"
        v, out = 1000.0, []
        for i, d in enumerate(_days()):
            v *= 1 + 0.0002 + 0.008 * math.sin(i * SYMBOLS[symbol])
            out.append({"date": d.isoformat(), "value": v})
        return out, None

    monkeypatch.setattr(public, "index_series", fake_index)
    return calls


def _manager(conn, name="某管理人"):
    return repo.create_subject(conn, kind="manager", name=name)


def _product(conn, parent, name="产品甲", **kw):
    return repo.create_subject(conn, kind="product", name=name, parent_id=parent["id"], **kw)


def _upload(ctx, sub, filename, data, role=None, **kw):
    res = ingest.add_file(ctx, filename, data, instrument_id=None,
                          dd_subject_id=sub["id"], dd_role=role, **kw)
    ingest.join_all()
    return res["item_id"]


def _gather(ctx, sub, template=None):
    return sources.gather(ctx, sub["id"], {"include_library": False} if template is None else template, today=TODAY)


def test_product_nav_drives_performance_sources(ctx, conn):
    prod = _product(conn, _manager(conn))
    _upload(ctx, prod, "净值.xlsx", _nav_xlsx(), "nav")
    g = _gather(ctx, prod)
    for cid in ("2-2", "3-3", "4-2", "4-3"):
        assert g.by_checkpoint[cid], cid
    assert g.errors == {}
    s = g.sources[g.by_checkpoint["3-3"][0] - 1]
    assert s.kind == "data" and s.fields["最大回撤"].endswith("%") and "最大回撤(%)" not in s.fields
    assert g.notes["4-1"] == "尚未上传托管估值表"
    assert g.by_checkpoint["1-1"] == []


def test_unreadable_nav_marks_performance_missing(ctx, conn):
    prod = _product(conn, _manager(conn))
    _upload(ctx, prod, "净值.xlsx", _xlsx([["名称", "数量"], ["a", 1]]), "nav")
    g = _gather(ctx, prod)
    for cid in ("2-2", "3-3", "4-1", "4-3"):
        assert g.notes[cid] == "净值表未能识别，请在尽调页选择列"
        assert g.by_checkpoint[cid] == []
    assert g.errors == {}
    # no nav at all
    prod2 = _product(conn, repo.get_subject(conn, prod["parent_id"]), "产品乙")
    assert _gather(ctx, prod2).notes["3-3"] == "尚未上传净值表"


def test_saved_columns_override_detection(ctx, conn):
    prod = _product(conn, _manager(conn))
    pts = _nav_points()
    rows = [["净值日期", "单位净值", "累计净值"]] + [
        [d.isoformat(), 1.0, round(v + 1, 4)] for d, v in pts]
    item = _upload(ctx, prod, "净值.xlsx", _xlsx(rows), "nav")
    flat = _gather(ctx, prod)  # detection uses the flat 单位净值 column
    assert float(flat.sources[flat.by_checkpoint["3-3"][0] - 1].fields["最大回撤"].rstrip("%")) == 0.0
    cols = {"item_id": item, "header_row": 0, "date": 0, "value": 2, "value_name": "累计净值"}
    prod = repo.update_subject(conn, prod["id"], nav_columns=cols)
    g = _gather(ctx, prod)
    dd = float(g.sources[g.by_checkpoint["3-3"][0] - 1].fields["最大回撤"].rstrip("%"))
    assert dd < 0
    # saved columns of another item are ignored
    prod = repo.update_subject(conn, prod["id"], nav_columns={**cols, "item_id": item + 99})
    again = _gather(ctx, prod)
    assert again.sources == flat.sources


def test_manager_without_products_marks_performance_missing(ctx, conn):
    mgr = _manager(conn)
    g = _gather(ctx, mgr)
    for cid in ("2-2", "2-3", "3-3", "4-1", "4-2", "4-3"):
        assert g.notes[cid] == "名下暂无产品，请先添加产品"
    assert "1-1" not in g.notes and g.groups == {}


def test_manager_groups_by_product(ctx, conn):
    mgr = _manager(conn)
    a, b = _product(conn, mgr, "产品甲"), _product(conn, mgr, "产品乙")
    _upload(ctx, a, "甲.xlsx", _nav_xlsx(_nav_points(0.9)), "nav")
    _upload(ctx, b, "乙.xlsx", _nav_xlsx(_nav_points(1.1)), "nav")
    g = _gather(ctx, mgr)
    grp = g.groups["3-3"]
    assert [x["name"] for x in grp] == ["产品甲", "产品乙"]
    assert all(x["sources"] for x in grp)
    assert g.by_checkpoint["3-3"] == [i for x in grp for i in x["sources"]]
    assert g.sources[grp[0]["sources"][0] - 1].title.startswith("产品甲：")
    assert "1-1" not in g.groups


def test_custody_compare_source_for_4_1(ctx, conn):
    prod = _product(conn, _manager(conn))
    pts = _nav_points()
    _upload(ctx, prod, "净值.xlsx", _nav_xlsx(pts), "nav")
    d1, d2 = pts[-1][0], pts[-2][0]
    v1, v2 = round(pts[-1][1], 4), round(pts[-2][1], 4)
    cust = _xlsx([["净值日期", "单位净值"],
                  [d2.isoformat(), v2], [d1.isoformat(), round(v1 + 0.0010, 4)],
                  ["2000-01-04", 1.0]])
    _upload(ctx, prod, "托管.xlsx", cust, "custody")
    _upload(ctx, prod, "坏.xlsx", _xlsx([["无关"], ["x"]]), "custody")
    g = _gather(ctx, prod)
    s = g.sources[g.by_checkpoint["4-1"][0] - 1]
    assert s.fields == {"核对天数": "2", "不一致天数": "1", "仅托管有数据天数": "1"}
    assert d1.isoformat() in s.text and f"{v1:.4f}" in s.text
    assert g.notes["4-1"] == "1 份托管估值表未能识别"


def test_library_hits_scoped_to_subject(ctx, conn):
    mgr = _manager(conn)
    a, b = _product(conn, mgr, "产品甲"), _product(conn, mgr, "产品乙")
    other = _manager(conn, "别的管理人")
    text = "托管行估值表与净值核对记录 风控规则与单票上限 基金经理的任职经历与历史业绩".encode()
    _upload(ctx, a, "甲资料.txt", text)
    _upload(ctx, other, "别人资料.txt", text + b" other")
    _upload(ctx, mgr, "管理人资料.txt", text + b" mgr")
    g = _gather(ctx, b, {})
    titles = [s.title for s in g.sources if s.kind == "library"]
    # product b's scope is itself + its manager: the manager's material, not a sibling's or another manager's
    assert titles and all("管理人资料" in t for t in titles)
    gm = _gather(ctx, mgr, {})
    lib = [s for s in gm.sources if s.kind == "library"]
    assert lib and all("别人资料" not in s.title for s in lib)
    assert any("甲资料" in s.title for s in lib)
    # one chunk hit by several checkpoints becomes one source
    assert len(lib) == len({s.title + s.text for s in lib})
    assert set(gm.library_refs) == {s.id for s in lib}
    assert gm.by_checkpoint["1-1"] and gm.library_error is None


def test_library_hits_for_public_by_instrument(ctx, conn, monkeypatch):
    cur = conn.execute("INSERT INTO instruments (kind, code, name) VALUES ('fund','110011','测试基金')")
    conn.commit()
    inst = cur.lastrowid
    sub = repo.create_subject(conn, kind="public", name="测试基金", instrument_id=inst)
    monkeypatch.setattr(public, "gather_public", lambda *a, **k: public.Facts())
    res = ingest.add_file(ctx, "年报.txt", "基金经理的任职经历与历史业绩 年报".encode(), instrument_id=inst)
    ingest.join_all()
    ingest.add_file(ctx, "别的.txt", "基金经理的任职经历与历史业绩 别的".encode(), instrument_id=None)
    ingest.join_all()
    g = sources.gather(ctx, sub["id"], {}, today=TODAY)
    lib = [s for s in g.sources if s.kind == "library"]
    assert lib and all("年报" in s.title for s in lib)
    assert g.library_refs[lib[0].id]["item_id"] == res["item_id"]


def test_library_failure_is_recorded_not_raised(ctx, conn, monkeypatch):
    prod = _product(conn, _manager(conn))
    _upload(ctx, prod, "净值.xlsx", _nav_xlsx(), "nav")

    def boom(*a, **k):
        raise embed.ModelMissing("向量模型文件缺失")

    monkeypatch.setattr(sources.search, "search_ctx", boom)
    g = _gather(ctx, prod, {})
    assert g.library_error == "资料库检索不可用"
    assert g.by_checkpoint["3-3"]  # data sources survive
    assert all(s.kind == "data" for s in g.sources)


def test_failed_index_marks_dependent_checkpoints(ctx, conn, monkeypatch):
    prod = _product(conn, _manager(conn))
    _upload(ctx, prod, "净值.xlsx", _nav_xlsx(), "nav")
    real = public.index_series
    monkeypatch.setattr(public, "index_series",
                        lambda c, s: (None, "boom") if s == "sz399370" else real(c, s))
    g = _gather(ctx, prod)
    assert g.errors == {"2-2": ["指数行情"], "4-2": ["指数行情"]}
    assert g.by_checkpoint["3-3"] and not g.by_checkpoint["2-2"]


def test_sources_numbered_from_one(ctx, conn):
    mgr = _manager(conn)
    prod = _product(conn, mgr)
    _upload(ctx, prod, "净值.xlsx", _nav_xlsx(), "nav")
    _upload(ctx, prod, "资料.txt", "风控规则 托管行估值表 基金经理任职经历 净值核对".encode())
    g = _gather(ctx, prod, {})
    kinds = {s.kind for s in g.sources}
    assert kinds == {"data", "library"}
    assert [s.id for s in g.sources] == list(range(1, len(g.sources) + 1))
    assert g.sources and all(i in {s.id for s in g.sources}
                             for ids in g.by_checkpoint.values() for i in ids)


def test_manager_notes_name_every_product_lacking_data(ctx, conn):
    mgr = _manager(conn)
    a, b, c = (_product(conn, mgr, n) for n in ("产品甲", "产品乙", "产品丙"))
    _upload(ctx, a, "甲.xlsx", _nav_xlsx(), "nav")
    _upload(ctx, c, "丙.xlsx", _xlsx([["名称", "数量"], ["a", 1]]), "nav")
    g = _gather(ctx, mgr)
    assert [x["name"] for x in g.groups["3-3"]] == ["产品甲"]
    note = g.notes["3-3"]
    assert "产品乙：尚未上传净值表" in note and "产品丙：净值表未能识别，请在尽调页选择列" in note
    assert "产品甲：" not in note.replace("产品甲：尚未上传托管估值表", "")
    assert "产品甲：尚未上传托管估值表" in g.notes["4-1"]


def test_single_point_nav_is_unreadable(ctx, conn):
    prod = _product(conn, _manager(conn))
    _upload(ctx, prod, "净值.xlsx", _nav_xlsx(_nav_points()[:1]), "nav")
    g = _gather(ctx, prod)
    assert g.notes["3-3"] == "净值表未能识别，请在尽调页选择列"
    assert g.by_checkpoint["3-3"] == [] and g.errors == {}


def test_nav_and_custody_files_are_not_library_sources(ctx, conn):
    prod = _product(conn, _manager(conn))
    text = "托管行估值表与净值核对记录 风控规则与单票上限 基金经理的任职经历与历史业绩".encode()
    _upload(ctx, prod, "产品资料.txt", text)
    _upload(ctx, prod, "净值.txt", text + b" nav", "nav")
    _upload(ctx, prod, "托管.txt", text + b" custody", "custody")
    g = _gather(ctx, prod, {})
    titles = [s.title for s in g.sources if s.kind == "library"]
    assert titles and any("产品资料" in t for t in titles)
    assert not any("净值" in t or "托管" in t for t in titles)


def test_percent_unit_moves_from_key_into_value():
    # Real trial 2026-11-15: "占比(%)": "42.62" was filled back as a bare "42.62".
    out = sources.units_into_values({"占比(%)": "42.62", "回撤（%）": "-49.97", "样本周数": "154",
                                     "说明(%)": "无", "已有(%)": "5.1%"})
    assert out == {"占比": "42.62%", "回撤": "-49.97%", "样本周数": "154", "说明(%)": "无", "已有": "5.1%"}
