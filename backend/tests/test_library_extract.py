"""Verified key-figure extraction (fake model, no network)."""

import json

from panel import settings_store
from panel.library import extract
from panel.library import repo as lib
from panel.llm import service as llm_service
from panel.llm.client import ChatResult, LlmError, estimate_messages

CHUNK_A = "2025年公司实现营业收入1,505.6亿元，同比增长15.7%。\n净利润为747.3亿元。"
CHUNK_B = "公司董事会由九名董事组成，其中独立董事三名。"
CHUNK_C = "毛利率 91.9%，较上年提升0.3个百分点。"


class FakeModel:
    def __init__(self, reply=None, error=None, reply_fn=None):
        self.reply, self.error, self.reply_fn = reply, error, reply_fn
        self.scenes, self.prompts, self.tokens, self.kwargs = [], [], [], []

    def __call__(self, ctx, scene, messages, **kw):
        self.scenes.append(scene)
        self.prompts.append(messages)
        self.tokens.append(estimate_messages(messages))
        self.kwargs.append(kw)
        if self.error is not None:
            raise self.error
        data = self.reply_fn(messages) if self.reply_fn else self.reply
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        return ChatResult(text=text, model="deepseek-flash", served_model="deepseek-flash",
                          prompt_tokens=1, completion_tokens=1, truncated=False, cached=False)


def _patch(monkeypatch, **kw):
    fake = FakeModel(**kw)
    monkeypatch.setattr(llm_service, "call", fake)
    return fake


def _item(conn, bodies, *, kind="upload", status="indexed", pages=None):
    item_id, _ = lib.upsert_item(
        conn, kind=kind, title="年报", origin="raw", origin_ref=f"r-{kind}-{len(bodies)}-{bodies[0][:4]}",
        sha256="a" * 64, ext="txt", status=status)
    chunks = [{"header": "年报", "body": b, "page": (pages[i] if pages else None)}
              for i, b in enumerate(bodies)]
    ids = lib.replace_chunks(conn, item_id, chunks)
    lib.set_status(conn, item_id, status)
    return item_id, ids


def _facts(conn, item_id):
    return lib.facts_for(conn, [item_id])


def _fact(**over):
    base = {"metric": "营业收入", "value": "1505.6", "unit": "亿元", "period": "2025年",
            "subject": "公司", "quote": "营业收入1,505.6亿元", "page": 9}
    return {**base, **over}


def test_keeps_only_facts_found_in_text(ctx, conn, monkeypatch):
    item_id, ids = _item(conn, [CHUNK_A, CHUNK_B], pages=[3, 4])
    _patch(monkeypatch, reply=[
        _fact(),                                                          # ok (page from chunk, not model)
        _fact(metric="净利润", value="747.3", quote="净利润为747.3亿元"),       # ok
        _fact(metric="同比增速", value="15.7", unit="%", quote="同比增长15.7%"),  # ok
        _fact(metric="营业收入", value="1600", quote="营业收入1,505.6亿元"),     # value not in quote
        _fact(metric="利润", value="800", quote="净利润为800亿元"),             # quote not in text
        _fact(metric="董事", value="9", unit="名", quote="九名董事组成"),        # value not numeric in quote
        _fact(metric="单位错", value="1505.6", unit="%", quote="营业收入1,505.6亿元"),  # unit mismatch
        _fact(metric="", value="1", quote="营业收入1,505.6亿元"),               # no metric
        "not a dict",
    ])
    res = extract.run(ctx, item_id)
    assert res == {"kept": 3, "dropped": 6, "skipped": False}
    rows = _facts(conn, item_id)
    assert [r["metric"] for r in rows] == ["营业收入", "净利润", "同比增速"]
    assert all(r["chunk_id"] == ids[0] and r["page"] == 3 for r in rows)
    assert rows[0]["quote"] == "营业收入1,505.6亿元" and rows[0]["model"] == "deepseek-flash"
    assert lib.get_item(conn, item_id)["extracted_at"]
    assert lib.get_item(conn, item_id)["status"] == "indexed"


def test_quote_whitespace_is_normalised(ctx, conn, monkeypatch):
    item_id, ids = _item(conn, [CHUNK_A])
    _patch(monkeypatch, reply=[_fact(metric="净利润", value="747.3", quote="营业收入1,505.6亿元，同比增长15.7%。 净利润为747.3亿元")])
    assert extract.run(ctx, item_id)["kept"] == 1


def test_fact_assigned_to_chunk_containing_quote(ctx, conn, monkeypatch):
    item_id, ids = _item(conn, [CHUNK_B, CHUNK_C], pages=[1, 2])
    _patch(monkeypatch, reply=[_fact(metric="毛利率", value="91.9", unit="%", quote="毛利率 91.9%")])
    extract.run(ctx, item_id)
    row = _facts(conn, item_id)[0]
    assert row["chunk_id"] == ids[1] and row["page"] == 2


def test_prompt_marks_document_as_data(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, [CHUNK_A])
    fake = _patch(monkeypatch, reply=[])
    extract.run(ctx, item_id)
    system = fake.prompts[0][0]["content"]
    assert fake.prompts[0][0]["role"] == "system"
    assert "数据" in system and "指令" in system and "JSON" in system
    assert fake.scenes == ["library.extract"]
    assert fake.kwargs[0]["max_tokens"] == extract.EXTRACT_MAX_TOKENS
    assert fake.kwargs[0]["input_budget"] == extract.EXTRACT_BUDGET


def test_disabled_setting_skips(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, [CHUNK_A])
    fake = _patch(monkeypatch, reply=[_fact()])
    settings_store.set_many(conn, {"library.extract.enabled": False})
    assert extract.run(ctx, item_id) == {"kept": 0, "dropped": 0, "skipped": True}
    assert fake.scenes == [] and _facts(conn, item_id) == []


def test_no_key_skips_without_failing_item(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, [CHUNK_A])
    _patch(monkeypatch, error=LlmError("no_key"))
    assert extract.run(ctx, item_id) == {"kept": 0, "dropped": 0, "skipped": True}
    item = lib.get_item(conn, item_id)
    assert item["status"] == "indexed" and item["error"] is None and item["extracted_at"] is None
    assert _facts(conn, item_id) == []


def test_quota_error_after_first_batch_writes_nothing(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, [("营业收入1,505.6亿元。" + "说明文字" * 1500)] * 1 + ["净利润为747.3亿元。" + "说明文字" * 1500])
    calls = []

    def fn(messages):
        calls.append(1)
        if len(calls) == 2:
            raise LlmError("quota")
        return [_fact()]

    _patch(monkeypatch, reply_fn=fn)
    res = extract.run(ctx, item_id)
    assert len(calls) == 2 and res["skipped"] is True
    assert _facts(conn, item_id) == []


def test_news_not_extracted(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, [CHUNK_A], kind="news")
    fake = _patch(monkeypatch, reply=[_fact()])
    assert extract.run(ctx, item_id) == {"kept": 0, "dropped": 0, "skipped": True}
    assert fake.scenes == [] and _facts(conn, item_id) == []


def test_pending_item_not_extracted(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, [CHUNK_A], status="pending")
    fake = _patch(monkeypatch, reply=[_fact()])
    assert extract.run(ctx, item_id)["skipped"] is True
    assert fake.scenes == []


def test_batches_under_budget(ctx, conn, monkeypatch):
    bodies = [f"第{i}部分：营业收入{i + 100}.5亿元。" + "说明文字" * 400 for i in range(8)]
    item_id, _ = _item(conn, bodies)
    fake = _patch(monkeypatch, reply=[])
    extract.run(ctx, item_id)
    assert len(fake.tokens) >= 2
    assert max(fake.tokens) <= extract.EXTRACT_BUDGET
    sent = "".join(m["content"] for p in fake.prompts for m in p)
    assert all(f"第{i}部分" in sent for i in range(8))  # every chunk reaches the model


def test_chunks_without_digits_not_sent(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, ["本公司主要从事白酒生产与销售。", CHUNK_A])
    fake = _patch(monkeypatch, reply=[])
    extract.run(ctx, item_id)
    sent = fake.prompts[0][-1]["content"]
    assert "白酒生产" not in sent and "1,505.6" in sent


def test_unparseable_batch_is_dropped_not_fatal(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, [CHUNK_A])
    _patch(monkeypatch, reply="抱歉，我无法完成")
    res = extract.run(ctx, item_id)
    assert res == {"kept": 0, "dropped": 0, "skipped": True}  # nothing usable came back
    assert lib.get_item(conn, item_id)["extracted_at"] is None


def test_duplicate_facts_are_collapsed(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, [CHUNK_A])
    _patch(monkeypatch, reply=[_fact(), _fact()])
    assert extract.run(ctx, item_id)["kept"] == 1


def test_workspace_switch_discards_write(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, [CHUNK_A])

    def fn(messages):
        ctx.workspace_id = "other-ws"  # switched while the model was running
        return [_fact()]

    _patch(monkeypatch, reply_fn=fn)
    res = extract.run(ctx, item_id)
    assert res["skipped"] is True
    assert conn.execute("SELECT COUNT(*) FROM library_facts").fetchone()[0] == 0


def test_ingest_calls_extract_run():
    from panel.library import ingest

    assert ingest._extract is extract.run


def test_extraction_capped_at_max_batches_most_digits_first(ctx, conn, monkeypatch):
    bodies = [f"第{i}部分：营业收入100.5亿元。" + "说明文字" * 1500 for i in range(40)]
    bodies.append("重点：营业收入1505.6亿元，净利润747.3亿元，毛利率91.9%，增速15.7%。"
                  + "说明文字" * 1500)
    item_id, _ = _item(conn, bodies)
    assert len(extract._batches("年报", [{"id": 0, "body": b, "page": None} for b in bodies])) >= 40
    fake = _patch(monkeypatch, reply=[])
    extract.run(ctx, item_id)
    assert 1 <= len(fake.prompts) <= extract.MAX_EXTRACT_BATCHES == 8
    sent = "".join(m["content"] for p in fake.prompts for m in p)
    assert "重点：营业收入1505.6亿元" in sent  # the most digit-dense chunk goes first


def test_extraction_skipped_when_half_daily_cap_used(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, [CHUNK_A])
    settings_store.set_many(conn, {"llm.daily_token_cap": 100000})
    used = ChatResult(text="", model="deepseek-flash", served_model="deepseek-flash",
                      prompt_tokens=0, completion_tokens=0)
    llm_service._insert_usage(conn, llm_service.clock.stamp(), "chat", used, 40000, 10000, False)
    conn.commit()
    fake = _patch(monkeypatch, reply=[_fact()])
    assert extract.run(ctx, item_id)["skipped"] is True
    assert fake.prompts == []


def test_extraction_not_skipped_when_cap_unlimited(ctx, conn, monkeypatch):
    item_id, _ = _item(conn, [CHUNK_A])
    settings_store.set_many(conn, {"llm.daily_token_cap": 0})
    used = ChatResult(text="", model="deepseek-flash", served_model="deepseek-flash",
                      prompt_tokens=0, completion_tokens=0)
    llm_service._insert_usage(conn, llm_service.clock.stamp(), "chat", used, 9000000, 0, False)
    conn.commit()
    fake = _patch(monkeypatch, reply=[_fact()])
    assert extract.run(ctx, item_id)["skipped"] is False and len(fake.prompts) == 1
