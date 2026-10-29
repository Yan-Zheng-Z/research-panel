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
    assert run_migrations(conn) == 1
    assert conn.execute("select name from accounts order by id").fetchall()[0][0] == "东兴证券"


def test_set_current_persists(tmp_path):
    list_workspaces(tmp_path)
    set_current(tmp_path, "work")
    assert get_current(tmp_path).id == "work"
    data = json.loads((tmp_path / "workspaces.json").read_text(encoding="utf-8"))
    assert data["current"] == "work"
