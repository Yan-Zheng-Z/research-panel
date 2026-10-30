import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path

from panel.db import connect, run_migrations
from panel.workspaces import workspace_dir


@dataclass
class AppContext:
    data_root: Path
    workspace_id: str
    token: str
    conn: sqlite3.Connection | None = None
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def _open(self, workspace_id: str) -> sqlite3.Connection:
        conn = connect(workspace_dir(self.data_root, workspace_id) / "app.db")
        run_migrations(conn)
        return conn

    def ensure_connection(self) -> None:
        with self.lock:
            if self.conn is None:
                self.conn = self._open(self.workspace_id)

    def switch_workspace(self, workspace_id: str) -> None:
        with self.lock:
            new = self._open(workspace_id)
            if self.conn is not None:
                self.conn.close()
            self.conn = new
            self.workspace_id = workspace_id
