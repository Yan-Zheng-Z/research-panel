from dataclasses import dataclass
from pathlib import Path


@dataclass
class AppContext:
    data_root: Path
    workspace_id: str
    token: str
