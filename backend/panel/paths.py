import json
import os
from pathlib import Path


def _appdata() -> Path:
    override = os.environ.get("RESEARCH_PANEL_APPDATA")
    if override:
        return Path(override)
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")


def bootstrap_file() -> Path:
    return _appdata() / "ResearchPanel" / "bootstrap.json"


def default_data_root() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "ResearchPanel" / "workspaces"


def load_data_root() -> Path:
    f = bootstrap_file()
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        return Path(data["data_root"])
    except (OSError, ValueError, KeyError, TypeError):
        return default_data_root()


def save_data_root(p: Path) -> None:
    f = bootstrap_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(
        json.dumps({"data_root": str(p)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
