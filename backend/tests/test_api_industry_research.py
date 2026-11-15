"""Industry research HTTP API (no network, no real key, no real model)."""

import pytest

from panel import secrets, settings_store
from panel.api import industry_research as api
from panel.data.source import DataUnavailable
from panel.industry_research import repo, resolve, service
from panel.library import repo as lib

NAMES = ["半导体", "电子/半导体", "白酒"]


def _inst(ctx, kind="stock", code="600519", name="贵州茅台"):
    ctx.ensure_connection()
    with ctx.lock:
        cur = ctx.conn.execute(
            "INSERT INTO instruments (kind, code, name) VALUES (?,?,?)", (kind, code, name))
        ctx.conn.commit()
        return cur.lastrowid


def _report(ctx, kind, target, status="done"):
    record = {"status": status, "created_at": "2026-11-15 10:00:00", "model": "deepseek-flash",
              "template": {}, "sources": [], "error": None,
              "content": {"summary": {"text": "摘要。", "checks": []}, "parts": []}}
    ctx.ensure_connection()
    with ctx.lock:
        return repo.insert_report(ctx.conn, kind, target, record)


@pytest.fixture
def names(monkeypatch):
    monkeypatch.setattr(api.industry_service, "industry_names", lambda ctx: list(NAMES))


def test_requires_token(client_no_token):
    for method, path in [
        ("get", "/api/industry-research/detail"), ("get", "/api/industry-research/estimate"),
        ("post", "/api/industry-research/generate"), ("get", "/api/industry-research/status"),
        ("get", "/api/industry-research/reports/1"),
        ("post", "/api/industry-research/reports/1/export"),
        ("get", "/api/industry-research/stock-industry"),
        ("put", "/api/industry-research/stock-industry"),
        ("get", "/api/industry-research/fund-industries"),
        ("get", "/api/industry-research/industry-stocks"),
    ]:
        assert getattr(client_no_token, method)(path).status_code == 401, path


def test_bad_kind_422(client, ctx):
    for path in ("detail", "estimate", "status"):
        r = client.get(f"/api/industry-research/{path}", params={"kind": "bond", "target": "x"})
        assert r.status_code == 422, path
    r = client.post("/api/industry-research/generate", json={"kind": "bond", "target": "x"})
    assert r.status_code == 422
    # stock / fund targets must be instruments of that kind
    fund = _inst(ctx, kind="fund", code="000001", name="某基金")
    r = client.get("/api/industry-research/detail", params={"kind": "stock", "target": str(fund)})
    assert r.status_code == 422 and r.json()["message"] == "标的不存在"
    r = client.get("/api/industry-research/detail", params={"kind": "fund", "target": "abc"})
    assert r.status_code == 422


def test_detail_counts_library_items_for_industry(client, ctx):
    with ctx.lock:
        ctx.ensure_connection()
        for i, (st, role) in enumerate([("indexed", None), ("indexed", None),
                                        ("ready", None), ("indexed", "nav")]):
            lib.upsert_item(ctx.conn, kind="other", title=f"t{i}", origin="u", origin_ref=f"r{i}",
                            industry="半导体", status=st, dd_role=role)
        lib.upsert_item(ctx.conn, kind="other", title="别的", origin="u", origin_ref="x",
                        industry="白酒", status="indexed")
    rid = _report(ctx, "industry", "半导体")
    d = client.get("/api/industry-research/detail",
                   params={"kind": "industry", "target": "半导体"}).json()
    assert d["subject"] == {"kind": "industry", "name": "半导体", "target": "半导体"}
    assert d["library"] == {"items": 3, "ready": 2}
    assert [r["id"] for r in d["reports"]] == [rid]
    assert d["status"]["state"] == "done"
    # stock: uses the remembered industry; null without one
    iid = _inst(ctx)
    s = client.get("/api/industry-research/detail",
                   params={"kind": "stock", "target": str(iid)}).json()
    assert s["library"] is None and s["subject"]["name"] == "贵州茅台"
    with ctx.lock:
        repo.set_stock_industry(ctx.conn, "600519", "半导体", "user")
    s = client.get("/api/industry-research/detail",
                   params={"kind": "stock", "target": str(iid)}).json()
    assert s["library"] == {"items": 3, "ready": 2}


def test_generate_needs_confirm_409(client, ctx, monkeypatch):
    monkeypatch.setattr(secrets, "get_api_key", lambda ws: "sk-test")
    ctx.ensure_connection()
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"llm.daily_token_cap": 150000})
    r = client.post("/api/industry-research/generate",
                    json={"kind": "industry", "target": "半导体", "confirmed": False})
    assert r.status_code == 409
    body = r.json()
    assert body["field"] == "confirmed" and body["estimate"]["needs_confirm"] is True
    with ctx.lock:
        assert repo.list_reports(ctx.conn, "industry", "半导体") == []


def test_generate_without_key_409(client, monkeypatch):
    monkeypatch.setattr(secrets, "get_api_key", lambda ws: None)
    r = client.post("/api/industry-research/generate",
                    json={"kind": "industry", "target": "半导体", "confirmed": True})
    assert r.status_code == 409 and "API Key" in r.json()["message"]


def test_generate_stock_without_industry_409(client, ctx, monkeypatch):
    monkeypatch.setattr(secrets, "get_api_key", lambda ws: "sk-test")
    iid = _inst(ctx)
    called = []
    monkeypatch.setattr(service, "generate_in_background",
                        lambda *a, **k: called.append(1) or 5)
    r = client.post("/api/industry-research/generate",
                    json={"kind": "stock", "target": str(iid), "confirmed": True})
    assert r.status_code == 409 and r.json()["message"] == "请先选择所属行业"
    assert called == []
    with ctx.lock:
        repo.set_stock_industry(ctx.conn, "600519", "白酒", "user")
    r = client.post("/api/industry-research/generate",
                    json={"kind": "stock", "target": str(iid), "confirmed": True})
    assert r.status_code == 200 and r.json() == {"report_id": 5}


def test_generate_running_409(client, monkeypatch):
    monkeypatch.setattr(service, "generate_in_background", lambda *a, **k: None)
    r = client.post("/api/industry-research/generate",
                    json={"kind": "industry", "target": "半导体", "confirmed": True})
    assert r.status_code == 409 and r.json()["message"] == "正在生成中"
    monkeypatch.setattr(service, "generate_in_background", lambda *a, **k: 7)
    assert client.post("/api/industry-research/generate",
                       json={"kind": "industry", "target": "半导体"}).json() == {"report_id": 7}


def test_stock_industry_put_and_get(client, ctx, names, monkeypatch):
    iid = _inst(ctx)
    real = resolve.stock_industry
    unmatched = {"industry": None, "origin": None, "source_name": None, "candidates": NAMES}
    monkeypatch.setattr(resolve, "stock_industry", lambda c, code, *, names: unmatched)
    g = client.get("/api/industry-research/stock-industry", params={"instrument_id": iid})
    assert g.status_code == 200 and g.json()["names"] == NAMES and g.json()["industry"] is None
    monkeypatch.setattr(resolve, "stock_industry", real)  # remembered answers need no network
    bad = client.put("/api/industry-research/stock-industry",
                     json={"instrument_id": iid, "industry": "不存在"})
    assert bad.status_code == 422
    ok = client.put("/api/industry-research/stock-industry",
                    json={"instrument_id": iid, "industry": "白酒"})
    assert ok.status_code == 200 and ok.json()["origin"] == "user"
    g = client.get("/api/industry-research/stock-industry", params={"instrument_id": iid}).json()
    assert g["industry"] == "白酒" and g["origin"] == "user" and g["names"] == NAMES
    stocks = client.get("/api/industry-research/industry-stocks", params={"industry": "白酒"}).json()
    assert [s["code"] for s in stocks] == ["600519"]
    fund = _inst(ctx, kind="fund", code="000001", name="某基金")
    assert client.get("/api/industry-research/stock-industry",
                      params={"instrument_id": fund}).status_code == 422


def test_stock_industry_names_unavailable_is_error_block(client, ctx, monkeypatch):
    def boom(c):
        raise DataUnavailable("同花顺行业", "数据源不可用")

    monkeypatch.setattr(api.industry_service, "industry_names", boom)
    iid = _inst(ctx)
    r = client.get("/api/industry-research/stock-industry", params={"instrument_id": iid})
    assert r.status_code == 200 and r.json()["status"] == "error"
    assert r.json()["error"] == "数据源不可用"


def test_stock_industry_remembered_survives_names_failure(client, ctx, monkeypatch):
    def boom(c):
        raise DataUnavailable("同花顺行业", "数据源不可用")

    monkeypatch.setattr(api.industry_service, "industry_names", boom)
    iid = _inst(ctx)
    with ctx.lock:
        repo.set_stock_industry(ctx.conn, "600519", "白酒", "user")
    r = client.get("/api/industry-research/stock-industry", params={"instrument_id": iid})
    assert r.status_code == 200
    body = r.json()
    assert body["industry"] == "白酒" and body["origin"] == "user"
    assert body["names"] == [] and body["names_error"] == "数据源不可用"
    assert "status" not in body


def test_industry_name_with_slash(client):
    d = client.get("/api/industry-research/detail",
                   params={"kind": "industry", "target": "电子/半导体"})
    assert d.status_code == 200 and d.json()["subject"]["target"] == "电子/半导体"
    s = client.get("/api/industry-research/industry-stocks", params={"industry": "电子/半导体"})
    assert s.status_code == 200 and s.json() == []


def test_export_report_docx(client, ctx, tmp_path):
    rid = _report(ctx, "industry", "半导体")
    dest = tmp_path / "报告.docx"
    r = client.post(f"/api/industry-research/reports/{rid}/export",
                    json={"format": "docx", "dest": str(dest)})
    assert r.status_code == 200, r.text
    assert dest.read_bytes()[:2] == b"PK"
    again = client.post(f"/api/industry-research/reports/{rid}/export",
                        json={"format": "docx", "dest": str(dest)})
    assert again.status_code == 409
    running = _report(ctx, "industry", "白酒", status="running")
    r = client.post(f"/api/industry-research/reports/{running}/export",
                    json={"format": "docx", "dest": str(tmp_path / "x.docx")})
    assert r.status_code == 409
    r = client.post("/api/industry-research/reports/999/export",
                    json={"format": "docx", "dest": str(tmp_path / "y.docx")})
    assert r.status_code == 404 and r.json()["message"] == "行业研究报告不存在"
    got = client.get(f"/api/industry-research/reports/{rid}").json()
    assert got["target_kind"] == "industry" and got["status"] == "done"
    assert client.get("/api/industry-research/reports/999").status_code == 404


def test_fund_industries_error_block(client, ctx, names, monkeypatch):
    fund = _inst(ctx, kind="fund", code="000001", name="某基金")

    def boom(c, code, *, names, today):
        raise DataUnavailable("基金持仓", "接口超时")

    monkeypatch.setattr(resolve, "fund_industries", boom)
    r = client.get("/api/industry-research/fund-industries", params={"instrument_id": fund})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "error" and body["error"] == "接口超时" and body["data"] is None
    monkeypatch.setattr(resolve, "fund_industries",
                        lambda c, code, *, names, today: {"as_of": "2026Q3", "industries": [],
                                                          "unmatched": []})
    ok = client.get("/api/industry-research/fund-industries", params={"instrument_id": fund}).json()
    assert ok["status"] == "ok" and ok["data"]["as_of"] == "2026Q3" and ok["fetched_at"]
