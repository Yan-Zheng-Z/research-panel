import json
import logging
import os
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from panel.db import connect, run_migrations

_INDEX = "workspaces.json"
_DEFAULT_NAMES = {"personal": "个人", "work": "工作"}
# serialises every read-modify-write of workspaces.json within the process
_lock = threading.RLock()
log = logging.getLogger("panel.workspaces")


@dataclass
class Workspace:
    id: str
    name: str
    created_at: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def workspace_dir(root: Path, id: str) -> Path:
    return Path(root) / id


def _init_workspace_dir(root: Path, id: str) -> None:
    d = workspace_dir(root, id)
    for sub in ("files", "index", "logs"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    conn = connect(d / "app.db")
    try:
        run_migrations(conn)
    finally:
        conn.close()


def _save(root: Path, data: dict) -> None:
    """Write the index atomically (tmp file + os.replace)."""
    f = Path(root) / _INDEX
    tmp = f.with_name(f"{_INDEX}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.replace(tmp, f)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _valid(data) -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("current"), str):
        return False
    ws = data.get("workspaces")
    if not isinstance(ws, list) or not ws:
        return False
    return all(
        isinstance(w, dict) and all(isinstance(w.get(k), str) for k in ("id", "name", "created_at"))
        for w in ws
    )


def _rebuild(root: Path) -> dict:
    """Recreate the index from the workspace directories on disk."""
    now = _now()
    ids = ["personal", "work"] + sorted(
        p.name for p in root.glob("ws-*") if p.is_dir() and (p / "app.db").exists()
    )
    data = {
        "current": "personal",
        "workspaces": [
            asdict(Workspace(i, _DEFAULT_NAMES.get(i, f"恢复的空间 {i[3:]}"), now)) for i in ids
        ],
    }
    for i in ids:
        _init_workspace_dir(root, i)
    _save(root, data)
    return data


def _load(root: Path) -> dict:
    """Read the index, lazily initialising an uninitialised root.

    A corrupt index is renamed to ``workspaces.json.corrupt-<timestamp>`` and
    rebuilt from the existing workspace directories instead of crashing.
    Callers that modify the result must hold ``_lock``.
    """
    root = Path(root)
    f = root / _INDEX
    with _lock:
        if not f.exists():
            root.mkdir(parents=True, exist_ok=True)
            return _rebuild(root)
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError):
            data = None
        if _valid(data):
            return data
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        aside = f.with_name(f"{_INDEX}.corrupt-{stamp}")
        os.replace(f, aside)
        log.warning("workspaces index corrupt; moved to %s and rebuilt", aside.name)
        return _rebuild(root)


def list_workspaces(root: Path) -> list[Workspace]:
    return [Workspace(**w) for w in _load(root)["workspaces"]]


def get_current(root: Path) -> Workspace:
    data = _load(root)
    for w in data["workspaces"]:
        if w["id"] == data["current"]:
            return Workspace(**w)
    return Workspace(**data["workspaces"][0])


def create_workspace(root: Path, name: str) -> Workspace:
    with _lock:
        data = _load(root)
        ws = Workspace(f"ws-{uuid.uuid4().hex[:8]}", name, _now())
        _init_workspace_dir(Path(root), ws.id)
        data["workspaces"].append(asdict(ws))
        _save(root, data)
        return ws


def remove_from_index(root: Path, id: str) -> None:
    with _lock:
        data = _load(root)
        data["workspaces"] = [w for w in data["workspaces"] if w["id"] != id]
        _save(root, data)


def set_current(root: Path, id: str) -> None:
    with _lock:
        data = _load(root)
        if id not in {w["id"] for w in data["workspaces"]}:
            raise KeyError(id)
        data["current"] = id
        _save(root, data)
