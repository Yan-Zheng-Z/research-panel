import json

from panel.db import connect, run_migrations
from panel.workspaces import (
    create_workspace,
    get_current,
    list_workspaces,
    set_current,
    workspace_dir,
)


def test_first_run_creates_personal_and_work(tmp_path):
    ws = list_workspaces(tmp_path)
    assert [w.id for w in ws] == ["personal", "work"]
    assert get_current(tmp_path).id == "personal"


def test_workspaces_isolated(tmp_path):
    list_workspaces(tmp_path)
    a, b = workspace_dir(tmp_path, "personal"), workspace_dir(tmp_path, "work")
    assert (a / "app.db").exists() and (b / "app.db").exists() and a != b
    for d in (a, b):
        for sub in ("files", "index", "logs"):
            assert (d / sub).is_dir()


def test_workspace_in_non_ascii_path(tmp_path):
    root = tmp_path / "操作面板 数据"
    w = create_workspace(root, "测试空间")
    assert w.id.startswith("ws-") and len(w.id) == 11
    conn = connect(workspace_dir(root, w.id) / "app.db")
    assert run_migrations(conn) == 13
    assert conn.execute("select name from accounts order by id").fetchall()[0][0] == "东兴证券"


def test_set_current_persists(tmp_path):
    list_workspaces(tmp_path)
    set_current(tmp_path, "work")
    assert get_current(tmp_path).id == "work"
    data = json.loads((tmp_path / "workspaces.json").read_text(encoding="utf-8"))
    assert data["current"] == "work"


def test_corrupt_index_is_set_aside_and_rebuilt_from_dirs(tmp_path):
    w = create_workspace(tmp_path, "研究")
    (tmp_path / "workspaces.json").write_text("{not json", encoding="utf-8")
    ids = [x.id for x in list_workspaces(tmp_path)]
    assert ids[:2] == ["personal", "work"] and w.id in ids
    assert get_current(tmp_path).id == "personal"
    corrupt = list(tmp_path.glob("workspaces.json.corrupt-*"))
    assert len(corrupt) == 1 and corrupt[0].read_text(encoding="utf-8") == "{not json"
    json.loads((tmp_path / "workspaces.json").read_text(encoding="utf-8"))


def test_index_with_wrong_shape_is_treated_as_corrupt(tmp_path):
    list_workspaces(tmp_path)
    (tmp_path / "workspaces.json").write_text('{"current": 1}', encoding="utf-8")
    assert [x.id for x in list_workspaces(tmp_path)] == ["personal", "work"]


def test_save_is_atomic(tmp_path, monkeypatch):
    import os

    list_workspaces(tmp_path)
    before = (tmp_path / "workspaces.json").read_text(encoding="utf-8")

    def fail(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    try:
        create_workspace(tmp_path, "半途")
    except OSError:
        pass
    assert (tmp_path / "workspaces.json").read_text(encoding="utf-8") == before


def test_concurrent_creates_all_recorded(tmp_path):
    import threading

    list_workspaces(tmp_path)
    made = []
    threads = [
        threading.Thread(target=lambda i=i: made.append(create_workspace(tmp_path, f"并发{i}")))
        for i in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ids = {w.id for w in list_workspaces(tmp_path)}
    assert {w.id for w in made} <= ids and len(ids) == 10
