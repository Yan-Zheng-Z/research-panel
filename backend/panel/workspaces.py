import json
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from panel.db import connect, run_migrations

_INDEX = "workspaces.json"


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
    (Path(root) / _INDEX).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _load(root: Path) -> dict:
    """Read the index, lazily initialising an uninitialised root."""
    root = Path(root)
    f = root / _INDEX
    if not f.exists():
        root.mkdir(parents=True, exist_ok=True)
        now = _now()
        data = {
            "current": "personal",
            "workspaces": [
                asdict(Workspace("personal", "个人", now)),
                asdict(Workspace("work", "工作", now)),
            ],
        }
        for w in data["workspaces"]:
            _init_workspace_dir(root, w["id"])
        _save(root, data)
        return data
    return json.loads(f.read_text(encoding="utf-8"))


def list_workspaces(root: Path) -> list[Workspace]:
    return [Workspace(**w) for w in _load(root)["workspaces"]]


def get_current(root: Path) -> Workspace:
    data = _load(root)
    for w in data["workspaces"]:
        if w["id"] == data["current"]:
            return Workspace(**w)
    return Workspace(**data["workspaces"][0])


def create_workspace(root: Path, name: str) -> Workspace:
    data = _load(root)
    ws = Workspace(f"ws-{uuid.uuid4().hex[:8]}", name, _now())
    _init_workspace_dir(Path(root), ws.id)
    data["workspaces"].append(asdict(ws))
    _save(root, data)
    return ws


def set_current(root: Path, id: str) -> None:
    data = _load(root)
    if id not in {w["id"] for w in data["workspaces"]}:
        raise KeyError(id)
    data["current"] = id
    _save(root, data)
