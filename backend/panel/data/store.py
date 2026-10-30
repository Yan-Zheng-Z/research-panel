import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass
class Block:
    data: Any
    fetched_at: str
    source: str


def put_block(conn, kind: str, code: str, dataset: str, data: Any, source: str) -> str:
    fetched_at = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO datasets (kind, code, dataset, payload_json, fetched_at, source)"
        " VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(kind, code, dataset) DO UPDATE SET"
        " payload_json=excluded.payload_json, fetched_at=excluded.fetched_at,"
        " source=excluded.source",
        (kind, code, dataset, json.dumps(data, ensure_ascii=False, default=str), fetched_at, source),
    )
    conn.commit()
    return fetched_at


def get_block(conn, kind: str, code: str, dataset: str) -> Block | None:
    row = conn.execute(
        "SELECT payload_json, fetched_at, source FROM datasets"
        " WHERE kind=? AND code=? AND dataset=?",
        (kind, code, dataset),
    ).fetchone()
    if row is None:
        return None
    return Block(json.loads(row[0]), row[1], row[2])
