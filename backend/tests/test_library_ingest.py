import io
import threading

import pytest

from panel.data import store
from panel.docs import repo as docs_repo
from panel.errors import ApiError
from panel.library import embed, ingest
from panel.library import repo as lib
from panel.library.parse import ParseError
from panel.workspaces import workspace_dir

TEXT = "贵州茅台二〇二五年营业收入同比增长百分之十五。" * 10


def _pdf_text(pages: list[str]) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    w = PdfWriter()
    for t in pages:
        page = w.add_blank_page(width=300, height=300)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): w._add_object(font)})
        })
        s = DecodedStreamObject()
        s.set_data(f"BT /F1 12 Tf 10 200 Td ({t}) Tj ET".encode())
        page[NameObject("/Contents")] = w._add_object(s)
    b = io.BytesIO()
    w.write(b)
    return b.getvalue()


def _inst(conn, kind="stock", code="600519", name="贵州茅台") -> int:
    cur = conn.execute(
        "INSERT INTO instruments (kind, code, name) VALUES (?,?,?)", (kind, code, name)
    )
    conn.commit()
    return cur.lastrowid


def _ws_dir(ctx, ws=None):
    return workspace_dir(ctx.data_root, ws or ctx.workspace_id)


def _chunks(conn, item_id):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM library_chunks WHERE item_id=? ORDER BY seq", (item_id,))]


def test_add_file_indexes_and_searchable_rows(ctx, conn, monkeypatch):
    iid = _inst(conn)
    called = []
    monkeypatch.setattr(ingest, "_extract", lambda c, item_id: called.append(item_id))
    res = ingest.add_file(ctx, "年报摘要.txt", TEXT.encode("utf-8"), instrument_id=iid)
    assert res["duplicate"] is False
    ingest.join_all()
    item = lib.get_item(conn, res["item_id"])
    assert item["status"] == "indexed" and item["error"] is None
    assert item["origin"] == "raw" and item["kind"] == "upload"
    assert item["title"] == "年报摘要.txt" and item["text_source"] == "native"
    assert item["instrument_id"] == iid and item["indexed_at"]
    assert lib.raw_path(_ws_dir(ctx), item["sha256"], "txt").read_bytes() == TEXT.encode("utf-8")
    chunks = _chunks(conn, item["id"])
    assert chunks and chunks[0]["header"] == "年报摘要.txt"
    hits = conn.execute(
        "SELECT rowid FROM library_fts WHERE library_fts MATCH ?", ('"营业收入"',)
    ).fetchall()
    assert {r[0] for r in hits} == {c["id"] for c in chunks}
    ids, mat = lib.vectors(conn, "fake-trigram")
    assert ids == [c["id"] for c in chunks] and mat.shape == (len(chunks), 512)
    assert called == [item["id"]]
    st = ingest.status(ctx)
    assert st["state"] == "idle" and st["queue"] == 0 and st["current"] is None
    assert st["done"] >= 1


def test_extract_hook_failure_does_not_fail_item(ctx, conn, monkeypatch):
    def boom(c, item_id):
        raise RuntimeError("x")

    monkeypatch.setattr(ingest, "_extract", boom)
    res = ingest.add_file(ctx, "a.txt", TEXT.encode("utf-8"), instrument_id=None)
    ingest.join_all()
    assert lib.get_item(conn, res["item_id"])["status"] == "indexed"


def test_broken_file_fails_alone(ctx, conn):
    secret = "机密正文不应出现在错误里"
    bad = ingest.add_file(ctx, "坏.pdf", b"%PDF-1.4\n" + secret.encode("utf-8"), instrument_id=None)
    good = ingest.add_file(ctx, "好.txt", TEXT.encode("utf-8"), instrument_id=None)
    ingest.join_all()
    b = lib.get_item(conn, bad["item_id"])
    g = lib.get_item(conn, good["item_id"])
    assert b["status"] == "failed"
    assert b["error"] == "PDF 无法解析"
    assert secret not in b["error"]
    assert _chunks(conn, b["id"]) == []
    assert g["status"] == "indexed"
    assert ingest.status(ctx)["failed"] >= 1


def test_same_pdf_from_upload_and_research_is_one_item(ctx, conn):
    iid = _inst(conn)
    pdf = _pdf_text(["Revenue grew fifteen percent in the year under review."])
    a = ingest.add_file(ctx, "a.pdf", pdf, instrument_id=iid)
    b = ingest.add_file(ctx, "b.pdf", pdf, instrument_id=iid, kind="research",
                        title="研报", source_url="https://example.com/r.pdf")
    assert a["duplicate"] is False and b["duplicate"] is True
    assert a["item_id"] == b["item_id"]
    assert conn.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM library_item_events WHERE item_id=?", (a["item_id"],)
    ).fetchone()[0] == 1

    # already an attachment: the item references the document, no second copy is stored
    files_dir = _ws_dir(ctx) / "files"
    other = _pdf_text(["Another report about margins and cash flow this year."])
    with ctx.lock:  # the worker shares ctx.conn; touch it only under the lock
        doc = docs_repo.save_file(conn, files_dir, iid, "attachment", "附件", "c.pdf", other)
    c = ingest.add_file(ctx, "c.pdf", other, instrument_id=iid, kind="research")
    assert c["duplicate"] is False
    item = lib.get_item(conn, c["item_id"])
    assert item["origin"] == "document" and item["origin_ref"] == str(doc["id"])
    assert not lib.raw_path(_ws_dir(ctx), doc["sha256"], "pdf").exists()
    d = ingest.add_document(ctx, doc["id"])
    assert d == {"item_id": c["item_id"], "duplicate": True}
    e = ingest.add_file(ctx, "again.pdf", other, instrument_id=iid)
    assert e == {"item_id": c["item_id"], "duplicate": True}
    ingest.sync_existing(ctx)
    assert conn.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 2
    ingest.join_all()
    assert lib.get_item(conn, c["item_id"])["status"] == "indexed"
    assert lib.get_item(conn, a["item_id"])["status"] == "indexed"


def test_workspace_switch_discards_ingest_writes(ctx, conn, monkeypatch):
    started, release = threading.Event(), threading.Event()
    real = embed.get_embedder()

    class Gated:
        model_id = real.model_id

        def embed(self, texts):
            started.set()
            release.wait(5)
            return real.embed(texts)

    monkeypatch.setattr(embed, "get_embedder", lambda: Gated())
    first = ingest.add_file(ctx, "一.txt", TEXT.encode("utf-8"), instrument_id=None)
    second = ingest.add_file(ctx, "二.txt", ("另一份" + TEXT).encode("utf-8"), instrument_id=None)
    assert started.wait(5)
    ctx.switch_workspace("other")
    release.set()
    ingest.join_all()

    assert ctx.conn.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 0
    assert ctx.conn.execute("SELECT COUNT(*) FROM library_chunks").fetchone()[0] == 0
    ctx.switch_workspace("personal")
    for r in (first, second):
        item = lib.get_item(ctx.conn, r["item_id"])
        assert item["status"] == "pending" and item["error"] is None
        assert _chunks(ctx.conn, item["id"]) == []
    assert ctx.conn.execute("SELECT COUNT(*) FROM library_vectors").fetchone()[0] == 0
    # the stopped queue is memory-only: status() resumes the still-pending items
    ingest.status(ctx)
    ingest.join_all()
    for r in (first, second):
        assert lib.get_item(ctx.conn, r["item_id"])["status"] == "indexed"


def test_sync_existing_news_dedup_and_note_ai_sections_skipped(ctx, conn):
    iid = _inst(conn)
    fid = _inst(conn, "fund", "000001", "某基金")
    news = [
        {"title": "茅台发布新品", "content": "新品定价一千五百元。", "published_at": "2026-11-10 09:00:00",
         "source": "x", "url": "https://example.com/n1"},
        {"title": "茅台发布新品", "content": "新品定价一千五百元。", "published_at": "2026-11-10 09:00:00",
         "source": "y", "url": "https://example.com/n1b"},
        {"title": "茅台分红方案", "content": "每股派息三十元。", "published_at": "2026-11-09 18:00:00",
         "source": "x", "url": "https://example.com/n2"},
    ]
    store.put_block(conn, "stock", "600519", "news", news, "t")
    store.put_block(conn, "stock", "600519", "notices",
                    [{"title": "关于回购股份的公告", "type": "回购", "date": "2026-11-08", "url": None}], "t")
    store.put_block(conn, "fund", "000001", "announcements",
                    [{"title": "基金季度报告", "date": "2026-10-20", "report_id": "r1",
                      "category": "定期报告"}], "t")
    docs_repo.save_note(conn, iid, '<p>我自己的观点：估值偏高。</p>'
                        '<section data-source="ai" data-message="1"><p>模型生成的段落</p></section>')

    n = ingest.sync_existing(ctx)
    assert n == 5  # 2 news + 1 notice + 1 announcement + 1 note
    ingest.join_all()
    rows = {r["origin_ref"]: r for r in lib.list_items(conn)}
    assert len(rows) == 5
    news_items = [r for r in rows.values() if r["kind"] == "news"]
    assert len(news_items) == 2
    for r in news_items:
        assert r["origin"] == "dataset" and r["origin_ref"].startswith("stock:600519:news:")
        assert len(r["origin_ref"].split(":")[-1]) == 12
        assert r["instrument_id"] == iid and r["status"] == "indexed"
    notices = [r for r in rows.values() if r["kind"] == "notice"]
    assert {r["instrument_id"] for r in notices} == {iid, fid}
    assert all(r["status"] == "indexed" for r in notices)
    fund_notice = next(r for r in notices if r["instrument_id"] == fid)
    assert fund_notice["origin_ref"].startswith("fund:000001:announcements:")
    assert fund_notice["doc_date"] == "2026-10-20"

    note = rows[str(iid)]
    assert note["origin"] == "note" and note["kind"] == "note" and note["status"] == "indexed"
    body = "".join(c["body"] for c in _chunks(conn, note["id"]))
    assert "估值偏高" in body and "模型生成" not in body

    # again: nothing new, nothing re-queued
    assert ingest.sync_existing(ctx) == 0
    ingest.join_all()
    assert conn.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 5
    assert conn.execute("SELECT COUNT(*) FROM library_item_events").fetchone()[0] == 0

    # only the AI section changed: the indexed text is the same, so no re-queue
    docs_repo.save_note(conn, iid, '<p>我自己的观点：估值偏高。</p>'
                        '<section data-source="ai"><p>另一段模型内容</p></section>')
    assert ingest.sync_existing(ctx) == 0

    docs_repo.save_note(conn, iid, '<p>改主意了：估值合理。</p>')
    assert ingest.sync_existing(ctx, instrument_id=iid) == 1
    ingest.join_all()
    body = "".join(c["body"] for c in _chunks(conn, note["id"]))
    assert "估值合理" in body and "估值偏高" not in body
    assert lib.get_item(conn, note["id"])["status"] == "indexed"


def test_size_limit_50mb(ctx, conn):
    with pytest.raises(ApiError) as e:
        ingest.add_file(ctx, "big.txt", b"a" * (50 * 1024 * 1024 + 1), instrument_id=None)
    assert e.value.status == 422 and e.value.message == "文件过大（上限 50 MB）"
    assert conn.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 0


def test_retry_failed_item(ctx, conn, monkeypatch):
    real = embed.get_embedder()

    def missing():
        raise embed.ModelMissing("向量模型文件缺失，请重新安装")

    monkeypatch.setattr(embed, "get_embedder", missing)
    res = ingest.add_file(ctx, "a.txt", TEXT.encode("utf-8"), instrument_id=None)
    ingest.join_all()
    item = lib.get_item(conn, res["item_id"])
    assert item["status"] == "failed" and item["error"] == "向量模型文件缺失，请重新安装"

    monkeypatch.setattr(embed, "get_embedder", lambda: real)
    out = ingest.retry(ctx, res["item_id"])
    assert out["item_id"] == res["item_id"]
    ingest.join_all()
    item = lib.get_item(conn, res["item_id"])
    assert item["status"] == "indexed" and item["error"] is None
    assert _chunks(conn, item["id"])

    with pytest.raises(ApiError) as e:
        ingest.retry(ctx, 9999)
    assert e.value.status == 404


def test_vectors_stored_under_producing_model_not_setting(ctx, conn, monkeypatch):
    from panel import settings_store

    monkeypatch.setitem(settings_store.DEFAULTS, "library.index_model", "")
    conn.execute("INSERT INTO settings (key, value_json) VALUES ('library.index_model', '\"other-model\"')")
    conn.commit()
    res = ingest.add_file(ctx, "a.txt", TEXT.encode("utf-8"), instrument_id=None)
    ingest.join_all()
    assert lib.get_item(conn, res["item_id"])["status"] == "indexed"
    assert lib.vectors(conn, "other-model")[0] == []
    ids, _ = lib.vectors(conn, "fake-trigram")
    assert ids == [c["id"] for c in _chunks(conn, res["item_id"])]


def test_bad_dataset_item_fails_and_queue_continues(ctx, conn):
    _inst(conn)
    conn.execute(
        "INSERT INTO datasets (kind, code, dataset, payload_json, fetched_at, source) "
        "VALUES ('stock','600519','news','{not json','2026-11-11T00:00:00','t')"
    )
    conn.commit()
    bad1, _ = lib.upsert_item(conn, kind="news", title="坏", origin="dataset", origin_ref="malformed")
    bad2, _ = lib.upsert_item(conn, kind="news", title="坏二", origin="dataset",
                              origin_ref="stock:600519:news:abcdefabcdef")
    good = ingest.add_file(ctx, "好.txt", TEXT.encode("utf-8"), instrument_id=None)["item_id"]
    ingest.enqueue(ctx, bad1)
    ingest.enqueue(ctx, bad2)
    ingest.enqueue(ctx, good)
    ingest.join_all()
    for b in (bad1, bad2):
        item = lib.get_item(conn, b)
        assert item["status"] == "failed" and item["error"]
        assert "not json" not in item["error"]
    assert lib.get_item(conn, good)["status"] == "indexed"
    later = ingest.add_file(ctx, "后.txt", ("后来的" + TEXT).encode("utf-8"), instrument_id=None)
    ingest.join_all()
    assert lib.get_item(conn, later["item_id"])["status"] == "indexed"


def _encrypted_pdf() -> bytes:
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter()
    for p in PdfReader(io.BytesIO(_pdf_text(["Secret page with enough text to count."]))).pages:
        w.add_page(p)
    w.encrypt("pw")
    b = io.BytesIO()
    w.write(b)
    return b.getvalue()


def test_bad_files_in_batch_fail_with_reason(ctx, conn):
    bad = {
        "加密.pdf": _encrypted_pdf(),
        "空.pdf": b"",
        "网页.pdf": "<html><body><p>不是PDF</p></body></html>".encode("utf-8"),
    }
    ids = {n: ingest.add_file(ctx, n, d, instrument_id=None)["item_id"] for n, d in bad.items()}
    good = ingest.add_file(ctx, "好.txt", TEXT.encode("utf-8"), instrument_id=None)["item_id"]
    ingest.join_all()
    reasons = {n: lib.get_item(conn, i) for n, i in ids.items()}
    assert reasons["加密.pdf"]["status"] == "failed" and reasons["加密.pdf"]["error"] == "PDF 已加密"
    assert reasons["空.pdf"]["status"] == "failed" and reasons["空.pdf"]["error"] == "不支持的文件类型"
    assert reasons["网页.pdf"]["status"] == "failed" and reasons["网页.pdf"]["error"] == "不支持的文件类型"
    assert lib.get_item(conn, good)["status"] == "indexed"

def test_add_url_stores_html_and_title(ctx, conn, monkeypatch):
    from panel.data import web_fetch

    iid = _inst(conn)
    html = f"<html><head><title>茅台观察</title></head><body><p>{TEXT}</p></body></html>"
    calls = []

    def fake(url, settings):
        calls.append(url)
        return {"final_url": "https://example.com/final", "content_type": "text/html",
                "html": html, "body": html.encode("utf-8"), "fetched_at": "x"}

    monkeypatch.setattr(web_fetch, "fetch_page", fake)
    res = ingest.add_url(ctx, "https://example.com/a", instrument_id=iid)
    assert res["duplicate"] is False and calls == ["https://example.com/a"]
    ingest.join_all()
    item = lib.get_item(conn, res["item_id"])
    assert item["kind"] == "url" and item["origin"] == "raw" and item["ext"] == "html"
    assert item["title"] == "茅台观察" and item["source_url"] == "https://example.com/final"
    assert item["instrument_id"] == iid and item["status"] == "indexed"
    assert lib.raw_path(_ws_dir(ctx), item["sha256"], "html").read_bytes() == html.encode("utf-8")
    assert ingest.add_url(ctx, "https://example.com/a", instrument_id=iid)["duplicate"] is True


def test_add_url_pdf_goes_through_add_file_and_refusal_is_422(ctx, conn, monkeypatch):
    from panel.data import web_fetch

    pdf = _pdf_text(["Margins improved over the review period for the company."])
    monkeypatch.setattr(web_fetch, "fetch_page", lambda url, s: {
        "final_url": "https://example.com/r.pdf", "content_type": "application/pdf",
        "pdf": pdf, "fetched_at": "x"})
    res = ingest.add_url(ctx, "https://example.com/r.pdf", instrument_id=None)
    ingest.join_all()
    item = lib.get_item(conn, res["item_id"])
    assert item["kind"] == "url" and item["ext"] == "pdf" and item["status"] == "indexed"

    def refuse(url, s):
        raise web_fetch.FetchRefused("不允许访问本机或内网地址")

    monkeypatch.setattr(web_fetch, "fetch_page", refuse)
    with pytest.raises(ApiError) as e:
        ingest.add_url(ctx, "http://127.0.0.1/", instrument_id=None)
    assert e.value.status == 422 and "内网" in e.value.message


def test_add_research_reuses_download_whitelist(ctx, conn, monkeypatch):
    from panel.api import docs as docs_api

    iid = _inst(conn)
    pdf = _pdf_text(["Revenue grew fifteen percent in the year under review."])
    got = []

    def fake_download(settings, url):
        got.append(url)
        return pdf

    monkeypatch.setattr(docs_api, "_download", fake_download)
    url = "https://pdf.dfcfw.com/pdf/H3_x.pdf"
    res = ingest.add_research(ctx, pdf_url=url, title="年报点评", date="2026-05-01",
                              instrument_id=iid, industry="白酒")
    assert got == [url]
    ingest.join_all()
    item = lib.get_item(conn, res["item_id"])
    assert item["kind"] == "research" and item["title"] == "2026-05-01 年报点评"
    assert item["source_url"] == url and item["industry"] == "白酒"
    assert item["doc_date"] == "2026-05-01" and item["status"] == "indexed"

    for bad in ("https://evil.example.com/a.pdf", "http://pdf.dfcfw.com/a.pdf"):
        with pytest.raises(ApiError) as e:
            ingest.add_research(ctx, pdf_url=bad, title="x", date="2026-05-01",
                                instrument_id=None, industry=None)
        assert e.value.status == 422 and len(got) == 1

    monkeypatch.setattr(docs_api, "_download", lambda s, u: b"<html>not pdf</html>")
    with pytest.raises(ApiError, match="不是 PDF"):
        ingest.add_research(ctx, pdf_url=url, title="x", date="2026-05-01",
                            instrument_id=None, industry=None)


def test_add_url_and_research_discard_after_workspace_switch(ctx, conn, monkeypatch):
    from panel.api import docs as docs_api
    from panel.data import web_fetch

    iid = _inst(conn)
    html = f"<html><title>t</title><body><p>{TEXT}</p></body></html>"

    def switching_fetch(url, settings):
        ctx.switch_workspace("other")
        return {"final_url": "https://example.com/a", "content_type": "text/html",
                "html": html, "body": html.encode("utf-8"), "fetched_at": "x"}

    monkeypatch.setattr(web_fetch, "fetch_page", switching_fetch)
    with pytest.raises(ApiError) as e:
        ingest.add_url(ctx, "https://example.com/a", instrument_id=iid)
    assert e.value.status == 409 and "工作空间已切换" in e.value.message
    ctx.switch_workspace("personal")
    assert ctx.conn.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 0
    ctx.switch_workspace("other")
    assert ctx.conn.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 0
    ctx.switch_workspace("personal")

    pdf = _pdf_text(["Revenue grew fifteen percent in the year under review."])

    def switching_download(settings, url):
        ctx.switch_workspace("other")
        return pdf

    monkeypatch.setattr(docs_api, "_download", switching_download)
    with pytest.raises(ApiError) as e:
        ingest.add_research(ctx, pdf_url="https://pdf.dfcfw.com/a.pdf", title="x",
                            date="2026-05-01", instrument_id=iid, industry=None)
    assert e.value.status == 409
    ingest.join_all()
    ctx.switch_workspace("personal")
    assert ctx.conn.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 0
    ctx.switch_workspace("other")
    assert ctx.conn.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 0


def _orphan_pending(ctx, conn, monkeypatch, name="遗留.txt", body=TEXT):
    """A pending item whose in-memory queue was lost (e.g. the app was closed mid-ingest)."""
    real = ingest._enqueue
    monkeypatch.setattr(ingest, "_enqueue", lambda *a, **k: None)
    item_id = ingest.add_file(ctx, name, body.encode("utf-8"), instrument_id=None)["item_id"]
    monkeypatch.setattr(ingest, "_enqueue", real)
    assert lib.get_item(conn, item_id)["status"] == "pending"
    return item_id


def test_status_resumes_orphan_pending_items_once(ctx, conn, monkeypatch):
    monkeypatch.setattr(ingest, "_extract", lambda c, item_id: None)
    item_id = _orphan_pending(ctx, conn, monkeypatch)
    gate, seen = threading.Event(), []
    real_process = ingest._process

    def gated(c, ws, iid):
        seen.append(iid)
        gate.wait(5)
        return real_process(c, ws, iid)

    monkeypatch.setattr(ingest, "_process", gated)
    assert ingest.status(ctx)["state"] == "running"
    ingest.status(ctx)  # worker alive: nothing enqueued twice
    ingest.status(ctx)
    gate.set()
    ingest.join_all()
    ingest.status(ctx)  # nothing pending any more: no new worker
    ingest.join_all()
    assert seen == [item_id]
    assert lib.get_item(conn, item_id)["status"] == "indexed"


def test_startup_and_workspace_switch_resume_pending(ctx, conn, monkeypatch):
    from panel.main import create_app

    monkeypatch.setattr(ingest, "_extract", lambda c, item_id: None)
    item_id = _orphan_pending(ctx, conn, monkeypatch)
    create_app(ctx)  # app startup
    ingest.join_all()
    assert lib.get_item(conn, item_id)["status"] == "indexed"

    calls = []
    monkeypatch.setattr(ingest, "resume_pending", lambda c: calls.append(c.workspace_id) or 0)
    from fastapi.testclient import TestClient

    with TestClient(create_app(ctx), headers={"X-Panel-Token": "t"}) as client:
        calls.clear()
        client.post("/api/workspaces/work/activate").raise_for_status()
    assert calls == ["work"]


# ---- poison items: automatic attempts are capped ------------------------------------


def _attempts(conn, item_id):
    return conn.execute("SELECT attempts FROM library_items WHERE id=?", (item_id,)).fetchone()[0]


def test_poison_item_marked_failed_after_three_attempts(ctx, conn, monkeypatch):
    item_id = _orphan_pending(ctx, conn, monkeypatch)
    conn.execute("UPDATE library_items SET attempts=3 WHERE id=?", (item_id,))
    conn.commit()
    loaded = []
    monkeypatch.setattr(ingest, "_loader", lambda *a: loaded.append(1))
    assert ingest._process(ctx, ctx.workspace_id, item_id) == "failed"
    item = lib.get_item(conn, item_id)
    assert item["status"] == "failed" and item["error"] == "多次处理失败，请重试"
    assert loaded == []


def test_attempt_counted_before_loading(ctx, conn, monkeypatch):
    item_id = _orphan_pending(ctx, conn, monkeypatch)
    seen = []

    def crashing_loader(c, ws, item):
        # a separate connection sees only what is durably on disk
        import sqlite3
        db = sqlite3.connect(str(_ws_dir(ctx) / "app.db"))
        seen.append(db.execute(
            "SELECT attempts FROM library_items WHERE id=?", (item_id,)).fetchone()[0])
        db.close()
        raise RuntimeError("simulated crash")

    monkeypatch.setattr(ingest, "_loader", crashing_loader)
    ingest._process(ctx, ctx.workspace_id, item_id)
    assert seen == [1]


def test_retry_resets_attempts(ctx, conn, monkeypatch):
    item_id = _orphan_pending(ctx, conn, monkeypatch)
    conn.execute("UPDATE library_items SET attempts=3 WHERE id=?", (item_id,))
    lib.set_status(conn, item_id, "failed", "多次处理失败，请重试")
    monkeypatch.setattr(ingest, "_enqueue", lambda *a, **k: None)
    ingest.retry(ctx, item_id)
    assert _attempts(conn, item_id) == 0
    assert lib.get_item(conn, item_id)["status"] == "pending"


def test_success_resets_attempts(ctx, conn, monkeypatch):
    monkeypatch.setattr(ingest, "_extract", lambda c, item_id: None)
    item_id = _orphan_pending(ctx, conn, monkeypatch)
    conn.execute("UPDATE library_items SET attempts=2 WHERE id=?", (item_id,))
    conn.commit()
    assert ingest._process(ctx, ctx.workspace_id, item_id) == "indexed"
    assert _attempts(conn, item_id) == 0


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_status_poll_does_not_loop_forever(ctx, conn, monkeypatch):
    item_id = _orphan_pending(ctx, conn, monkeypatch)
    started = []

    real = ingest._process

    def dying_process(c, ws, iid):
        # count the attempt exactly as the real code does, then die
        c.conn.execute("UPDATE library_items SET attempts=attempts+1 WHERE id=?", (iid,))
        c.conn.commit()
        started.append(iid)
        raise SystemExit

    monkeypatch.setattr(ingest, "_process", dying_process)
    for _ in range(3):
        ingest.status(ctx)
        ingest.join_all()
    assert started == [item_id] * 3 and lib.get_item(conn, item_id)["status"] == "pending"
    monkeypatch.setattr(ingest, "_process", real)
    ingest.status(ctx)
    ingest.join_all()
    ingest.status(ctx)
    ingest.join_all()
    item = lib.get_item(conn, item_id)
    assert item["status"] == "failed" and item["error"] == "多次处理失败，请重试"


# ---- reprocess existing PDFs (Q127) ------------------------------------------------

P1 = "Revenue grew fifteen percent in the year under review for the group."
P2 = "Operating margin reached thirty two percent on stronger pricing power."


def _no_llm(monkeypatch):
    from panel.llm import service as llm_service

    def boom(*a, **k):
        raise AssertionError("reprocess must not call the LLM")

    monkeypatch.setattr(llm_service, "call", boom)
    monkeypatch.setattr(ingest, "_extract", boom)


def _add_fact(conn, item_id, chunk_id, quote, page):
    conn.execute(
        "INSERT INTO library_facts (item_id, chunk_id, metric, value, unit, period, subject, "
        "quote, page, model, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (item_id, chunk_id, "毛利率", "32", "%", "2025", "集团", quote, page,
         "deepseek-flash", "2026-11-01 09:00:00"),
    )
    conn.commit()


def _old_cross_page(conn, item_id):
    """Simulate pre-fix chunks: one chunk spanning both pages, labelled page 1."""
    lib.replace_chunks(conn, item_id, [{"header": "h", "body": P1 + "\n" + P2, "page": 1,
                                        "block_kind": "text"}])
    conn.execute("UPDATE library_items SET extracted_at='2026-11-01 09:00:00' WHERE id=?",
                 (item_id,))
    conn.commit()
    return _chunks(conn, item_id)[0]["id"]


def test_reprocess_pdfs_rechunks_and_keeps_facts(ctx, conn, monkeypatch):
    monkeypatch.setattr(ingest, "_extract", lambda c, item_id: None)
    item_id = ingest.add_file(ctx, "r.pdf", _pdf_text([P1, P2]), instrument_id=None)["item_id"]
    ingest.join_all()
    old = _old_cross_page(conn, item_id)
    _add_fact(conn, item_id, old, "thirty two percent", 1)
    _add_fact(conn, item_id, old, "not in any chunk", 1)
    _add_fact(conn, item_id, old, "percent", 2)  # in both pages: prefer the old page
    _add_fact(conn, item_id, old, "percent", 1)
    _no_llm(monkeypatch)

    assert ingest.reprocess_pdfs(ctx) == {"queued": 1}
    ingest.join_all()

    chunks = _chunks(conn, item_id)
    assert [c["page"] for c in chunks] == [1, 2]  # page-bounded again (ids may be reused)
    assert [c["page"] for c in chunks if "thirty two" in c["body"]] == [2]
    p2 = next(c for c in chunks if "thirty two" in c["body"])
    facts = [dict(r) for r in conn.execute(
        "SELECT * FROM library_facts WHERE item_id=? ORDER BY id", (item_id,))]
    p1 = next(c for c in chunks if "fifteen" in c["body"])
    assert len(facts) == 4
    assert facts[0]["chunk_id"] == p2["id"] and facts[0]["page"] == 2
    assert facts[1]["chunk_id"] is None and facts[1]["page"] == 1
    assert facts[2]["chunk_id"] == p2["id"] and facts[2]["page"] == 2
    assert facts[3]["chunk_id"] == p1["id"] and facts[3]["page"] == 1
    for f in facts:
        assert (f["metric"], f["value"], f["unit"], f["period"], f["subject"], f["model"],
                f["created_at"]) == ("毛利率", "32", "%", "2025", "集团", "deepseek-flash",
                                     "2026-11-01 09:00:00")
    item = lib.get_item(conn, item_id)
    assert item["status"] == "indexed" and item["extracted_at"] == "2026-11-01 09:00:00"
    assert _attempts(conn, item_id) == 0
    ids, _ = lib.vectors(conn, "fake-trigram")
    assert set(ids) == {c["id"] for c in chunks}


def test_reprocess_pdfs_skips_non_pdf(ctx, conn, monkeypatch):
    monkeypatch.setattr(ingest, "_extract", lambda c, item_id: None)
    txt = ingest.add_file(ctx, "a.txt", TEXT.encode("utf-8"), instrument_id=None)["item_id"]
    ingest.join_all()
    before = _chunks(conn, txt)
    _no_llm(monkeypatch)
    assert ingest.reprocess_pdfs(ctx) == {"queued": 0}
    ingest.join_all()
    assert _chunks(conn, txt) == before


def test_reprocess_pdfs_failure_keeps_old_chunks(ctx, conn, monkeypatch):
    monkeypatch.setattr(ingest, "_extract", lambda c, item_id: None)
    item_id = ingest.add_file(ctx, "r.pdf", _pdf_text([P1, P2]), instrument_id=None)["item_id"]
    ingest.join_all()
    old = _old_cross_page(conn, item_id)
    _add_fact(conn, item_id, old, "thirty two percent", 1)
    conn.execute("UPDATE library_items SET attempts=0 WHERE id=?", (item_id,))
    conn.commit()
    _no_llm(monkeypatch)

    def broken(c, ws, item):
        def load():
            raise ParseError("PDF 无法解析")
        return load

    monkeypatch.setattr(ingest, "_loader", broken)
    assert ingest.reprocess_pdfs(ctx) == {"queued": 1}
    ingest.join_all()
    assert [c["id"] for c in _chunks(conn, item_id)] == [old]
    item = lib.get_item(conn, item_id)
    assert item["status"] == "indexed" and item["error"] is None
    assert _attempts(conn, item_id) == 0
    assert conn.execute("SELECT chunk_id FROM library_facts WHERE item_id=?",
                        (item_id,)).fetchone()[0] == old


def test_reprocess_pdfs_model_missing_is_503(ctx, conn, monkeypatch):
    def missing():
        raise embed.ModelMissing("向量模型文件缺失，请重新安装")

    monkeypatch.setattr(embed, "get_embedder", missing)
    with pytest.raises(embed.ModelMissing):
        ingest.reprocess_pdfs(ctx)


def _rows(conn, item_id):
    chunks = [(c["id"], c["body"], c["page"]) for c in _chunks(conn, item_id)]
    vecs = conn.execute(
        "SELECT v.chunk_id, v.model FROM library_vectors v JOIN library_chunks c "
        "ON c.id=v.chunk_id WHERE c.item_id=? ORDER BY v.chunk_id", (item_id,)).fetchall()
    facts = conn.execute(
        "SELECT * FROM library_facts WHERE item_id=? ORDER BY id", (item_id,)).fetchall()
    item = lib.get_item(conn, item_id)
    return (chunks, [tuple(v) for v in vecs], [tuple(f) for f in facts],
            item["extracted_at"], item["status"], item["text_source"])


def test_reprocess_pdfs_write_failure_rolls_back(ctx, conn, monkeypatch):
    monkeypatch.setattr(ingest, "_extract", lambda c, item_id: None)
    item_id = ingest.add_file(ctx, "r.pdf", _pdf_text([P1, P2]), instrument_id=None)["item_id"]
    ingest.join_all()
    old = _old_cross_page(conn, item_id)
    lib.put_vectors(conn, "fake-trigram", [(old, embed.to_blob(
        embed.get_embedder().embed(["x"])[0]))])
    _add_fact(conn, item_id, old, "thirty two percent", 1)
    before = _rows(conn, item_id)
    _no_llm(monkeypatch)

    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(lib, "put_vectors", boom)
    assert ingest.reprocess_pdfs(ctx) == {"queued": 1}
    ingest.join_all()
    assert _rows(conn, item_id) == before
    assert before[1] and before[2]
    assert conn.execute("SELECT COUNT(*) FROM library_fts WHERE rowid=?", (old,)).fetchone()[0] == 1


def test_reprocess_pdfs_skips_item_changed_before_write(ctx, conn, monkeypatch):
    monkeypatch.setattr(ingest, "_extract", lambda c, item_id: None)
    item_id = ingest.add_file(ctx, "r.pdf", _pdf_text([P1, P2]), instrument_id=None)["item_id"]
    ingest.join_all()
    old = _old_cross_page(conn, item_id)
    _no_llm(monkeypatch)
    from panel.library import chunk as chunk_mod

    real = chunk_mod.chunk

    def changing(*a, **k):
        lib.set_status(conn, item_id, "pending")  # e.g. a retry/sync while parsing
        return real(*a, **k)

    monkeypatch.setattr(chunk_mod, "chunk", changing)
    monkeypatch.setattr(ingest, "_enqueue", lambda *a, **k: None)
    assert ingest._reprocess(ctx, ctx.workspace_id, item_id) == "skipped"
    assert [c["id"] for c in _chunks(conn, item_id)] == [old]
