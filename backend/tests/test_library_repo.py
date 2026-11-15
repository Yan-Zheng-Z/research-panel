import numpy as np

from panel.library import repo


def _item(conn, ref="a", origin="raw", **kw):
    f = dict(kind="upload", title="t", origin=origin, origin_ref=ref, status="pending")
    f.update(kw)
    return repo.upsert_item(conn, **f)


def _fts(conn, q):
    return [r[0] for r in conn.execute(
        "SELECT rowid FROM library_fts WHERE library_fts MATCH ?", (q,))]


def test_migration_011_tables_exist(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    for t in ("library_items", "library_item_events", "library_chunks", "library_fts",
              "library_vectors", "library_facts", "conversations", "chat_messages"):
        assert t in names
    conn.execute("INSERT INTO library_fts (rowid, body) VALUES (1, '贵州茅台一季度营收增长')")
    assert _fts(conn, "贵州茅台") == [1]


def test_upsert_item_dedupes_and_logs_event(conn):
    iid, new = _item(conn)
    assert new is True
    iid2, new2 = _item(conn)
    assert (iid2, new2) == (iid, False)
    n = conn.execute("SELECT COUNT(*) FROM library_item_events WHERE item_id=?", (iid,)).fetchone()[0]
    assert n == 1
    assert conn.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 1


def test_replace_chunks_updates_fts_and_drops_old_vectors(conn):
    iid, _ = _item(conn)
    old = repo.replace_chunks(
        conn, iid, [{"header": "h", "body": "旧内容贵州茅台", "block_kind": "text"}])
    repo.put_vectors(conn, "m", [(old[0], np.ones(4, dtype=np.float32).tobytes())])
    repo.add_facts(conn, iid, "m", [{"metric": "营收", "value": "1", "quote": "q"}])
    assert len(repo.facts_for(conn, [iid])) == 1
    assert repo.get_item(conn, iid)["extracted_at"] is not None
    new = repo.replace_chunks(
        conn, iid, [{"header": "h", "body": "新内容五粮液", "block_kind": "text"}])
    assert _fts(conn, "贵州茅台") == [] and _fts(conn, "五粮液") == new
    assert conn.execute("SELECT COUNT(*) FROM library_vectors").fetchone()[0] == 0
    assert repo.facts_for(conn, [iid]) == []
    assert repo.get_item(conn, iid)["extracted_at"] is None


def test_delete_raw_item_keeps_file_shared_by_other_item(conn, tmp_path):
    p = repo.raw_path(tmp_path, "abcdef", "pdf")
    p.parent.mkdir(parents=True)
    p.write_bytes(b"x")
    a, _ = _item(conn, "abcdef", sha256="abcdef", ext="pdf")
    b, _ = _item(conn, "other", sha256="abcdef", ext="pdf")
    repo.replace_chunks(conn, a, [{"body": "内容内容内容", "block_kind": "text"}])
    assert repo.delete_item(conn, tmp_path, a) is True
    assert p.exists()
    assert conn.execute("SELECT COUNT(*) FROM library_chunks").fetchone()[0] == 0
    assert _fts(conn, "内容内容内容") == []
    assert repo.delete_item(conn, tmp_path, b) is True
    assert not p.exists()
    assert repo.delete_item(conn, tmp_path, b) is False


def test_delete_dataset_item_leaves_source_table(conn, tmp_path):
    conn.execute(
        "INSERT INTO datasets (kind, code, dataset, payload_json, fetched_at, source) "
        "VALUES ('stock','600519','news','{}','2026-01-01T00:00:00','t')")
    conn.commit()
    iid, _ = _item(conn, "stock:600519:news", origin="dataset", kind="news")
    assert repo.delete_item(conn, tmp_path, iid) is True
    assert conn.execute("SELECT COUNT(*) FROM datasets").fetchone()[0] == 1
    assert repo.get_item(conn, iid) is None


def test_vectors_roundtrip_float32_512(conn):
    iid, _ = _item(conn)
    ids = repo.replace_chunks(
        conn, iid, [{"body": f"块{i}块{i}块", "block_kind": "text"} for i in range(3)])
    mat = np.random.default_rng(0).standard_normal((3, 512)).astype(np.float32)
    repo.put_vectors(conn, "bge", [(c, mat[i].tobytes()) for i, c in enumerate(ids)])
    got_ids, got = repo.vectors(conn, "bge")
    assert got_ids == ids and got.dtype == np.float32 and got.shape == (3, 512)
    assert np.array_equal(got, mat)
    sub_ids, sub = repo.vectors(conn, "bge", [ids[1]])
    assert sub_ids == [ids[1]] and np.array_equal(sub[0], mat[1])
    assert repo.vectors(conn, "other")[0] == []


def test_list_items_filters_by_dd_subject(conn):
    from panel.dd import repo as dd
    s1 = dd.create_subject(conn, kind="manager", name="甲管理人")["id"]
    s2 = dd.create_subject(conn, kind="manager", name="乙管理人")["id"]
    a, _ = _item(conn, "a", dd_subject_id=s1, dd_role="nav")
    b, _ = _item(conn, "b", dd_subject_id=s2, dd_role="custody")
    c, _ = _item(conn, "c")
    assert repo.get_item(conn, a)["dd_subject_id"] == s1
    assert repo.get_item(conn, a)["dd_role"] == "nav"
    assert {i["id"] for i in repo.list_items(conn, dd_subject_ids=[s1])} == {a}
    assert {i["id"] for i in repo.list_items(conn, dd_subject_ids=[s1, s2])} == {a, b}
    assert {i["id"] for i in repo.list_items(conn, dd_subject_ids=[s2], dd_role="custody")} == {b}
    assert repo.list_items(conn, dd_subject_ids=[s1], dd_role="custody") == []
    assert {i["id"] for i in repo.list_items(conn)} == {a, b, c}
