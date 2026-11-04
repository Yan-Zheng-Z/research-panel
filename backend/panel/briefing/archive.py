"""晨报归档：移入资料库归档区（表 ``library_archive``），恢复，彻底删除。

硬性要求（用户 2026-11-04）：归档内容不能有未核实数字。归档前把所有 AI 文字里的
未核实数字替换为删除标记，原文不保留在归档里；恢复回来的就是清理过的版本。
调用方持有 ``ctx.lock``。
"""

import copy
import json

from panel import clock
from panel.ai import guard
from panel.briefing import repo

KIND = "briefing"


class ArchiveError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _checks(raw) -> list[guard.NumberCheck]:
    out = []
    for check in raw or []:
        if not isinstance(check, dict):
            continue
        try:
            out.append(
                guard.NumberCheck(
                    start=int(check["start"]),
                    end=int(check["end"]),
                    raw=str(check["raw"]),
                    value=float(check["value"]),
                    unit=str(check["unit"]),
                    cited=list(check.get("cited") or []),
                    status=check["status"],
                    reason=check.get("reason"),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _clean(item: dict, key: str) -> list[dict]:
    """Replace unverified numbers in ``item[key]``; keep only verified checks."""
    text = item.get(key)
    raw_checks = item.get("checks") or []
    if isinstance(text, str):
        if any(isinstance(c, dict) and c.get("status") != "verified" for c in raw_checks):
            item[key] = guard.strip_unverified(text, _checks(raw_checks))
    # 已核实数字的偏移在替换后可能变化；界面只用它们计数，不按偏移标注
    kept = [c for c in raw_checks if isinstance(c, dict) and c.get("status") == "verified"]
    item["checks"] = kept
    item.pop("stripped_text", None)
    return kept


def sanitize(record: dict) -> dict:
    """A copy of ``record`` with no unverified numbers anywhere in its AI text."""
    out = copy.deepcopy(record)
    content = out.get("content") or {}
    kept: list[dict] = []
    for item in (content.get("highlights") or {}).get("items") or []:
        kept += _clean(item, "text")
        # 复核理由是模型文字且没有逐个核对数字：不进归档
        item.pop("consistency_reason", None)
    for holding in content.get("holdings") or []:
        for news in holding.get("news") or []:
            kept += _clean(news, "impact")
        if isinstance(holding.get("summary"), dict):
            kept += _clean(holding["summary"], "text")
    content["verification"] = {"total": len(kept), "verified": len(kept), "unverified": 0}
    content.pop("stripped", None)
    out["content"] = content
    return out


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
    clean = sanitize(record)
    conn.execute(
        "INSERT INTO library_archive (kind, ref, title, archived_at, payload_json)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(kind, ref) DO UPDATE SET title=excluded.title,"
        " archived_at=excluded.archived_at, payload_json=excluded.payload_json",
        (KIND, day, f"晨报 {day}", clock.stamp(), json.dumps(clean, ensure_ascii=False, default=str)),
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
