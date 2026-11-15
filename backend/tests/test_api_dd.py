"""Due-diligence HTTP API (no network, no real key, no real model)."""

import hashlib

import pytest

from panel import secrets, settings_store
from panel.dd import repo, service
from panel.library import repo as lib
from panel.workspaces import workspace_dir

CSV = "日期,单位净值\n2026-01-02,1.00\n2026-01-03,1.01\n2026-01-04,1.02\n".encode("utf-8")


def _inst(ctx, kind="fund", code="000001", name="某某基金"):
    ctx.ensure_connection()
    with ctx.lock:
        cur = ctx.conn.execute(
            "INSERT INTO instruments (kind, code, name) VALUES (?,?,?)", (kind, code, name))
        ctx.conn.commit()
        return cur.lastrowid


def _manager(client, name="某管理人"):
    r = client.post("/api/dd/subjects", json={"kind": "manager", "name": name})
    assert r.status_code == 200, r.text
    return r.json()


def _product(client, parent_id, name="某产品"):
    r = client.post("/api/dd/subjects", json={"kind": "product", "name": name, "parent_id": parent_id})
    assert r.status_code == 200, r.text
    return r.json()


def _nav_item(ctx, sid, data=CSV, role="nav"):
    sha = hashlib.sha256(data).hexdigest()
    path = lib.raw_path(workspace_dir(ctx.data_root, ctx.workspace_id), sha, "csv")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    with ctx.lock:
        iid, _ = lib.upsert_item(
            ctx.conn, kind="other", title="净值表", origin="upload", origin_ref=sha + role,
            sha256=sha, ext="csv", status="ready", dd_subject_id=sid, dd_role=role)
    return iid


def _done_report(ctx, sid, status="done"):
    record = {"status": status, "created_at": "2026-11-15 10:00:00", "model": "deepseek-flash",
              "template": {}, "sources": [], "error": None,
              "content": {"summary": {"text": "摘要。", "checks": []}, "parts": []}}
    with ctx.lock:
        return repo.insert_report(ctx.conn, sid, record)


def test_requires_token(client_no_token):
    for method, path in [("get", "/api/dd/subjects"), ("post", "/api/dd/subjects"),
                         ("get", "/api/dd/subjects/1"), ("delete", "/api/dd/subjects/1"),
                         ("get", "/api/dd/subjects/1/estimate"), ("get", "/api/dd/reports/1"),
                         ("get", "/api/dd/subjects/1/nav-preview"), ("get", "/api/dd/subjects/1/status"),
                         ("patch", "/api/dd/subjects/1"), ("post", "/api/dd/subjects/1/generate"),
                         ("put", "/api/dd/subjects/1/nav-columns"), ("post", "/api/dd/reports/1/export")]:
        assert getattr(client_no_token, method)(path).status_code == 401


def test_create_public_subject_from_fund_instrument(client, ctx):
    iid = _inst(ctx)
    r = client.post("/api/dd/subjects", json={"kind": "public", "instrument_id": iid, "name": "忽略"})
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "public" and body["name"] == "某某基金" and body["instrument_id"] == iid
    listed = client.get("/api/dd/subjects").json()
    assert [s["id"] for s in listed] == [body["id"]] and "last_report_at" in listed[0]


def test_create_public_subject_rejects_stock(client, ctx):
    iid = _inst(ctx, kind="stock", code="600519", name="贵州茅台")
    r = client.post("/api/dd/subjects", json={"kind": "public", "instrument_id": iid})
    assert r.status_code == 422
    assert client.get("/api/dd/subjects").json() == []


def test_create_product_under_manager(client):
    m = _manager(client)
    p = _product(client, m["id"])
    assert p["parent_id"] == m["id"] and p["kind"] == "product"
    bad = client.post("/api/dd/subjects", json={"kind": "product", "name": "孤儿"})
    assert bad.status_code == 422
    blank = client.post("/api/dd/subjects", json={"kind": "manager", "name": "  "})
    assert blank.status_code == 422 and blank.json()["field"] == "name"


def test_bad_benchmark_422(client):
    r = client.post("/api/dd/subjects", json={"kind": "manager", "name": "甲", "benchmark": "不存在"})
    assert r.status_code == 422 and r.json()["field"] == "benchmark"
    m = _manager(client)
    r = client.patch(f"/api/dd/subjects/{m['id']}", json={"benchmark": "不存在"})
    assert r.status_code == 422 and r.json()["field"] == "benchmark"
    ok = client.patch(f"/api/dd/subjects/{m['id']}", json={"benchmark": "沪深300", "note": "备注"})
    assert ok.status_code == 200 and ok.json()["benchmark"] == "沪深300" and ok.json()["note"] == "备注"
    assert client.patch("/api/dd/subjects/999", json={"note": "x"}).status_code == 404


def test_delete_manager_with_products_409(client):
    m = _manager(client)
    p = _product(client, m["id"])
    r = client.delete(f"/api/dd/subjects/{m['id']}")
    assert r.status_code == 409 and r.json()["message"] == "请先删除或移走名下的产品"
    assert client.delete(f"/api/dd/subjects/{p['id']}").status_code == 200
    assert client.delete(f"/api/dd/subjects/{m['id']}").status_code == 200
    assert client.get(f"/api/dd/subjects/{m['id']}").status_code == 404


def test_subject_detail_lists_materials_and_versions(client, ctx):
    iid = _inst(ctx)
    sid = client.post("/api/dd/subjects", json={"kind": "public", "instrument_id": iid}).json()["id"]
    with ctx.lock:
        a, _ = lib.upsert_item(ctx.conn, kind="other", title="按标的", origin="u", origin_ref="a",
                               instrument_id=iid, status="ready")
        b, _ = lib.upsert_item(ctx.conn, kind="other", title="按对象", origin="u", origin_ref="b",
                               dd_subject_id=sid, status="ready")
        both, _ = lib.upsert_item(ctx.conn, kind="other", title="两者", origin="u", origin_ref="c",
                                  instrument_id=iid, dd_subject_id=sid, status="ready")
    r1, r2 = _done_report(ctx, sid), _done_report(ctx, sid, status="error")
    d = client.get(f"/api/dd/subjects/{sid}").json()
    assert d["subject"]["id"] == sid and d["children"] == []
    ids = [m["id"] for m in d["materials"]]
    assert sorted(ids) == sorted([a, b, both]) and len(ids) == 3
    assert [r["id"] for r in d["reports"]] == [r2, r1]
    assert d["status"]["state"] == "error"
    full = client.get(f"/api/dd/reports/{r1}").json()
    assert full["subject_id"] == sid and full["status"] == "done"
    r = client.get("/api/dd/reports/999")
    assert r.status_code == 404 and r.json()["message"] == "尽调报告不存在"


def _set_cap(ctx, cap):
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"llm.daily_token_cap": cap})


def test_generate_needs_confirm_409(client, ctx, monkeypatch):
    monkeypatch.setattr(secrets, "get_api_key", lambda ws: "sk-test")
    sid = _manager(client)["id"]
    _set_cap(ctx, 200000)
    est = client.get(f"/api/dd/subjects/{sid}/estimate").json()
    assert est["confirm"] is True
    r = client.post(f"/api/dd/subjects/{sid}/generate", json={"confirmed": False})
    assert r.status_code == 409 and r.json()["field"] == "confirmed"
    assert r.json()["message"] == "本次预计用量超过每日上限的一半，请确认"
    with ctx.lock:
        assert repo.list_reports(ctx.conn, sid) == []


def test_generate_without_key_409(client, monkeypatch):
    monkeypatch.setattr(secrets, "get_api_key", lambda ws: None)
    sid = _manager(client)["id"]
    r = client.post(f"/api/dd/subjects/{sid}/generate", json={"confirmed": True})
    assert r.status_code == 409 and "API Key" in r.json()["message"]
    assert client.post("/api/dd/subjects/999/generate", json={"confirmed": True}).status_code == 404


def test_generate_running_409(client, monkeypatch):
    monkeypatch.setattr(secrets, "get_api_key", lambda ws: "sk-test")
    sid = _manager(client)["id"]
    monkeypatch.setattr(service, "generate_in_background", lambda ctx, s, *, confirmed: None)
    r = client.post(f"/api/dd/subjects/{sid}/generate", json={"confirmed": True})
    assert r.status_code == 409 and r.json()["message"] == "正在生成"
    monkeypatch.setattr(service, "generate_in_background", lambda ctx, s, *, confirmed: 7)
    assert client.post(f"/api/dd/subjects/{sid}/generate", json={}).json() == {"report_id": 7}


def test_nav_preview_and_save_columns(client, ctx):
    m = _manager(client)
    sid = _product(client, m["id"])["id"]
    r = client.get(f"/api/dd/subjects/{sid}/nav-preview")
    assert r.status_code == 404 and r.json()["message"] == "尚未上传净值表"
    item = _nav_item(ctx, sid)
    p = client.get(f"/api/dd/subjects/{sid}/nav-preview").json()
    assert p["item_id"] == item and len(p["rows"]) == 4 and p["saved"] is None
    assert p["detected"] == {"header_row": 0, "date": 0, "value": 1, "value_name": "单位净值"}
    body = {"item_id": item, "header_row": 0, "date": 0, "value": 1}
    assert client.put(f"/api/dd/subjects/{sid}/nav-columns", json=body).status_code == 200
    saved = client.get(f"/api/dd/subjects/{sid}/nav-preview").json()["saved"]
    assert saved == body
    assert client.put(f"/api/dd/subjects/{sid}/nav-columns", json={**body, "value": 5}).status_code == 422
    assert client.put(f"/api/dd/subjects/{sid}/nav-columns", json={**body, "header_row": 99}).status_code == 422
    assert client.put(f"/api/dd/subjects/{sid}/nav-columns", json={**body, "item_id": 999}).status_code == 404
    other = _nav_item(ctx, sid, data=CSV + b"2026-01-05,1.03\n")
    assert client.get(f"/api/dd/subjects/{sid}/nav-preview").json()["saved"] is None
    assert other != item


def test_export_report_docx(client, ctx, tmp_path):
    sid = _manager(client)["id"]
    rid = _done_report(ctx, sid)
    dest = tmp_path / "报告.docx"
    r = client.post(f"/api/dd/reports/{rid}/export", json={"format": "docx", "dest": str(dest)})
    assert r.status_code == 200, r.text
    assert dest.read_bytes()[:2] == b"PK"
    again = client.post(f"/api/dd/reports/{rid}/export", json={"format": "docx", "dest": str(dest)})
    assert again.status_code == 409
    ok = client.post(f"/api/dd/reports/{rid}/export",
                     json={"format": "docx", "dest": str(dest), "overwrite": True})
    assert ok.status_code == 200
    bad = client.post(f"/api/dd/reports/{rid}/export", json={"format": "docx", "dest": str(tmp_path / "a.pdf")})
    assert bad.status_code == 422
    net = client.post(f"/api/dd/reports/{rid}/export", json={"format": "docx", "dest": "\\\\srv\\x\\a.docx"})
    assert net.status_code == 422
    assert client.post("/api/dd/reports/999/export",
                       json={"format": "docx", "dest": str(tmp_path / "b.docx")}).status_code == 404


def test_export_running_report_409(client, ctx, tmp_path):
    sid = _manager(client)["id"]
    rid = _done_report(ctx, sid, status="running")
    dest = tmp_path / "x.docx"
    r = client.post(f"/api/dd/reports/{rid}/export", json={"format": "docx", "dest": str(dest)})
    assert r.status_code == 409 and not dest.exists()


def test_nav_columns_workspace_switch_409(client, ctx, monkeypatch):
    from panel.api import dd as dd_api
    sid = _product(client, _manager(client)["id"])["id"]
    item = _nav_item(ctx, sid)
    real = dd_api._read_nav

    def switching(c, it, ws):
        rows = real(c, it, ws)
        c.workspace_id = "other"
        return rows

    monkeypatch.setattr(dd_api, "_read_nav", switching)
    r = client.put(f"/api/dd/subjects/{sid}/nav-columns",
                   json={"item_id": item, "header_row": 0, "date": 0, "value": 1})
    ctx.workspace_id = "personal"
    assert r.status_code == 409 and r.json()["message"] == "工作空间已切换，请重试"
    with ctx.lock:
        assert repo.get_subject(ctx.conn, sid)["nav_columns"] is None


def test_nav_columns_rejects_foreign_or_non_nav_item(client, ctx):
    m = _manager(client)
    a = _product(client, m["id"], "甲")["id"]
    b = _product(client, m["id"], "乙")["id"]
    other = _nav_item(ctx, b)
    custody = _nav_item(ctx, a, data=CSV + b"x,1\n", role="custody")
    body = {"header_row": 0, "date": 0, "value": 1}
    for iid in (other, custody):
        r = client.put(f"/api/dd/subjects/{a}/nav-columns", json={"item_id": iid, **body})
        assert r.status_code == 404


def test_nav_preview_unreadable_422(client, ctx):
    sid = _product(client, _manager(client)["id"])["id"]
    item = _nav_item(ctx, sid)
    with ctx.lock:
        sha = lib.get_item(ctx.conn, item)["sha256"]
    lib.raw_path(workspace_dir(ctx.data_root, ctx.workspace_id), sha, "csv").unlink()
    r = client.get(f"/api/dd/subjects/{sid}/nav-preview")
    assert r.status_code == 422 and r.json()["message"] == "净值表未能识别"


def test_nav_preview_hides_detection_with_too_few_points(client, ctx):
    sid = _product(client, _manager(client)["id"])["id"]
    data = "日期,单位净值\n2026-01-02,1.00\n合计,x\n".encode("utf-8")
    _nav_item(ctx, sid, data=data)
    p = client.get(f"/api/dd/subjects/{sid}/nav-preview").json()
    assert p["detected"] is None and len(p["rows"]) == 3


def test_nav_preview_detects_yuan_header(client, ctx):
    sid = _product(client, _manager(client)["id"])["id"]
    data = "成立日期,净值日期,单位净值(元)\n2020-05-06,2026-01-02,1.00\n2020-05-06,2026-01-03,1.01\n".encode()
    _nav_item(ctx, sid, data=data)
    p = client.get(f"/api/dd/subjects/{sid}/nav-preview").json()
    assert p["detected"] == {"header_row": 0, "date": 1, "value": 2, "value_name": "单位净值"}


def test_read_nav_uses_workspace_read_under_lock(client, ctx, monkeypatch):
    from panel.api import dd as dd_api
    sid = _product(client, _manager(client)["id"])["id"]
    _nav_item(ctx, sid)
    seen = []
    real = dd_api._read_nav

    def spy(c, it, ws):
        seen.append(ws)
        return real(c, it, ws)

    monkeypatch.setattr(dd_api, "_read_nav", spy)
    assert client.get(f"/api/dd/subjects/{sid}/nav-preview").status_code == 200
    assert seen == [ctx.workspace_id]


def test_export_failed_write_leaves_no_partial_file(client, ctx, monkeypatch):
    from panel.library import export as export_mod
    sid = _manager(client)["id"]
    rid = _done_report(ctx, sid)
    dest = ctx.data_root / "dd.docx"

    def boom(src, dst):
        raise OSError(13, "拒绝访问")

    monkeypatch.setattr(export_mod.os, "replace", boom)
    r = client.post(f"/api/dd/reports/{rid}/export", json={"format": "docx", "dest": str(dest)})
    assert r.status_code == 422 and r.json()["field"] == "dest"
    assert list(ctx.data_root.glob("dd.docx*")) == []
