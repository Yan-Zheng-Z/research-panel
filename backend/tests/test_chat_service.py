"""Grounded Q&A: live deltas, post-stream verification, errors as events, history summary."""

import pytest

from panel import clock, secrets, settings_store
from panel.chat import repo as chat_repo
from panel.chat import service as chat_service
from panel.library import embed, search
from panel.library import repo as lib
from panel.llm import client as llm_client
from panel.llm.client import ChatResult, estimate_messages


@pytest.fixture
def keyed(ctx, fake_keyring):
    ctx.ensure_connection()
    with ctx.lock:
        secrets.set_api_key(ctx.workspace_id, "sk-test-000000000000")
    return ctx


def _item(conn, bodies, *, ref, title="资料", ocr=False, page=None):
    iid, _ = lib.upsert_item(conn, kind="upload", title=title, origin="raw", origin_ref=ref,
                             status="pending")
    ids = lib.replace_chunks(conn, iid, [
        {"header": title, "body": b, "block_kind": "text", "ocr": ocr, "page": page} for b in bodies])
    vecs = embed.get_embedder().embed([title + "\n" + b for b in bodies])
    lib.put_vectors(conn, search.index_model(conn), [(c, embed.to_blob(v)) for c, v in zip(ids, vecs)])
    lib.set_status(conn, iid, "indexed")
    return iid


def _conv(ctx, **context):
    with ctx.lock:
        cid = chat_repo.create_conversation(ctx.conn, None, "测试")
        if context:
            chat_repo.set_context(ctx.conn, cid, context)
    return cid


class FakeModel:
    """Streams ``answer`` through on_live in two pieces; records every call's messages."""

    def __init__(self, answer="好的。", summary="早先讨论了茅台的估值。"):
        self.answer = answer
        self.summary = summary
        self.calls: list[list[dict]] = []

    def __call__(self, settings, api_key, messages, **kwargs):
        self.calls.append(messages)
        text = self.summary if "摘要" in messages[0]["content"] and "压缩" in messages[0]["content"] \
            else self.answer
        on_live = kwargs.get("on_live")
        if on_live is not None:
            half = len(text) // 2
            on_live(text[:half])
            on_live(text[half:])
        return ChatResult(text=text, model="deepseek-flash", served_model="deepseek-flash",
                          prompt_tokens=100, completion_tokens=20)


def _ask(ctx, cid, question):
    events: list[dict] = []
    out = chat_service.ask(ctx, cid, question, events.append)
    return out, events


def test_unverified_numbers_removed_after_stream(keyed, monkeypatch):
    with keyed.lock:
        _item(keyed.conn, ["2025年营业收入为 120 亿元，同比增长 8%。"], ref="a", title="年报摘要")
    model = FakeModel("营业收入为 120 亿元[1]，净利润 99 亿元[1]。")
    monkeypatch.setattr(llm_client, "chat", model)
    cid = _conv(keyed)
    out, events = _ask(keyed, cid, "营业收入是多少")

    live = "".join(e["text"] for e in events if e["type"] == "delta")
    assert "99" in live  # streamed as-is first
    done = events[-1]
    assert done["type"] == "done" and out == done
    assert "120 亿元[1]" in done["text"]
    assert "99" not in done["text"]
    assert done["deleted"] == 1
    assert done["prompt_tokens"] == 100 and done["completion_tokens"] == 20
    with keyed.lock:
        msgs = chat_repo.messages(keyed.conn, cid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["content"] == done["text"] and msgs[1]["deleted_count"] == 1
    assert msgs[1]["id"] == done["message_id"]
    # the stored sources carry enough to re-check the message later
    assert any("120 亿元" in (s.get("text") or "") for s in msgs[1]["sources"]["sources"])
    assert msgs[1]["sources"]["omitted"] == 0 and done["omitted"] == 0


def test_no_hits_answer_says_insufficient(keyed, monkeypatch):
    model = FakeModel("营业收入 500 亿元。")
    monkeypatch.setattr(llm_client, "chat", model)
    cid = _conv(keyed)
    out, events = _ask(keyed, cid, "这家公司去年的营业收入是多少")
    assert model.calls == []  # nothing to ground an answer on: no model call
    assert out["type"] == "done"
    assert "资料不足，建议补充" in out["text"]
    assert not any(ch.isdigit() for ch in out["text"])
    assert out["citations"] == []


def test_chat_without_key_returns_clear_error(ctx, fake_keyring, monkeypatch):
    ctx.ensure_connection()
    with ctx.lock:
        _item(ctx.conn, ["营业收入为 120 亿元。"], ref="a")
    cid = _conv(ctx)
    out, events = _ask(ctx, cid, "营业收入")  # no key set: the real client refuses before HTTP
    assert events == [out]
    assert out["type"] == "error" and "API Key" in out["message"]
    with ctx.lock:
        roles = [m["role"] for m in chat_repo.messages(ctx.conn, cid)]
    assert roles == ["user"]

    # daily cap reached: also an event, never an exception
    with ctx.lock:
        secrets.set_api_key(ctx.workspace_id, "sk-test-000000000000")
        settings_store.set_many(ctx.conn, {"llm.daily_token_cap": 1000})
        ctx.conn.execute(
            "INSERT INTO llm_usage (at, scene, model, prompt_tokens, completion_tokens, estimated,"
            " cached) VALUES (?, 's', 'deepseek-flash', 900, 200, 0, 0)",
            (clock.stamp(),),
        )
        ctx.conn.commit()
    monkeypatch.setattr(llm_client, "chat", FakeModel())
    out, events = _ask(ctx, cid, "营业收入")
    assert out["type"] == "error" and "token 上限" in out["message"]


def test_history_compressed_over_budget(keyed, monkeypatch):
    with keyed.lock:
        _item(keyed.conn, ["茅台市盈率 21 倍。"], ref="a")
    cid = _conv(keyed)
    old_marker = "最早的问题标记"
    with keyed.lock:
        for i in range(12):
            q = (old_marker if i == 0 else f"第{i}轮问题") + "很长" * 600
            chat_repo.add_message(keyed.conn, cid, "user", q)
            chat_repo.add_message(keyed.conn, cid, "assistant", "回答" * 600)
    model = FakeModel("市盈率 21 倍[1]。", summary="早先讨论了茅台的估值。")
    monkeypatch.setattr(llm_client, "chat", model)
    out, _ = _ask(keyed, cid, "市盈率多少")
    assert out["type"] == "done"
    assert len(model.calls) == 2  # summary, then the answer
    answer_messages = model.calls[-1]
    sent = "\n".join(m["content"] for m in answer_messages)
    assert "早先讨论了茅台的估值。" in sent
    assert old_marker not in sent
    history = answer_messages[1:-1]
    assert estimate_messages(history) <= chat_service.HISTORY_BUDGET
    with keyed.lock:
        msgs = chat_repo.messages(keyed.conn, cid)
    assert sum(1 for m in msgs if m["role"] == "summary") == 1
    assert sum(1 for m in msgs if m["role"] in ("user", "assistant")) == 12 * 2 + 2  # all kept

    # the next question reuses the stored summary instead of summarizing again
    model.calls.clear()
    _ask(keyed, cid, "再说一次市盈率")
    assert len(model.calls) == 1


def test_ocr_source_flagged_in_citations(keyed, monkeypatch):
    with keyed.lock:
        iid = _item(keyed.conn, ["扫描件：毛利率 91.5%。"], ref="scan", title="扫描年报", ocr=True,
                    page=7)
    monkeypatch.setattr(llm_client, "chat", FakeModel("毛利率为 91.5%[1]。"))
    cid = _conv(keyed)
    out, _ = _ask(keyed, cid, "毛利率")
    assert out["type"] == "done"
    assert out["deleted"] == 0
    [cite] = out["citations"]
    assert cite["id"] == 1 and cite["ocr"] is True
    assert cite["page"] == 7 and cite["item_id"] == iid and cite["title"] == "扫描年报"


def test_omitted_sources_reported(keyed, monkeypatch):
    with keyed.lock:
        big = _item(keyed.conn, [f"第{i}段：光伏组件价格" + "很长的资料内容" * 150 for i in range(40)],
                    ref="big")
    monkeypatch.setattr(llm_client, "chat", FakeModel("好的。"))
    cid = _conv(keyed, items=[big])  # 40 chunks, about 28k tokens: more than CHAT_BUDGET
    out, _ = _ask(keyed, cid, "光伏组件价格")
    assert out["type"] == "done"
    assert out["omitted"] > 0
    with keyed.lock:
        stored = chat_repo.messages(keyed.conn, cid)[-1]["sources"]
    assert stored["omitted"] == out["omitted"]
    assert len(stored["sources"]) + out["omitted"] == 40


def test_internal_error_becomes_event(keyed, monkeypatch, caplog):
    with keyed.lock:
        _item(keyed.conn, ["营业收入为 120 亿元。"], ref="a")

    def broken(*args, **kwargs):
        raise RuntimeError("秘密的内部细节")

    monkeypatch.setattr(search, "search_ctx", broken)
    monkeypatch.setattr(llm_client, "chat", FakeModel())
    cid = _conv(keyed)
    with caplog.at_level("DEBUG"):
        out, events = _ask(keyed, cid, "营业收入")
    assert events == [out]
    assert out == {"type": "error", "message": "生成回答时出错，请稍后重试"}
    assert "秘密的内部细节" not in caplog.text and "营业收入" not in caplog.text
    with keyed.lock:
        assert [m["role"] for m in chat_repo.messages(keyed.conn, cid)] == ["user"]


def test_missing_embedding_model_skips_library_and_keeps_answering(keyed, monkeypatch):
    with keyed.lock:
        item = _item(keyed.conn, ["2025年营业收入为 120 亿元。"], ref="a", title="年报")

    def missing(*args, **kwargs):
        raise embed.ModelMissing("向量模型文件缺失，请重新安装")

    monkeypatch.setattr(search, "search_ctx", missing)
    model = FakeModel("营业收入为 120 亿元[1]。")
    monkeypatch.setattr(llm_client, "chat", model)
    cid = _conv(keyed, items=[item])  # a manually added item still grounds the answer
    out, events = _ask(keyed, cid, "营业收入是多少")
    assert out["type"] == "done" and events[-1] == out
    assert out["warnings"] == ["向量模型文件缺失，本次未检索资料库"]
    assert "120 亿元[1]" in out["text"] and len(model.calls) == 1
    # without the problem there is no warning
    monkeypatch.setattr(search, "search_ctx", lambda *a, **k: {"facts": [], "chunks": []})
    out2, _ = _ask(keyed, cid, "营业收入是多少")
    assert out2["type"] == "done" and out2["warnings"] == []


def test_chat_verified_accepts_comma_citations():
    from panel.ai import guard
    sources = [
        guard.Source(1, "news", "年报", None, "公司营收18.6亿元。"),
        guard.Source(2, "news", "快讯", None, "同比增长23.4%。"),
    ]
    text, deleted = chat_service._verified("营收18.6亿元，同比增长23.4%[1, 2]。", sources)
    assert "18.6亿元" in text and "23.4%" in text
    assert deleted == 0
