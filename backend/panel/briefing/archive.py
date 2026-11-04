"""晨报归档：移入资料库归档区（表 ``library_archive``），恢复，彻底删除。

硬性要求（用户 2026-11-04）：归档内容不能有未核实数字（晨报本身生成时就已清理，
这里对旧晨报再清理一次，见 ``clean.py``）；恢复回来的就是清理过的版本。

隔离（用户 2026-11-04）：归档区是 AI 产出，**不进 AI 检索**；只有用户在 AI 工作区
手动把某条加入对话时，模型才会读到它（第 5 阶段实现）。
调用方持有 ``ctx.lock``。
"""

import json

from panel import clock
from panel.briefing import clean, repo

KIND = "briefing"


class ArchiveError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _item(row, with_payload: bool = False) -> dict:
    item = {
        "id": row["id"],
        "kind": row["kind"],
        "ref": row["ref"],
        "title": row["title"],
        "archived_at": row["archived_at"],
    }
    if with_payload:
        item["payload"] = json.loads(row["payload_json"])
    return item


def archive(conn, day: str) -> dict:
    """Move one day's briefing into the archive area (cleaned). Same day again → replace."""
    record = repo.get(conn, day)
    if record is None:
        raise ArchiveError(404, "当天没有晨报")
    if record["status"] == "running":
        raise ArchiveError(409, "晨报正在生成，请稍后再归档")
    cleaned = clean.clean_record(record)
    conn.execute(
        "INSERT INTO library_archive (kind, ref, title, archived_at, payload_json)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(kind, ref) DO UPDATE SET title=excluded.title,"
        " archived_at=excluded.archived_at, payload_json=excluded.payload_json",
        (KIND, day, f"晨报 {day}", clock.stamp(), json.dumps(cleaned, ensure_ascii=False, default=str)),
    )
    # 移出晨报列表；历史版本保留到彻底删除时一起删
    conn.execute("DELETE FROM briefings WHERE day=?", (day,))
    conn.commit()
    row = conn.execute(
        "SELECT * FROM library_archive WHERE kind=? AND ref=?", (KIND, day)
    ).fetchone()
    return _item(row)


def list_items(conn, kind: str | None = None) -> list[dict]:
    if kind:
        rows = conn.execute(
            "SELECT * FROM library_archive WHERE kind=? ORDER BY ref DESC, id DESC", (kind,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM library_archive ORDER BY archived_at DESC, id DESC").fetchall()
    return [_item(row) for row in rows]


def get_item(conn, item_id: int) -> dict:
    row = conn.execute("SELECT * FROM library_archive WHERE id=?", (item_id,)).fetchone()
    if row is None:
        raise ArchiveError(404, "归档不存在")
    return _item(row, with_payload=True)


def is_archived(conn, kind: str, ref: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM library_archive WHERE kind=? AND ref=?", (kind, ref)).fetchone()
        is not None
    )


def restore(conn, item_id: int) -> dict:
    item = get_item(conn, item_id)
    if item["kind"] != KIND:
        raise ArchiveError(422, "暂不支持恢复这类归档")
    day = item["ref"]
    if repo.get(conn, day) is not None:
        raise ArchiveError(409, "当天已有晨报，请先删除或归档它")
    repo.save(conn, day, item["payload"], archive=False)
    conn.execute("DELETE FROM library_archive WHERE id=?", (item_id,))
    conn.commit()
    return repo.get(conn, day)


def remove(conn, item_id: int) -> None:
    """Permanently delete one archived item (a briefing's history versions go with it)."""
    item = get_item(conn, item_id)
    conn.execute("DELETE FROM library_archive WHERE id=?", (item_id,))
    if item["kind"] == KIND and repo.get(conn, item["ref"]) is None:
        conn.execute("DELETE FROM briefing_versions WHERE day=?", (item["ref"],))
    conn.commit()
