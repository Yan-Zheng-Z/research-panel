import json
import sqlite3
import zipfile

import pytest

from panel.db import connect
from panel.system import backup
from panel.system.backup import BackupError, create_backup, restore_backup
from panel.workspaces import list_workspaces, workspace_dir


@pytest.fixture
def populated_ws(tmp_path):
    from panel import workspaces

    root = tmp_path / "src"
    workspaces.list_workspaces(root)
    d = workspace_dir(root, "personal")
    conn = connect(d / "app.db")
    conn.execute("INSERT INTO settings (key, value_json) VALUES ('marker', '\"hello\"')")
    conn.commit()
    conn.close()
    (d / "files" / "sub").mkdir()
    (d / "files" / "sub" / "a.txt").write_text("doc", encoding="utf-8")
    (d / "index" / "idx.bin").write_bytes(b"x")
    (d / "logs" / "l.log").write_text("log", encoding="utf-8")
    return d


def _mkzip(path, entries, manifest=None):
    with zipfile.ZipFile(path, "w") as z:
        if manifest is not None:
            z.writestr("manifest.json", json.dumps(manifest))
        for n, c in entries.items():
            z.writestr(n, c)
    return path


def test_backup_roundtrip_into_new_workspace(tmp_path, populated_ws):
    z = create_backup(populated_ws, tmp_path / "b.zip", "个人")
    names = zipfile.ZipFile(z).namelist()
    assert "manifest.json" in names and "app.db" in names
    assert "files/sub/a.txt" in names
    assert not any(n.startswith(("index/", "logs/")) for n in names)
    m = json.loads(zipfile.ZipFile(z).read("manifest.json"))
    assert m["app"] == "ResearchPanel" and m["workspace_name"] == "个人"
    assert m["schema_version"] == backup.latest_schema_version()

    root = tmp_path / "root"
    w = restore_backup(root, z, "恢复的空间")
    d = workspace_dir(root, w.id)
    assert w.id != "personal" and (d / "files").exists()
    assert (d / "files" / "sub" / "a.txt").read_text(encoding="utf-8") == "doc"
    c = sqlite3.connect(str(d / "app.db"))
    assert c.execute("SELECT value_json FROM settings WHERE key='marker'").fetchone()[0] == '"hello"'
    c.close()
    assert w.id in {x.id for x in list_workspaces(root)}


def test_backup_from_live_connection(tmp_path, populated_ws):
    conn = connect(populated_ws / "app.db")
    try:
        z = create_backup(populated_ws, tmp_path / "b.zip", conn=conn)
    finally:
        conn.close()
    assert "app.db" in zipfile.ZipFile(z).namelist()


def test_restore_rejects_foreign_zip(tmp_path):
    bad = tmp_path / "x.zip"
    zipfile.ZipFile(bad, "w").writestr("a.txt", "x")
    with pytest.raises(BackupError, match="不是投研面板的备份文件"):
        restore_backup(tmp_path, bad, "x")


def test_restore_rejects_non_zip_and_wrong_app(tmp_path):
    f = tmp_path / "n.zip"
    f.write_text("nope")
    with pytest.raises(BackupError, match="不是投研面板的备份文件"):
        restore_backup(tmp_path / "r", f, "x")
    g = _mkzip(tmp_path / "g.zip", {"app.db": "x"}, {"app": "Other", "schema_version": 1})
    with pytest.raises(BackupError, match="不是投研面板的备份文件"):
        restore_backup(tmp_path / "r", g, "x")


def test_restore_rejects_newer_schema(tmp_path):
    z = _mkzip(
        tmp_path / "n.zip",
        {"app.db": "x"},
        {"app": "ResearchPanel", "schema_version": backup.latest_schema_version() + 1},
    )
    with pytest.raises(BackupError, match="备份来自更新版本的应用，无法恢复"):
        restore_backup(tmp_path / "r", z, "x")
    assert not (tmp_path / "r").exists()


@pytest.mark.parametrize("evil", ["../evil.txt", "files/../../evil.txt", "/abs.txt", "C:/abs.txt"])
def test_restore_rejects_zip_slip(tmp_path, evil):
    z = _mkzip(
        tmp_path / "s.zip",
        {"app.db": "x", evil: "boom"},
        {"app": "ResearchPanel", "schema_version": 1},
    )
    with pytest.raises(BackupError):
        restore_backup(tmp_path / "r", z, "x")
    assert not (tmp_path / "evil.txt").exists()
    assert not (tmp_path / "r").exists()


def test_failed_restore_leaves_no_workspace(tmp_path):
    z = _mkzip(
        tmp_path / "c.zip",
        {"app.db": "not a database"},
        {"app": "ResearchPanel", "schema_version": 1},
    )
    root = tmp_path / "r"
    before = {w.id for w in list_workspaces(root)}
    with pytest.raises(BackupError, match="已损坏"):
        restore_backup(root, z, "x")
    assert {w.id for w in list_workspaces(root)} == before
    assert {p.name for p in root.iterdir() if p.is_dir()} == before


def test_backup_restore_api(client, ctx, tmp_path):
    dest = tmp_path / "out" / "b.zip"
    r = client.post("/api/system/backup", json={"dest": str(dest)})
    assert r.status_code == 200 and dest.exists()
    r = client.post("/api/system/restore", json={"path": str(dest), "name": "新空间"})
    assert r.status_code == 200
    j = r.json()
    assert j["notice"] == "请重新填写 API Key"
    assert j["workspace"]["name"] == "新空间" and j["workspace"]["id"].startswith("ws-")
    assert ctx.workspace_id == "personal"  # not switched automatically


def test_restore_api_errors(client, tmp_path):
    bad = tmp_path / "x.zip"
    zipfile.ZipFile(bad, "w").writestr("a.txt", "x")
    r = client.post("/api/system/restore", json={"path": str(bad), "name": "x"})
    assert r.status_code == 422 and r.json()["message"] == "不是投研面板的备份文件"
    r = client.post("/api/system/restore", json={"path": str(bad), "name": "  "})
    assert r.status_code == 422 and r.json()["field"] == "name"
