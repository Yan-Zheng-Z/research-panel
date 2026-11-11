import pytest

from panel import settings_store
from panel.library import check, embed, search
from panel.library import repo as lib
from panel.workspaces import workspace_dir

M = "fake-trigram"
NEW_TEXT = "文档" + chr(10) + "全新内容"  # header + newline + body of the re-ingested chunk


def _add(conn, bodies, *, ref, vec=True, model=M, **kw):
    f = dict(kind="upload", title="文档", origin="raw", origin_ref=ref, status="pending",
             sha256=ref * 8, ext="txt")
    f.update(kw)
    iid, _ = lib.upsert_item(conn, **f)
    ids = lib.replace_chunks(
        conn, iid, [{"header": "文档", "body": b, "block_kind": "text"} for b in bodies])
    if vec:
        vecs = embed.get_embedder().embed(["文档\n" + b for b in bodies])
        lib.put_vectors(conn, model, [(c, embed.to_blob(v)) for c, v in zip(ids, vecs)])
    lib.set_status(conn, iid, "indexed")
    return iid, ids


def _ws(ctx):
    return workspace_dir(ctx.data_root, ctx.workspace_id)


def _touch_raw(ctx, conn, iid):
    it = lib.get_item(conn, iid)
    p = lib.raw_path(_ws(ctx), it["sha256"], it["ext"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")


def test_check_reports_orphans_and_repair_fixes(ctx, conn):
    a, ids_a = _add(conn, ["第一段内容", "第二段内容"], ref="a")
    b, ids_b = _add(conn, ["第三段内容"], ref="b")
    _touch_raw(ctx, conn, a)  # b's raw file stays missing
    conn.execute("DELETE FROM library_vectors WHERE chunk_id=?", (ids_a[1],))  # missing vector
    conn.commit()
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("INSERT INTO library_vectors (chunk_id, model, vec) VALUES (9999, ?, x'00')", (M,))
    conn.execute("INSERT INTO library_fts (rowid, body) VALUES (8888, '孤立的全文行')")
    conn.commit()
    rep = check.check(conn, _ws(ctx), M)
    assert rep["items"] == 2 and rep["chunks"] == 3 and rep["vectors"] == 3 and rep["fts"] == 4
    assert rep["missing_vectors"] == [ids_a[1]]
    assert rep["orphan_vectors"] == 1 and rep["orphan_fts"] == 1
    assert rep["missing_files"] == [b]
    settings_store.set_many(conn, {"library.index_model": M})
    out = check.repair(ctx)
    assert out["orphans_removed"] == 2 and out["vectors_added"] == 1 and out["failed_items"] == [b]
    rep = check.check(conn, _ws(ctx), M)
    assert rep["missing_vectors"] == [] and rep["orphan_vectors"] == 0 and rep["orphan_fts"] == 0
    assert rep["vectors"] == 3 and rep["fts"] == 3
    item = lib.get_item(conn, b)
    assert item["status"] == "failed" and "原文件" in item["error"]
    assert lib.get_item(conn, a)["status"] == "indexed"


def test_check_does_no_network_or_embedding(ctx, conn, monkeypatch):
    _add(conn, ["内容"], ref="a")
    monkeypatch.setattr(embed, "get_embedder", lambda: pytest.fail("check must not embed"))
    check.check(conn, _ws(ctx), M)


def _setup_old(conn):
    iid, ids = _add(conn, ["旧向量一", "旧向量二", "旧向量三"], ref="a", model="old-model")
    settings_store.set_many(conn, {"library.index_model": "old-model"})
    return iid, ids


def test_rebuild_embeds_stored_text_switches_and_drops_old(ctx, conn):
    iid, ids = _setup_old(conn)  # no source file exists anywhere: stored chunk text is used
    res = check.rebuild_vectors(ctx)
    assert res["state"] in ("running", "done")
    check.join_rebuild()
    st = check.rebuild_status(ctx)
    assert st["state"] == "done" and st["error"] is None and st["model"] == M
    assert settings_store.get_all(conn)["library.index_model"] == M
    assert conn.execute("SELECT COUNT(*) FROM library_vectors WHERE model='old-model'").fetchone()[0] == 0
    got, mat = lib.vectors(conn, M)
    assert got == ids and mat.shape == (3, 512)
    want = embed.get_embedder().embed(["文档\n旧向量一"])[0]
    assert abs(float(mat[0] @ want) - 1.0) < 1e-5
    assert len(search.search_ctx(ctx, "旧向量一")["chunks"]) >= 1


def test_rebuild_switches_only_after_complete(ctx, conn, monkeypatch):
    _setup_old(conn)
    monkeypatch.setattr(check, "SLICE", 2)
    real = embed.get_embedder()
    calls = []

    class Flaky:
        model_id = real.model_id

        def embed(self, texts):
            calls.append(len(texts))
            if len(calls) == 2:
                raise RuntimeError("boom 秘密正文")
            return real.embed(texts)

    monkeypatch.setattr(embed, "get_embedder", lambda: Flaky())
    check.rebuild_vectors(ctx)
    check.join_rebuild()
    st = check.rebuild_status(ctx)
    assert st["state"] == "error" and "秘密" not in (st["error"] or "")
    assert settings_store.get_all(conn)["library.index_model"] == "old-model"
    assert conn.execute("SELECT COUNT(*) FROM library_vectors WHERE model='old-model'").fetchone()[0] == 3


def test_rebuild_rejects_model_without_embedder(ctx, conn):
    from panel.errors import ApiError

    with pytest.raises(ApiError):
        check.rebuild_vectors(ctx, "some-other-model")


def test_rebuild_never_writes_stale_vector_over_reingested_chunk(ctx, conn, monkeypatch):
    iid, ids = _setup_old(conn)
    real = embed.get_embedder()

    class Reingest:
        model_id = real.model_id
        done = False

        def embed(self, texts):
            out = real.embed(texts)
            if not Reingest.done:  # between embedding and writing, the item is re-ingested
                Reingest.done = True
                with ctx.lock:
                    new = lib.replace_chunks(
                        conn, iid, [{"header": "文档", "body": "全新内容", "block_kind": "text"}])
                    lib.put_vectors(conn, M, [(new[0], embed.to_blob(real.embed([NEW_TEXT])[0]))])
            return out

    monkeypatch.setattr(embed, "get_embedder", lambda: Reingest())
    check.rebuild_vectors(ctx)
    check.join_rebuild()
    assert check.rebuild_status(ctx)["state"] == "done"
    got, mat = lib.vectors(conn, M)
    assert len(got) == 1
    want = real.embed([NEW_TEXT])[0]
    assert abs(float(mat[0] @ want) - 1.0) < 1e-5


def test_check_reports_empty_items_and_repair_requeues(ctx, conn, monkeypatch):
    from panel.library import ingest

    settings_store.set_many(conn, {"library.index_model": M})
    ok, _ = _add(conn, ["正常"], ref="ok")
    empty, _ = _add(conn, [], ref="e1")  # indexed, zero chunks, source present
    gone, _ = _add(conn, [], ref="e2")  # indexed, zero chunks, source missing
    _touch_raw(ctx, conn, ok)
    _touch_raw(ctx, conn, empty)
    rep = check.check(conn, _ws(ctx), M)
    assert rep["empty_items"] == [empty, gone]
    queued = []
    monkeypatch.setattr(ingest, "enqueue", lambda c, i: queued.append(i))
    out = check.repair(ctx)
    assert out["requeued"] == [empty] and out["failed_items"] == [gone]
    assert queued == [empty]
    assert lib.get_item(conn, empty)["status"] == "pending"
    assert lib.get_item(conn, gone)["status"] == "failed"


def test_repair_reports_model_missing_instead_of_raising(ctx, conn, monkeypatch):
    _add(conn, ["内容"], ref="a", vec=False)
    settings_store.set_many(conn, {"library.index_model": M})

    class Missing:
        model_id = M

        def embed(self, texts):
            raise embed.ModelMissing("向量模型文件缺失，请重新安装")

    monkeypatch.setattr(embed, "get_embedder", lambda: Missing())
    out = check.repair(ctx)
    assert out["vectors_added"] == 0 and out["vectors_error"] == "向量模型文件缺失，请重新安装"
