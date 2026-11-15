import pytest

from panel.dd import repo


def _inst(conn, code="000001"):
    conn.execute("INSERT INTO instruments (kind, code, name) VALUES ('fund', ?, 'F')", (code,))
    conn.commit()
    return conn.execute("SELECT id FROM instruments WHERE code=?", (code,)).fetchone()[0]


def _record(status="done", at="2026-11-15 10:00:00"):
    return {"status": status, "created_at": at, "model": "deepseek-flash",
            "prompt_tokens": 1, "completion_tokens": 2, "template": {"a": 1},
            "sources": [{"id": "S1"}], "content": {"parts": []}, "error": None}


def test_migration_013_tables_and_columns(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert {"dd_subjects", "dd_reports", "idx_dd_subjects_instrument"} <= names
    cols = {r[1] for r in conn.execute("PRAGMA table_info(library_items)")}
    assert {"dd_subject_id", "dd_role"} <= cols
    assert {r[1] for r in conn.execute("PRAGMA table_info(dd_subjects)")} >= {
        "kind", "name", "instrument_id", "parent_id", "benchmark", "note", "nav_columns_json"}


def test_public_subject_is_unique_per_instrument(conn):
    iid = _inst(conn)
    a = repo.create_subject(conn, kind="public", name="F", instrument_id=iid)
    b = repo.create_subject(conn, kind="public", name="F2", instrument_id=iid)
    assert a["id"] == b["id"]
    assert len(repo.list_subjects(conn)) == 1
    with pytest.raises(ValueError):
        repo.create_subject(conn, kind="public", name="x")
    with pytest.raises(ValueError):
        repo.create_subject(conn, kind="bogus", name="x")


def test_product_requires_manager_parent(conn):
    with pytest.raises(ValueError):
        repo.create_subject(conn, kind="product", name="p")
    with pytest.raises(ValueError):
        repo.create_subject(conn, kind="product", name="p", parent_id=999)
    pub = repo.create_subject(conn, kind="public", name="F", instrument_id=_inst(conn))
    with pytest.raises(ValueError):
        repo.create_subject(conn, kind="product", name="p", parent_id=pub["id"])
    m = repo.create_subject(conn, kind="manager", name="M")
    p = repo.create_subject(conn, kind="product", name="p", parent_id=m["id"], benchmark="sh000300")
    assert p["parent_id"] == m["id"] and p["benchmark"] == "sh000300"


def test_delete_manager_with_products_is_refused(conn):
    m = repo.create_subject(conn, kind="manager", name="M")
    p = repo.create_subject(conn, kind="product", name="p", parent_id=m["id"])
    with pytest.raises(repo.SubjectInUse):
        repo.delete_subject(conn, m["id"])
    assert repo.get_subject(conn, m["id"]) is not None
    repo.delete_subject(conn, p["id"])
    repo.delete_subject(conn, m["id"])
    assert repo.get_subject(conn, m["id"]) is None


def test_delete_subject_unlinks_library_items_and_drops_reports(conn):
    m = repo.create_subject(conn, kind="manager", name="M")
    conn.execute(
        "INSERT INTO library_items (kind, title, origin, origin_ref, status, added_at,"
        " dd_subject_id, dd_role) VALUES ('upload','t','raw','a','pending','x',?, 'nav')",
        (m["id"],))
    conn.commit()
    repo.insert_report(conn, m["id"], _record())
    repo.delete_subject(conn, m["id"])
    row = conn.execute("SELECT dd_subject_id, dd_role FROM library_items").fetchone()
    assert row[0] is None
    assert conn.execute("SELECT COUNT(*) FROM dd_reports").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM library_items").fetchone()[0] == 1


def test_scope_ids_manager_and_product(conn):
    m = repo.create_subject(conn, kind="manager", name="M")
    p1 = repo.create_subject(conn, kind="product", name="p1", parent_id=m["id"])
    p2 = repo.create_subject(conn, kind="product", name="p2", parent_id=m["id"])
    assert sorted(repo.scope_ids(conn, m["id"])) == sorted([m["id"], p1["id"], p2["id"]])
    assert sorted(repo.scope_ids(conn, p1["id"])) == sorted([p1["id"], m["id"]])
    pub = repo.create_subject(conn, kind="public", name="F", instrument_id=_inst(conn))
    assert repo.scope_ids(conn, pub["id"]) == [pub["id"]]
    assert [c["id"] for c in repo.children(conn, m["id"])] == [p1["id"], p2["id"]]


def test_update_subject_nav_columns_roundtrip(conn):
    m = repo.create_subject(conn, kind="manager", name="M")
    out = repo.update_subject(conn, m["id"], name="M2", note="n",
                              nav_columns={"5": {"date": "A", "nav": "B"}})
    assert out["name"] == "M2" and out["nav_columns"] == {"5": {"date": "A", "nav": "B"}}
    assert "nav_columns_json" not in out
    assert repo.get_subject(conn, m["id"])["nav_columns"] == {"5": {"date": "A", "nav": "B"}}
    assert repo.update_subject(conn, m["id"], nav_columns=None)["nav_columns"] is None
    with pytest.raises(ValueError):
        repo.update_subject(conn, m["id"], kind="public")


def test_report_versions_newest_first(conn):
    m = repo.create_subject(conn, kind="manager", name="M")
    assert repo.list_subjects(conn)[0]["last_report_at"] is None
    r1 = repo.insert_report(conn, m["id"], _record(at="2026-11-15 10:00:00"))
    r2 = repo.insert_report(conn, m["id"], _record(status="running", at="2026-11-15 11:00:00"))
    assert [r["id"] for r in repo.list_reports(conn, m["id"])] == [r2, r1]
    assert set(repo.list_reports(conn, m["id"])[0]) == {"id", "status", "created_at", "error"}
    assert repo.latest_running(conn, m["id"])["id"] == r2
    done = _record(at="2026-11-15 11:05:00")
    done["content"] = {"parts": [1]}
    repo.save_report(conn, r2, done)
    assert repo.latest_running(conn, m["id"]) is None
    got = repo.get_report(conn, r2)
    assert got["status"] == "done" and got["content"] == {"parts": [1]}
    assert got["subject_id"] == m["id"] and got["sources"] == [{"id": "S1"}]
    assert repo.get_report(conn, 999) is None
    assert repo.list_subjects(conn)[0]["last_report_at"] == "2026-11-15 11:05:00"
