"""Chat endpoints: conversations, SSE ask, check, save to note / archive, export, upload."""

import io
import json

import pytest
from docx import Document

from panel import secrets
from panel.api import chat as chat_api
from panel.chat import repo as chat_repo
from panel.docs import repo as docs_repo
from panel.library import embed, ingest, search
from panel.library import export as export_mod
from panel.library import repo as lib
from panel.llm import client as llm_client
from panel.llm.client import ChatResult

SOURCE = {"id": 1, "kind": "library", "title": "年报", "source_title": "年报", "time": None,
          "text": "2025年营业收入为 120 亿元，同比增长 8%。", "url": None, "fields": None,
          "cited": True, "page": 3, "item_id": None}


@pytest.fixture
def keyed(ctx, fake_keyring):
    ctx.ensure_connection()
    with ctx.lock:
        secrets.set_api_key(ctx.workspace_id, "sk-test-000000000000")
    return ctx


def _inst(ctx):
    ctx.ensure_connection()
    with ctx.lock:
        cur = ctx.conn.execute(
            "INSERT INTO instruments (kind, code, name) VALUES ('stock','600519','贵州茅台')")
        ctx.conn.commit()
        return cur.lastrowid


def _conv(ctx, iid=None, title="测试"):
    ctx.ensure_connection()
    with ctx.lock:
        return chat_repo.create_conversation(ctx.conn, iid, title)


def _answer(ctx, cid, content="营业收入为 120 亿元[1]。", sources=None):
    with ctx.lock:
        chat_repo.add_message(ctx.conn, cid, "user", "营业收入是多少")
        return chat_repo.add_message(
            ctx.conn, cid, "assistant", content,
            sources={"sources": [SOURCE] if sources is None else sources, "omitted": 0})


def _library_item(conn, body, ref="a"):
    iid, _ = lib.upsert_item(conn, kind="upload", title="资料", origin="raw", origin_ref=ref,
                             status="pending")
    ids = lib.replace_chunks(conn, iid, [
        {"header": "资料", "body": body, "block_kind": "text", "ocr": False, "page": None}])
    vecs = embed.get_embedder().embed(["资料\n" + body])
    lib.put_vectors(conn, search.index_model(conn),
                    [(c, embed.to_blob(v)) for c, v in zip(ids, vecs)])
    lib.set_status(conn, iid, "indexed")


class FakeModel:
    def __init__(self, answer):
        self.answer = answer

    def __call__(self, settings, api_key, messages, **kwargs):
        on_live = kwargs.get("on_live")
        if on_live is not None:
            half = len(self.answer) // 2
            on_live(self.answer[:half])
            on_live(self.answer[half:])
        return ChatResult(text=self.answer, model="deepseek-flash", served_model="deepseek-flash",
                          prompt_tokens=10, completion_tokens=5)


def _events(response):
    out, name = [], None
    for line in response.iter_lines():
        if line.startswith("event: "):
            name = line[7:]
        elif line.startswith("data: "):
            out.append((name, json.loads(line[6:])))
    return out


def test_requires_token(client_no_token):
    for method, path in [("get", "/api/chat/conversations"), ("post", "/api/chat/conversations"),
                         ("post", "/api/chat/conversations/1/ask"),
                         ("post", "/api/chat/messages/1/check")]:
        assert getattr(client_no_token, method)(path).status_code == 401


def test_conversation_crud_and_scopes(client, ctx):
    iid = _inst(ctx)
    a = client.post("/api/chat/conversations", json={"instrument_id": iid}).json()
    b = client.post("/api/chat/conversations", json={"title": "综合"}).json()
    assert a["instrument_id"] == iid and a["title"] and b["instrument_id"] is None
    assert [c["id"] for c in client.get(f"/api/chat/conversations?instrument_id={iid}").json()] == [a["id"]]
    assert [c["id"] for c in client.get("/api/chat/conversations?general=1").json()] == [b["id"]]
    r = client.patch(f"/api/chat/conversations/{b['id']}",
                     json={"title": "新名", "context": {"briefing": True}}).json()
    assert r["title"] == "新名" and r["context"]["briefing"] is True
    assert client.patch(f"/api/chat/conversations/{b['id']}", json={"title": " "}).status_code == 422
    assert client.post("/api/chat/conversations", json={"instrument_id": 999}).status_code == 404
    assert client.delete(f"/api/chat/conversations/{b['id']}").status_code == 200
    assert client.delete(f"/api/chat/conversations/{b['id']}").status_code == 404
    assert client.get(f"/api/chat/conversations/{b['id']}/messages").status_code == 404


def test_messages_hide_summary(client, ctx):
    cid = _conv(ctx)
    mid = _answer(ctx, cid)
    with ctx.lock:
        chat_repo.add_message(ctx.conn, cid, "summary", "摘要", sources={"covers_until": 1})
    msgs = client.get(f"/api/chat/conversations/{cid}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["id"] == mid and msgs[1]["sources"]["sources"][0]["id"] == 1


def test_ask_streams_delta_then_done(keyed, client, monkeypatch):
    with keyed.lock:
        _library_item(keyed.conn, "2025年营业收入为 120 亿元，同比增长 8%。")
    monkeypatch.setattr(llm_client, "chat", FakeModel("营业收入为 120 亿元[1]。"))
    cid = _conv(keyed)
    with client.stream("POST", f"/api/chat/conversations/{cid}/ask",
                       json={"question": "营业收入是多少"}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        events = _events(r)
    names = [n for n, _ in events]
    assert names[-1] == "done" and "delta" in names
    done = events[-1][1]
    assert "120 亿元[1]" in done["text"] and done["message_id"]
    with keyed.lock:
        assert [m["role"] for m in chat_repo.messages(keyed.conn, cid)] == ["user", "assistant"]


def test_ask_error_is_an_event(ctx, fake_keyring, client):
    cid = _conv(ctx)
    with ctx.lock:
        _library_item(ctx.conn, "营业收入为 120 亿元。")  # something to ask about; no API key set
    with client.stream("POST", f"/api/chat/conversations/{cid}/ask",
                       json={"question": "你好"}) as r:
        assert r.status_code == 200
        events = _events(r)
    assert events[-1][0] == "error" and events[-1][1]["message"]
    assert client.post("/api/chat/conversations/999/ask", json={"question": "x"}).status_code == 404


def test_ask_disconnect_still_saves_answer(keyed, monkeypatch):
    with keyed.lock:
        _library_item(keyed.conn, "2025年营业收入为 120 亿元，同比增长 8%。")
    monkeypatch.setattr(llm_client, "chat", FakeModel("营业收入为 120 亿元[1]。"))
    cid = _conv(keyed)
    chat_api._start_ask(keyed, cid, "营业收入是多少")  # nobody reads the queue
    chat_api.join_all()
    with keyed.lock:
        msgs = chat_repo.messages(keyed.conn, cid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert "120 亿元" in msgs[1]["content"]


def test_edit_message(client, ctx):
    cid = _conv(ctx)
    mid = _answer(ctx, cid)
    r = client.put(f"/api/chat/messages/{mid}", json={"content": "改过的[1]"})
    assert r.status_code == 200 and r.json()["edited"] is True
    assert client.put(f"/api/chat/messages/{mid}", json={"content": " "}).status_code == 422
    assert client.put("/api/chat/messages/999", json={"content": "x"}).status_code == 404


def test_check_lists_user_numbers(client, ctx):
    cid = _conv(ctx)
    text = "营业收入为 120 亿元[1]，利润 99 亿元[1]。"
    mid = _answer(ctx, cid, text)
    r = client.post(f"/api/chat/messages/{mid}/check").json()
    assert [u["raw"] for u in r["unverified"]] == ["99 亿元"]
    u = r["unverified"][0]
    assert text[u["start"]:u["end"]] == "99 亿元"
    # submitted text is checked instead of the stored one; nothing is stripped
    r = client.post(f"/api/chat/messages/{mid}/check", json={"content": "营业收入为 120 亿元[1]。"}).json()
    assert r["unverified"] == []
    with ctx.lock:
        assert "99 亿元" in chat_repo.get_message(ctx.conn, mid)["content"]


def test_save_requires_confirmation_for_unverified(client, ctx):
    iid = _inst(ctx)
    cid = _conv(ctx, iid)
    mid = _answer(ctx, cid, "营业收入为 120 亿元[1]，利润 99 亿元[1]。")
    for path in ("save-note", "archive"):
        r = client.post(f"/api/chat/messages/{mid}/{path}", json={})
        assert r.status_code == 409 and r.json()["message"] == "有 1 个数字没有出处，请确认后再保存"
    dest = ctx.data_root / "o.docx"
    r = client.post(f"/api/chat/messages/{mid}/export", json={"format": "docx", "dest": str(dest)})
    assert r.status_code == 409 and not dest.exists()
    r = client.post(f"/api/chat/messages/{mid}/save-note", json={"confirm_user_numbers": True})
    assert r.status_code == 200


def test_save_note_wraps_ai_section_and_not_indexed(client, ctx):
    iid = _inst(ctx)
    with ctx.lock:
        docs_repo.save_note(ctx.conn, iid, "<p>我的笔记：自有内容</p>")
    cid = _conv(ctx, iid)
    mid = _answer(ctx, cid, "<b>营业收入</b>为 120 亿元[1]。")
    r = client.post(f"/api/chat/messages/{mid}/save-note", json={})
    assert r.status_code == 200, r.text
    ingest.join_all()
    with ctx.lock:
        html = docs_repo.get_note(ctx.conn, iid)["html"]
        bodies = [row["body"] for row in ctx.conn.execute("SELECT body FROM library_chunks")]
    assert html.startswith("<p>我的笔记：自有内容</p>")
    assert f'<section data-source="ai" data-message="{mid}">' in html
    assert "&lt;b&gt;营业收入&lt;/b&gt;" in html and "<b>" not in html
    assert any("自有内容" in b for b in bodies)  # the user's own note is indexed
    assert not any("营业收入" in b for b in bodies)  # the AI section is not
    # saving the same message again does not duplicate the section
    client.post(f"/api/chat/messages/{mid}/save-note", json={})
    with ctx.lock:
        assert docs_repo.get_note(ctx.conn, iid)["html"].count("data-message=") == 1


def test_save_note_needs_instrument(client, ctx):
    cid = _conv(ctx)
    mid = _answer(ctx, cid)
    r = client.post(f"/api/chat/messages/{mid}/save-note", json={})
    assert r.status_code == 422 and "标的" in r.json()["message"]


def test_archive_entry_kind_chat(client, ctx):
    cid = _conv(ctx)
    mid = _answer(ctx, cid)
    r = client.post(f"/api/chat/messages/{mid}/archive", json={})
    assert r.status_code == 200
    with ctx.lock:
        row = ctx.conn.execute("SELECT * FROM library_archive").fetchone()
    assert row["kind"] == "chat" and row["ref"] == f"{cid}:{mid}"
    payload = json.loads(row["payload_json"])
    assert payload["text"] == "营业收入为 120 亿元[1]。" and payload["title"]
    assert payload["citations"][0]["id"] == 1 and "text" not in payload["citations"][0]
    client.post(f"/api/chat/messages/{mid}/archive", json={})
    with ctx.lock:
        assert ctx.conn.execute("SELECT COUNT(*) FROM library_archive").fetchone()[0] == 1


def test_export_endpoint_writes_docx_and_pdf(client, ctx):
    cid = _conv(ctx)
    mid = _answer(ctx, cid)
    docx = ctx.data_root / "out.docx"
    r = client.post(f"/api/chat/messages/{mid}/export", json={"format": "docx", "dest": str(docx)})
    assert r.status_code == 200 and r.json()["path"] == str(docx)
    assert "年报" in "\n".join(p.text for p in Document(str(docx)).paragraphs)
    pdf = ctx.data_root / "out.pdf"
    r = client.post(f"/api/chat/messages/{mid}/export", json={"format": "pdf", "dest": str(pdf)})
    assert r.status_code == 200 and pdf.read_bytes().startswith(b"%PDF")


def test_export_dest_validation(client, ctx, monkeypatch):
    cid = _conv(ctx)
    mid = _answer(ctx, cid)
    url = f"/api/chat/messages/{mid}/export"
    assert client.post(url, json={"format": "docx", "dest": "out.docx"}).status_code == 422
    assert client.post(url, json={"format": "docx", "dest": str(ctx.data_root / "o.pdf")}).status_code == 422
    assert client.post(url, json={"format": "docx", "dest": str(ctx.data_root / "no" / "o.docx")}).status_code == 422
    assert client.post(url, json={"format": "txt", "dest": str(ctx.data_root / "o.txt")}).status_code == 422
    monkeypatch.setattr(export_mod, "FONT_DIR", ctx.data_root)
    r = client.post(url, json={"format": "pdf", "dest": str(ctx.data_root / "o.pdf")})
    assert r.status_code == 422 and "找不到中文字体" in r.json()["message"]


def test_upload_into_conversation_adds_to_context(client, ctx):
    iid = _inst(ctx)
    cid = _conv(ctx, iid)
    files = {"file": ("年报.txt", io.BytesIO("营业收入同比增长百分之十二。".encode()))}
    r = client.post(f"/api/chat/conversations/{cid}/upload", files=files)
    assert r.status_code == 200, r.text
    ingest.join_all()
    item_id = r.json()["item_id"]
    assert item_id in r.json()["context"]["items"]
    with ctx.lock:
        assert lib.get_item(ctx.conn, item_id)["instrument_id"] == iid
        assert item_id in chat_repo.get_conversation(ctx.conn, cid)["context"]["items"]
    bad = client.post(f"/api/chat/conversations/{cid}/upload",
                      files={"file": ("a.exe", io.BytesIO(b"MZ\x00\x00binary"))})
    assert bad.status_code == 422 and bad.json()["message"] == "不支持的文件类型"
    files = {"file": ("年报.txt", io.BytesIO(b"x"))}
    assert client.post("/api/chat/conversations/999/upload", files=files).status_code == 404


def test_export_rejects_unc_path(client, ctx):
    cid = _conv(ctx)
    mid = _answer(ctx, cid)
    r = client.post(f"/api/chat/messages/{mid}/export",
                    json={"format": "docx", "dest": "\\\\host\\share\\out.docx"})
    assert r.status_code == 422 and "网络" in r.json()["message"]


def test_export_existing_file_needs_overwrite(client, ctx):
    cid = _conv(ctx)
    mid = _answer(ctx, cid)
    dest = ctx.data_root / "out.docx"
    dest.write_bytes(b"old")
    url = f"/api/chat/messages/{mid}/export"
    r = client.post(url, json={"format": "docx", "dest": str(dest)})
    assert r.status_code == 409 and r.json()["message"] == "文件已存在，确认后覆盖"
    assert dest.read_bytes() == b"old"
    r = client.post(url, json={"format": "docx", "dest": str(dest), "overwrite": True})
    assert r.status_code == 200 and dest.read_bytes() != b"old"
    assert [p.name for p in ctx.data_root.glob("out.docx*")] == ["out.docx"]


def test_export_failed_write_leaves_no_partial_file(client, ctx, monkeypatch):
    cid = _conv(ctx)
    mid = _answer(ctx, cid)
    dest = ctx.data_root / "out.docx"

    def boom(src, dst):
        raise OSError(13, "拒绝访问")

    monkeypatch.setattr(export_mod.os, "replace", boom)
    r = client.post(f"/api/chat/messages/{mid}/export", json={"format": "docx", "dest": str(dest)})
    assert r.status_code == 422
    assert not dest.exists() and list(ctx.data_root.glob("out.docx*")) == []


def test_second_ask_while_running_is_409(keyed, client, monkeypatch):
    import threading
    gate = threading.Event()

    def slow(ctx, cid, question, emit):
        gate.wait(5)
        emit({"type": "done"})

    monkeypatch.setattr(chat_api.chat_service, "ask", slow)
    cid = _conv(keyed)
    chat_api._start_ask(keyed, cid, "第一个")
    r = client.post(f"/api/chat/conversations/{cid}/ask", json={"question": "第二个"})
    assert r.status_code == 409 and r.json()["message"] == "上一个问题还在回答中，请稍候"
    other = _conv(keyed)  # another conversation is not blocked
    chat_api._start_ask(keyed, other, "并行")
    gate.set()
    chat_api.join_all()
    chat_api._start_ask(keyed, cid, "第三个")  # finished: allowed again
    chat_api.join_all()


def test_ask_question_validation(client, ctx):
    cid = _conv(ctx)
    url = f"/api/chat/conversations/{cid}/ask"
    r = client.post(url, json={"question": "   "})
    assert r.status_code == 422 and "不能为空" in r.json()["message"]
    r = client.post(url, json={"question": "问" * 4001})
    assert r.status_code == 422 and "4000" in r.json()["message"]


def test_append_ai_note_dedupes_by_attribute_not_raw_string(ctx):
    iid = _inst(ctx)
    with ctx.lock:
        # the editor may re-serialise the section with a different attribute order / spacing
        docs_repo.save_note(ctx.conn, iid, '<p>自有</p><section data-message="7"  data-source="ai">'
                                           '<p>旧回答</p></section>')
        assert docs_repo.append_ai_note(ctx.conn, iid, "新回答", 7) is False
        assert docs_repo.append_ai_note(ctx.conn, iid, "别的回答", 8) is True
        html = docs_repo.get_note(ctx.conn, iid)["html"]
    assert html.count("data-message=") == 2 and "新回答" not in html


@pytest.mark.parametrize("path", ["save-note", "archive"])
def test_save_aborts_when_workspace_switched(client, ctx, monkeypatch, path):
    iid = _inst(ctx)
    cid = _conv(ctx, iid)
    mid = _answer(ctx, cid)
    real = chat_api._citations

    def switching(message):
        monkeypatch.setattr(ctx, "workspace_id", "另一个工作空间")
        return real(message)

    monkeypatch.setattr(chat_api, "_citations", switching)
    r = client.post(f"/api/chat/messages/{mid}/{path}", json={})
    assert r.status_code == 409 and r.json()["message"] == "工作空间已切换，已放弃保存"
    monkeypatch.undo()
    with ctx.lock:
        assert docs_repo.get_note(ctx.conn, iid) is None
        assert ctx.conn.execute("SELECT COUNT(*) FROM library_archive").fetchone()[0] == 0


def test_check_accepts_comma_citations_and_keeps_offsets(client, ctx):
    cid = _conv(ctx)
    mid = _answer(ctx, cid, "占位。")
    text = "营业收入为 120 亿元[1,1,1]，利润 99 亿元[1]。"
    r = client.post(f"/api/chat/messages/{mid}/check", json={"content": text}).json()
    assert [u["raw"] for u in r["unverified"]] == ["99 亿元"]
    u = r["unverified"][0]
    assert text[u["start"]:u["end"]] == "99 亿元"


def test_check_normalizes_citations_and_maps_offsets(client, ctx):
    cid = _conv(ctx)
    sources = [dict(SOURCE, id=i, text=t) for i, t in
               ((1, "收入 10 亿元"), (2, "收入 10 亿元"), (3, "利润 20 亿元"), (4, "利润 20 亿元"))]
    mid = _answer(ctx, cid, "占位。", sources=sources)
    # the only citations are rewritten brackets; 30 亿元 has none, 40 亿元 cites a source without it
    text = "A 10 亿元[1,2]，B 20 亿元[3-4]。C 30 亿元。D 40 亿元【1】"
    r = client.post(f"/api/chat/messages/{mid}/check", json={"content": text}).json()
    assert [u["raw"] for u in r["unverified"]] == ["30 亿元", "40 亿元"]
    for u in r["unverified"]:
        assert text[u["start"]:u["end"]] == u["raw"]


def test_normalize_citations_mapped_offsets():
    from panel.ai import guard as g
    text = "x[1,2]y[3-4]z【5】"
    out, back = g.normalize_citations_mapped(text)
    assert out == "x[1][2]y[3][4]z[5]"
    assert len(back) == len(out) + 1
    for ch in "xyz":
        assert text[back[out.index(ch)]] == ch
    assert back[len(out)] == len(text)


def test_question_title_marks_truncation(ctx):
    cid = _conv(ctx)
    long_q = "一" * 30 + "？"
    with ctx.lock:
        chat_repo.add_message(ctx.conn, cid, "user", long_q)
        mid = chat_repo.add_message(ctx.conn, cid, "assistant", "答")
        chat_repo.add_message(ctx.conn, cid, "user", "二" * 30)
        mid2 = chat_repo.add_message(ctx.conn, cid, "assistant", "答")
        conv = chat_repo.get_conversation(ctx.conn, cid)
    t = chat_api._question_title(ctx, {"id": mid, "conversation_id": cid}, conv)
    assert len(t) == 30 and t == "一" * 29 + "…"
    t2 = chat_api._question_title(ctx, {"id": mid2, "conversation_id": cid}, conv)
    assert t2 == "二" * 30
