import io

from panel.data import web_fetch
from panel.library import check, ingest
from panel.library import repo as lib
from panel.workspaces import workspace_dir

TEXT = "营业收入同比增长百分之十二。\n\n公司净利润保持稳定增长。".encode("utf-8")


def _upload(client, name="年报.txt", data=TEXT, **form):
    return client.post("/api/library/files", files={"file": (name, io.BytesIO(data))}, data=form)


def _added(client, ctx, name="年报.txt", data=TEXT, **form):
    r = _upload(client, name, data, **form)
    assert r.status_code == 200, r.text
    ingest.join_all()
    return r.json()["item_id"]


def _inst(ctx):
    with ctx.lock:
        cur = ctx.conn.execute(
            "INSERT INTO instruments (kind, code, name) VALUES ('stock','600519','贵州茅台')")
        ctx.conn.commit()
        return cur.lastrowid


def test_requires_token(client_no_token):
    for method, path in [("get", "/api/library/items"), ("get", "/api/library/search?q=a"),
                         ("get", "/api/library/status"), ("post", "/api/library/sync"),
                         ("get", "/api/library/items/1/original")]:
        assert getattr(client_no_token, method)(path).status_code == 401


def test_upload_and_duplicate(client, ctx):
    iid = _inst(ctx)
    r = _upload(client, instrument_id=str(iid), industry="白酒")
    assert r.status_code == 200 and r.json()["duplicate"] is False
    ingest.join_all()
    again = _upload(client)
    assert again.json() == {"item_id": r.json()["item_id"], "duplicate": True}
    d = client.get(f"/api/library/items/{r.json()['item_id']}").json()
    assert d["instrument_id"] == iid and d["industry"] == "白酒"


def test_upload_unknown_type_422(client):
    r = _upload(client, "a.exe", b"MZ\x00\x00binary")
    assert r.status_code == 422 and r.json()["message"] == "不支持的文件类型"
    assert client.get("/api/library/items").json()["items"] == []


def test_upload_too_large_422(client, monkeypatch):
    monkeypatch.setattr(ingest, "MAX_FILE_BYTES", 10)
    r = _upload(client, data=b"x" * 11)
    assert r.status_code == 422 and "50 MB" in r.json()["message"]


def test_upload_unknown_instrument_404(client):
    assert _upload(client, instrument_id="999").status_code == 404


def test_items_list_filters_and_detail(client, ctx):
    iid = _inst(ctx)
    a = _added(client, ctx, instrument_id=str(iid))
    b = _added(client, ctx, "别的.txt", "完全不同的内容，用于测试。".encode("utf-8"))
    items = client.get("/api/library/items").json()["items"]
    assert {i["id"] for i in items} == {a, b}
    r = client.get("/api/library/items", params={"instrument_id": iid}).json()["items"]
    assert [i["id"] for i in r] == [a]
    r = client.get("/api/library/items", params={"q": "别的"}).json()["items"]
    assert [i["id"] for i in r] == [b]
    assert client.get("/api/library/items", params={"kind": "news"}).json()["items"] == []
    d = client.get(f"/api/library/items/{a}").json()
    assert d["status"] == "indexed" and d["chunk_count"] >= 1 and d["fact_count"] == 0
    assert d["processing"] is False and d["error"] is None
    assert client.get("/api/library/items/9999").status_code == 404


def test_delete_item(client, ctx):
    a = _added(client, ctx)
    assert client.delete(f"/api/library/items/{a}").json() == {"ok": True}
    assert client.get(f"/api/library/items/{a}").status_code == 404
    assert client.delete(f"/api/library/items/{a}").status_code == 404


def test_retry_item(client, ctx):
    a = _added(client, ctx)
    with ctx.lock:
        lib.set_status(ctx.conn, a, "failed", "x")
    r = client.post(f"/api/library/items/{a}/retry")
    assert r.status_code == 200 and r.json()["status"] == "pending"
    ingest.join_all()
    assert client.get(f"/api/library/items/{a}").json()["status"] == "indexed"
    assert client.post("/api/library/items/9999/retry").status_code == 404


def test_original_raw_and_pdf_type(client, ctx):
    a = _added(client, ctx)
    r = client.get(f"/api/library/items/{a}/original")
    assert r.status_code == 200 and r.content == TEXT
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-type"].startswith("text/plain")
    with ctx.lock:
        sha = lib.get_item(ctx.conn, a)["sha256"]
        ctx.conn.execute("UPDATE library_items SET ext='pdf' WHERE id=?", (a,))
        ctx.conn.commit()
    p = lib.raw_path(workspace_dir(ctx.data_root, "personal"), sha, "pdf")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"%PDF-1.4 x")
    r = client.get(f"/api/library/items/{a}/original")
    assert r.headers["content-type"] == "application/pdf" and r.content == b"%PDF-1.4 x"


def test_original_html_is_sandboxed(client, ctx):
    html = "<html><title>T</title><body><script>alert(1)</script>正文内容很长很长</body></html>"
    a = _added(client, ctx, "page.html", html.encode("utf-8"))
    r = client.get(f"/api/library/items/{a}/original")
    assert r.status_code == 200 and r.content == html.encode("utf-8")
    assert r.headers["content-security-policy"] == "sandbox"
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["x-content-type-options"] == "nosniff"


def test_original_missing_file_404(client, ctx):
    a = _added(client, ctx)
    with ctx.lock:
        sha = lib.get_item(ctx.conn, a)["sha256"]
    lib.raw_path(workspace_dir(ctx.data_root, "personal"), sha, "txt").unlink()
    assert client.get(f"/api/library/items/{a}/original").status_code == 404


def test_original_document_attachment(client, ctx):
    iid = _inst(ctx)
    up = client.post(f"/api/instruments/{iid}/files", files={"file": ("附件.txt", TEXT)})
    assert up.status_code == 200
    client.post("/api/library/sync")
    ingest.join_all()
    items = client.get("/api/library/items", params={"instrument_id": iid}).json()["items"]
    doc = [i for i in items if i["origin"] == "document"][0]
    r = client.get(f"/api/library/items/{doc['id']}/original")
    assert r.status_code == 200 and r.content == TEXT


def test_original_redirects_for_dataset_and_note(client, ctx):
    iid = _inst(ctx)
    with ctx.lock:
        n, _ = lib.upsert_item(ctx.conn, kind="news", title="新闻", instrument_id=iid,
                               origin="dataset", origin_ref="stock:600519:news:abc")
        a, _ = lib.upsert_item(ctx.conn, kind="notice", title="公告", instrument_id=iid,
                               origin="dataset", origin_ref="stock:600519:notices:def")
        t, _ = lib.upsert_item(ctx.conn, kind="note", title="笔记", instrument_id=iid,
                               origin="note", origin_ref=str(iid))
    for item, tab in ((n, "news"), (a, "notices"), (t, "notes")):
        r = client.get(f"/api/library/items/{item}/original")
        assert r.status_code == 200
        assert r.json() == {"redirect": {"module": "archive", "instrument_id": iid, "tab": tab}}


def test_url_endpoint(client, ctx, monkeypatch):
    html = "<html><title>示例页</title><body>正文</body></html>"
    monkeypatch.setattr(web_fetch, "fetch_page", lambda url, s: {
        "final_url": url, "html": html, "body": html.encode("utf-8")})
    r = client.post("/api/library/url", json={"url": "https://example.com/a"})
    assert r.status_code == 200 and r.json()["duplicate"] is False
    ingest.join_all()
    d = client.get(f"/api/library/items/{r.json()['item_id']}").json()
    assert d["kind"] == "url" and d["source_url"] == "https://example.com/a"


def test_url_refused_is_422(client, monkeypatch):
    def refuse(url, s):
        raise web_fetch.FetchRefused("只允许公网地址")

    monkeypatch.setattr(web_fetch, "fetch_page", refuse)
    r = client.post("/api/library/url", json={"url": "http://127.0.0.1/"})
    assert r.status_code == 422 and r.json()["message"] == "只允许公网地址"


def test_research_endpoint(client, ctx, monkeypatch):
    from panel.api import docs as docs_api

    monkeypatch.setattr(docs_api, "download_report", lambda s, u: b"%PDF-1.4 not really")
    r = client.post("/api/library/research", json={
        "pdf_url": "https://pdf.dfcfw.com/a.pdf", "title": "深度报告", "date": "2026-01-02"})
    assert r.status_code == 200
    ingest.join_all()
    d = client.get(f"/api/library/items/{r.json()['item_id']}").json()
    assert d["kind"] == "research" and d["doc_date"] == "2026-01-02"


def test_research_bad_domain_422(client):
    r = client.post("/api/library/research", json={
        "pdf_url": "https://evil.example.com/a.pdf", "title": "x", "date": "2026-01-02"})
    assert r.status_code == 422


def test_sync_endpoint(client, ctx):
    iid = _inst(ctx)
    client.put(f"/api/instruments/{iid}/note", json={"html": "<p>我的笔记内容</p>"})
    r = client.post("/api/library/sync", json={"instrument_id": iid})
    assert r.status_code == 200 and r.json()["queued"] == 1
    ingest.join_all()
    kinds = [i["kind"] for i in client.get("/api/library/items").json()["items"]]
    assert kinds == ["note"]
    assert client.post("/api/library/sync").json()["queued"] == 0


def test_search_returns_chunks_and_filters(client, ctx):
    a = _added(client, ctx)
    r = client.get("/api/library/search", params={"q": "营业收入"}).json()
    assert r["chunks"] and r["chunks"][0]["item_id"] == a and "facts" in r
    assert client.get("/api/library/search", params={"q": "营业收入", "kind": "news"}
                      ).json()["chunks"] == []
    assert client.get("/api/library/search", params={"q": ""}).json() == {"facts": [], "chunks": []}


def test_search_excludes_archive(client, ctx):
    a = _added(client, ctx)
    with ctx.lock:
        ctx.conn.execute(
            "INSERT INTO library_archive (kind, ref, title, archived_at, payload_json) "
            "VALUES ('x','r','营业收入归档','2026-01-01','{}')")
        ai, _ = lib.upsert_item(ctx.conn, kind="note", title="AI 生成", origin="note",
                                origin_ref="77", status="indexed", ai_generated=1)
        lib.replace_chunks(ctx.conn, ai, [{"header": "t", "body": "营业收入 AI 生成内容"}])
        ctx.conn.commit()
    r = client.get("/api/library/search", params={"q": "营业收入"}).json()
    assert {c["item_id"] for c in r["chunks"]} == {a}
    assert not any("归档" in c["body"] or "AI 生成" in c["body"] for c in r["chunks"])


def test_status_check_repair_rebuild(client, ctx):
    client.patch("/api/settings", json={"library.index_model": "fake-trigram"})
    _added(client, ctx)
    st = client.get("/api/library/status").json()
    assert st["state"] == "idle" and st["queue"] == 0
    c = client.get("/api/library/check").json()
    assert c["items"] == 1 and c["chunks"] >= 1 and c["missing_vectors"] == []
    rep = client.post("/api/library/repair").json()
    assert rep["orphans_removed"] == 0 and rep["failed_items"] == []
    assert client.get("/api/library/rebuild/status").json()["state"] == "idle"
    r = client.post("/api/library/rebuild")
    assert r.status_code == 200 and r.json()["state"] in ("running", "done")
    check.join_rebuild()
    s = client.get("/api/library/rebuild/status").json()
    assert s["state"] == "done" and s["error"] is None


def test_rebuild_wrong_model_422(client):
    r = client.post("/api/library/rebuild", json={"model": "other"})
    assert r.status_code == 422


def test_extract_setting_via_settings_api(client):
    r = client.patch("/api/settings", json={"library.extract.enabled": False})
    assert r.status_code == 200
    assert client.get("/api/settings").json()["library.extract.enabled"] is False


def test_delete_while_processing_is_409(client, ctx, monkeypatch):
    import threading

    from panel.library import embed

    started, release = threading.Event(), threading.Event()
    real = embed.get_embedder()

    class Gated:
        model_id = real.model_id

        def embed(self, texts):
            started.set()
            release.wait(5)
            return real.embed(texts)

    monkeypatch.setattr(embed, "get_embedder", lambda: Gated())
    a = _upload(client).json()["item_id"]
    assert started.wait(5)
    r = client.delete(f"/api/library/items/{a}")
    assert r.status_code == 409 and r.json()["message"] == "这份资料正在处理，请稍后再删除"
    assert client.get(f"/api/library/items/{a}").status_code == 200
    release.set()
    ingest.join_all()
    assert client.delete(f"/api/library/items/{a}").json() == {"ok": True}


def test_rebuild_non_string_model_422(client):
    r = client.post("/api/library/rebuild", json={"model": 5})
    assert r.status_code == 422


def test_reprocess_pdfs_endpoint(client, monkeypatch):
    from panel.library import embed, ingest

    calls = []
    monkeypatch.setattr(ingest, "reprocess_pdfs", lambda c: calls.append(1) or {"queued": 2})
    r = client.post("/api/library/reprocess-pdfs")
    assert r.status_code == 200 and r.json() == {"queued": 2} and calls == [1]

    def missing(c):
        raise embed.ModelMissing("向量模型文件缺失，请重新安装")

    monkeypatch.setattr(ingest, "reprocess_pdfs", missing)
    r = client.post("/api/library/reprocess-pdfs")
    assert r.status_code == 503


def _subject(ctx, name="甲管理人"):
    from panel.dd import repo as dd
    with ctx.lock:
        return dd.create_subject(ctx.conn, kind="manager", name=name)["id"]


def test_upload_with_dd_subject_and_role(client, ctx):
    sid = _subject(ctx)
    iid = _added(client, ctx, dd_subject_id=str(sid), dd_role="nav")
    d = client.get(f"/api/library/items/{iid}").json()
    assert d["dd_subject_id"] == sid and d["dd_role"] == "nav"
    r = client.get("/api/library/items", params={"dd_subject_id": sid}).json()["items"]
    assert [i["id"] for i in r] == [iid]
    other = _subject(ctx, "乙管理人")
    assert client.get("/api/library/items", params={"dd_subject_id": other}).json()["items"] == []
    blank = _added(client, ctx, "空.txt", "另一份内容用于测试。".encode("utf-8"),
                   dd_subject_id=str(sid), dd_role="")
    assert client.get(f"/api/library/items/{blank}").json()["dd_role"] is None


def test_upload_rejects_unknown_dd_role(client, ctx):
    sid = _subject(ctx)
    r = _upload(client, dd_subject_id=str(sid), dd_role="other")
    assert r.status_code == 422 and r.json()["field"] == "dd_role"
    r = _upload(client, dd_role="nav")  # role without subject
    assert r.status_code == 422
    assert client.get("/api/library/items").json()["items"] == []


def test_upload_to_missing_dd_subject_404(client):
    r = _upload(client, dd_subject_id="999", dd_role="nav")
    assert r.status_code == 404 and r.json()["field"] == "dd_subject_id"


def test_same_file_uploaded_again_gets_linked(client, ctx):
    iid = _inst(ctx)
    first = _added(client, ctx, instrument_id=str(iid))
    s1, s2 = _subject(ctx), _subject(ctx, "乙管理人")
    again = _upload(client, dd_subject_id=str(s1), dd_role="custody")
    assert again.json() == {"item_id": first, "duplicate": True}
    d = client.get(f"/api/library/items/{first}").json()
    assert d["dd_subject_id"] == s1 and d["dd_role"] == "custody" and d["instrument_id"] == iid
    _upload(client, dd_subject_id=str(s2), dd_role="nav")  # never overwrite a different link
    d = client.get(f"/api/library/items/{first}").json()
    assert d["dd_subject_id"] == s1 and d["dd_role"] == "custody"


def test_search_filters_by_dd_subject(client, ctx):
    sid = _subject(ctx)
    inside = _added(client, ctx, dd_subject_id=str(sid), dd_role="nav")
    outside = _added(client, ctx, name="另一份.txt", data=TEXT + "另一份补充：营业收入同比增长。".encode("utf-8"))
    both = client.get("/api/library/search", params={"q": "营业收入"}).json()["chunks"]
    assert {c["item_id"] for c in both} == {inside, outside}
    r = client.get("/api/library/search", params={"q": "营业收入", "dd_subject_id": sid}).json()["chunks"]
    assert r and {c["item_id"] for c in r} == {inside}


def test_reupload_as_nav_sets_role_and_flags_other_subject(client, ctx):
    s1, s2 = _subject(ctx), _subject(ctx, "乙管理人")
    first = _upload(client, dd_subject_id=str(s1)).json()["item_id"]
    assert client.get(f"/api/library/items/{first}").json()["dd_role"] is None
    again = _upload(client, dd_subject_id=str(s1), dd_role="nav").json()
    assert again == {"item_id": first, "duplicate": True}
    assert client.get(f"/api/library/items/{first}").json()["dd_role"] == "nav"
    plain = _upload(client, dd_subject_id=str(s1)).json()  # re-upload as plain keeps the role
    assert plain == {"item_id": first, "duplicate": True}
    assert client.get(f"/api/library/items/{first}").json()["dd_role"] == "nav"
    other = _upload(client, dd_subject_id=str(s2), dd_role="custody").json()
    assert other == {"item_id": first, "duplicate": True, "linked_elsewhere": True}
    d = client.get(f"/api/library/items/{first}").json()
    assert d["dd_subject_id"] == s1 and d["dd_role"] == "nav"
