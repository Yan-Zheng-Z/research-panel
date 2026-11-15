import numpy as np

from panel.library import embed, search
from panel.library import repo as lib

M = "fake-trigram"


def _inst(conn, code="600519", name="贵州茅台"):
    cur = conn.execute("INSERT INTO instruments (kind, code, name) VALUES ('stock',?,?)", (code, name))
    conn.commit()
    return cur.lastrowid


def _add(conn, bodies, *, ref, title="文档", status="indexed", model=M, vec=True, **kw):
    f = dict(kind="upload", title=title, origin="raw", origin_ref=ref, status="pending")
    f.update(kw)
    iid, _ = lib.upsert_item(conn, **f)
    ids = lib.replace_chunks(
        conn, iid, [{"header": title, "body": b, "block_kind": "text"} for b in bodies])
    if vec:
        vecs = embed.get_embedder().embed([title + "\n" + b for b in bodies])
        lib.put_vectors(conn, model, [(c, embed.to_blob(v)) for c, v in zip(ids, vecs)])
    lib.set_status(conn, iid, status)
    return iid, ids


def test_rrf_finds_exact_code_missed_by_vector(conn):
    iid, ids = _add(conn, ["合同编号 ZX-20251107-88 已签署"], ref="a", vec=False)
    # 40 chunks similar to the query vector push the exact-code chunk out of the vector top 30
    _add(conn, [f"宏观经济走势与利率第{i}段" for i in range(40)], ref="b")
    lib.put_vectors(conn, M, [(ids[0], embed.to_blob(np.eye(512, dtype=np.float32)[0]))])
    q = embed.get_embedder().embed(["宏观经济走势与利率"])[0]
    where, args = search._filters(None, None, None, None, None)
    assert ids[0] not in search._vector_path(conn, M, q, where, args)
    assert search._keyword_path(conn, "ZX-20251107-88", where, args) == [ids[0]]
    res = search.search(conn, "ZX-20251107-88", model=M, query_vec=q)
    assert ids[0] in [c["chunk_id"] for c in res["chunks"]][:2]
    top = res["chunks"][0]
    assert top["item_id"] in {iid} | {c["item_id"] for c in res["chunks"]} and top["score"] > 0
    assert set(top) >= {"chunk_id", "item_id", "title", "header", "body", "page",
                        "kind", "doc_date", "ocr", "score"}


def test_fts_syntax_in_query_never_raises(conn):
    _add(conn, ["内容 a b NEAR x*y"], ref="a")
    for q in ("*", "NEAR", "-", "(", "NEAR(a b)", "a OR b", "x*y", "\"", "a AND NOT b", "^abc"):
        search.search(conn, q, model=M)


def test_ai_generated_items_never_returned(conn):
    _add(conn, ["茅台营收增长"], ref="ok")
    _add(conn, ["茅台营收增长 AI 摘要"], ref="ai", ai_generated=1)
    _add(conn, ["茅台营收增长 失败条目"], ref="bad", status="failed")
    _add(conn, ["茅台营收增长 排队条目"], ref="pend", status="pending")
    conn.execute("INSERT INTO library_archive (kind, ref, title, archived_at, payload_json) "
                 "VALUES ('x','1','茅台营收增长','2026-01-01','{}')")
    conn.commit()
    res = search.search(conn, "茅台营收增长", model=M)
    assert {c["body"] for c in res["chunks"]} == {"茅台营收增长"}


def test_filters_by_instrument_kind_date(conn):
    a, b = _inst(conn), _inst(conn, "000001", "平安银行")
    _add(conn, ["利润同比增长"], ref="1", instrument_id=a, kind="research",
         doc_date="2026-03-01", industry="白酒")
    _add(conn, ["利润同比增长"], ref="2", instrument_id=b, kind="news", doc_date="2026-05-01")
    _add(conn, ["利润同比增长"], ref="3", instrument_id=a, kind="news", doc_date="2025-01-01")

    def got(**k):
        return {c["item_id"] for c in search.search(conn, "利润同比", model=M, **k)["chunks"]}

    assert len(got()) == 3
    assert len(got(instrument_id=a)) == 2
    assert len(got(kinds=["news"])) == 2
    assert len(got(instrument_id=a, kinds=["news"])) == 1
    assert len(got(date_from="2026-01-01")) == 2
    assert len(got(date_to="2025-12-31")) == 1
    assert len(got(industry="白酒")) == 1


def test_short_query_uses_like(conn):
    _, ids = _add(conn, ["茅台 100% 增长", "其他 内容"], ref="a")
    res = search.search(conn, "茅台", model=M)  # 2 chars: trigram cannot match, LIKE does
    assert ids[0] in [c["chunk_id"] for c in res["chunks"]]
    # % is escaped, not a wildcard (keyword path alone)
    where, args = search._filters(None, None, None, None, None)
    assert search._keyword_path(conn, "%", where, args) == [ids[0]]
    # quotes never break the MATCH syntax
    assert search._keyword_path(conn, 'a"b"c', where, args) == []
    search.search(conn, '"', model=M)


def test_facts_ranked_first(conn):
    iid, ids = _add(conn, ["营业收入 100 亿元"], ref="a")
    other, _ = _add(conn, ["完全无关的话题"], ref="b")
    lib.add_facts(conn, iid, "m", [{"chunk_id": ids[0], "metric": "营业收入", "value": "100",
                                    "unit": "亿元", "quote": "营业收入 100 亿元"}])
    lib.add_facts(conn, other, "m", [{"metric": "x", "value": "1", "quote": "q"}])
    res = search.search(conn, "营业收入", model=M, limit=1)
    assert list(res)[0] == "facts"
    assert [f["metric"] for f in res["facts"]] == ["营业收入"]
    assert res["chunks"][0]["item_id"] == iid


def test_empty_query_returns_nothing(conn):
    _add(conn, ["内容"], ref="a")
    assert search.search(conn, "   ", model=M) == {"facts": [], "chunks": []}


def test_search_ctx_embeds_outside_lock_and_uses_index_model(ctx, conn, monkeypatch):
    from panel import settings_store

    _add(conn, ["贵州茅台营收增长"], ref="a")
    assert search.index_model(conn) == embed.MODEL_ID
    settings_store.set_many(conn, {"library.index_model": M})
    seen = []
    real = embed.embed_query
    monkeypatch.setattr(embed, "embed_query", lambda t: (seen.append(ctx.lock._is_owned()), real(t))[1])
    res = search.search_ctx(ctx, "贵州茅台营收增长")
    assert seen == [False] and len(res["chunks"]) == 1


def test_keyword_path_splits_chinese_question_into_terms(conn):
    _, both = _add(conn, ["贵州茅台2025年三季度营业收入为 398 亿元，同比增长。"], ref="a", vec=False)
    _, one = _add(conn, ["贵州茅台召开股东大会。"], ref="b", vec=False)
    _add(conn, ["平安银行发布公告。"], ref="c", vec=False)
    where, args = search._filters(None, None, None, None, None)
    got = search._keyword_path(conn, "请问贵州茅台 2025年三季度的营业收入是多少？", where, args)
    assert got[0] == both[0]  # the chunk with both terms ranks first
    assert one[0] in got
    assert len(got) == 2


def test_keyword_terms_rules():
    terms = search._terms("贵州茅台，2025年三季度？毛利 x 的")
    assert terms == ["贵州茅台", "2025年三季度", "毛利"]


def test_search_limits_to_dd_subject_ids(conn):
    from panel.dd import repo as dd
    s1 = dd.create_subject(conn, kind="manager", name="甲管理人")["id"]
    s2 = dd.create_subject(conn, kind="manager", name="乙管理人")["id"]
    a, _ = _add(conn, ["利润同比增长"], ref="1", dd_subject_id=s1)
    b, _ = _add(conn, ["利润同比增长"], ref="2", dd_subject_id=s2)
    c, _ = _add(conn, ["利润同比增长"], ref="3")

    def got(**k):
        return {x["item_id"] for x in search.search(conn, "利润同比", model=M, **k)["chunks"]}

    assert got() == {a, b, c}
    assert got(dd_subject_ids=[s1]) == {a}
    assert got(dd_subject_ids=[s1, s2]) == {a, b}


def test_search_excludes_dd_roles(conn):
    a, _ = _add(conn, ["利润同比增长"], ref="1")
    b, _ = _add(conn, ["利润同比增长"], ref="2", dd_role="nav")
    c, _ = _add(conn, ["利润同比增长"], ref="3", dd_role="custody")
    d, _ = _add(conn, ["利润同比增长"], ref="4", dd_role="other")

    def got(**k):
        return {x["item_id"] for x in search.search(conn, "利润同比", model=M, **k)["chunks"]}

    assert got() == {a, b, c, d}
    assert got(exclude_dd_roles=["nav", "custody"]) == {a, d}
    assert got(exclude_dd_roles=[]) == {a, b, c, d}
