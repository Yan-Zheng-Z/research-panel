import json
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

from panel import workspaces
from panel.db import MIGRATIONS_DIR, connect, run_migrations
from panel.workspaces import Workspace, create_workspace, workspace_dir

APP_ID = "ResearchPanel"
MANIFEST = "manifest.json"


class BackupError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def latest_schema_version() -> int:
    return max(int(f.name.split("_", 1)[0]) for f in MIGRATIONS_DIR.glob("*.sql"))


def create_backup(
    ws_dir: Path,
    dest_zip: Path,
    workspace_name: str = "",
    conn: sqlite3.Connection | None = None,
) -> Path:
    """Zip a consistent app.db snapshot plus files/ (index/ and logs/ are skipped).

    Pass the live connection when the workspace is open; otherwise the db file
    is opened separately for the snapshot.
    """
    ws_dir, dest_zip = Path(ws_dir), Path(dest_zip)
    dest_zip.parent.mkdir(parents=True, exist_ok=True)
    own = conn is None
    src = connect(ws_dir / "app.db") if own else conn
    try:
        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp) / "app.db"
            dst = sqlite3.connect(str(snap))
            try:
                src.backup(dst)
            finally:
                dst.close()
            version = src.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] or 0
            manifest = {
                "app": APP_ID,
                "schema_version": version,
                "workspace_name": workspace_name,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            with zipfile.ZipFile(dest_zip, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False))
                z.write(snap, "app.db")
                files = ws_dir / "files"
                if files.is_dir():
                    for p in sorted(files.rglob("*")):
                        if p.is_file():
                            z.write(p, "files/" + p.relative_to(files).as_posix())
    finally:
        if own:
            src.close()
    return dest_zip


def _unsafe(name: str) -> bool:
    if name.startswith(("/", "\\")) or PureWindowsPath(name).drive:
        return True
    return ".." in PurePosixPath(name.replace("\\", "/")).parts


def restore_backup(root: Path, zip_path: Path, name: str) -> Workspace:
    """Restore a backup into a brand-new workspace; existing ones are untouched."""
    try:
        z = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError):
        raise BackupError("不是投研面板的备份文件")
    with z:
        names = z.namelist()
        try:
            manifest = json.loads(z.read(MANIFEST).decode("utf-8"))
        except (KeyError, ValueError):
            raise BackupError("不是投研面板的备份文件")
        if not isinstance(manifest, dict) or manifest.get("app") != APP_ID:
            raise BackupError("不是投研面板的备份文件")
        version = manifest.get("schema_version")
        if not isinstance(version, int) or "app.db" not in names:
            raise BackupError("不是投研面板的备份文件")
        if version > latest_schema_version():
            raise BackupError("备份来自更新版本的应用，无法恢复")
        if any(_unsafe(n) for n in names):
            raise BackupError("备份文件包含不安全的路径")

        ws = create_workspace(root, name)
        d = workspace_dir(root, ws.id)
        try:
            for suffix in ("", "-wal", "-shm"):
                (d / ("app.db" + suffix)).unlink(missing_ok=True)
            shutil.rmtree(d / "files", ignore_errors=True)
            (d / "files").mkdir()
            for info in z.infolist():
                if info.is_dir():
                    continue
                if info.filename == "app.db":
                    target = d / "app.db"
                elif info.filename.startswith("files/"):
                    target = d / info.filename
                else:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as s, open(target, "wb") as t:
                    shutil.copyfileobj(s, t)
            probe = sqlite3.connect(str(d / "app.db"))
            try:
                ok = probe.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            except sqlite3.DatabaseError:
                ok = False
            finally:
                probe.close()
            if not ok:
                raise BackupError("备份文件已损坏，无法恢复")
            conn = connect(d / "app.db")
            try:
                run_migrations(conn)
            finally:
                conn.close()
        except Exception:
            _discard(root, ws.id)
            raise
    return ws


def _discard(root: Path, ws_id: str) -> None:
    """Roll back a half-restored workspace (index entry and directory)."""
    data = workspaces._load(root)
    data["workspaces"] = [w for w in data["workspaces"] if w["id"] != ws_id]
    workspaces._save(root, data)
    shutil.rmtree(workspace_dir(root, ws_id), ignore_errors=True)
