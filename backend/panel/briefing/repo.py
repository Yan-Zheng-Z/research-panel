"""Persistence for briefings, archived versions and the builtin briefing template."""

import json

from panel import clock

BRIEFING_ID = "briefing"
BRIEFING_NAME = "晨报"
BUILTIN_PARAMS: dict = {
    "highlight_count": 3,
    "tone": "简洁、客观，面向证券研究员",
    "focus": "持仓标的的风险与机会",
    "extra": "",
    "model": None,
}
MAX_TEXT = 500
FIELDS: list[dict] = [
    {"key": "highlight_count", "label": "要点条数", "type": "int", "min": 3, "max": 5,
     "message": "要点条数只能是 3 到 5"},
    {"key": "tone", "label": "口吻", "type": "text", "max_len": MAX_TEXT},
    {"key": "focus", "label": "关注重点", "type": "textarea", "max_len": MAX_TEXT},
    {"key": "extra", "label": "补充要求", "type": "textarea", "max_len": MAX_TEXT},
]
DEFAULTS = BUILTIN_PARAMS


class TemplateError(ValueError):
    """An invalid briefing-template parameter; the API layer maps it to a 422."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


def _default_template() -> dict:
    return {
        "id": BRIEFING_ID,
        "kind": "briefing",
        "name": BRIEFING_NAME,
        "params": dict(BUILTIN_PARAMS),
        "builtin": 1,
        "updated_at": clock.stamp(),
    }


def _row_to_record(row) -> dict:
    return {
        "day": row["day"],
        "status": row["status"],
        "created_at": row["created_at"],
        "window_start": row["window_start"],
        "window_end": row["window_end"],
        "model": row["model"],
        "prompt_tokens": row["prompt_tokens"],
        "completion_tokens": row["completion_tokens"],
        "template": json.loads(row["template_json"]),
        "sources": json.loads(row["sources_json"]),
        "content": json.loads(row["content_json"]),
        "error": row["error"],
    }


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def get(conn, day: str) -> dict | None:
    row = conn.execute("SELECT * FROM briefings WHERE day=?", (day,)).fetchone()
    return _row_to_record(row) if row is not None else None


def list_days(conn, limit: int = 60) -> list[dict]:
    rows = conn.execute(
        "SELECT day, status, created_at, error FROM briefings ORDER BY day DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def delete(conn, day: str, *, versions: bool = True) -> bool:
    """Delete one day's briefing (and, by default, its history versions). Permanent."""
    cur = conn.execute("DELETE FROM briefings WHERE day=?", (day,))
    if versions:
        conn.execute("DELETE FROM briefing_versions WHERE day=?", (day,))
    conn.commit()
    return cur.rowcount > 0


def save(conn, day: str, record: dict, *, archive: bool = True) -> dict:
    """Insert/overwrite one day; an existing finished record is first archived verbatim.

    A transient ``running`` row is never archived (it is not a finished briefing), so
    overwriting the placeholder with the final result cannot create junk versions.
    ``archive=False`` skips archiving entirely for internal callers.
    """
    existing = conn.execute("SELECT * FROM briefings WHERE day=?", (day,)).fetchone()
    if existing is not None and archive and existing["status"] != "running":
        conn.execute(
            "INSERT INTO briefing_versions (day, archived_at, payload_json)"
            " VALUES (?, ?, ?)",
            (day, clock.stamp(), _dumps(_row_to_record(existing))),
        )
    conn.execute(
        "INSERT INTO briefings (day, status, created_at, window_start, window_end,"
        " model, prompt_tokens, completion_tokens, template_json, sources_json,"
        " content_json, error)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(day) DO UPDATE SET status=excluded.status,"
        " created_at=excluded.created_at, window_start=excluded.window_start,"
        " window_end=excluded.window_end, model=excluded.model,"
        " prompt_tokens=excluded.prompt_tokens,"
        " completion_tokens=excluded.completion_tokens,"
        " template_json=excluded.template_json, sources_json=excluded.sources_json,"
        " content_json=excluded.content_json, error=excluded.error",
        (
            day,
            record["status"],
            record["created_at"],
            record["window_start"],
            record["window_end"],
            record.get("model"),
            record.get("prompt_tokens"),
            record.get("completion_tokens"),
            _dumps(record["template"]),
            _dumps(record["sources"]),
            _dumps(record["content"]),
            record.get("error"),
        ),
    )
    conn.commit()
    return record


def _validate(params: dict) -> None:
    check_fields(FIELDS, params)
    model = params.get("model")
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise TemplateError("model", "模型名称不能为空")


def check_fields(fields: list[dict], params: dict, *, non_empty: tuple = ()) -> None:
    """Validate ``params`` against a FIELDS list; raise TemplateError(field, message)."""
    for spec in fields:
        key, label, kind = spec["key"], spec["label"], spec["type"]
        value = params.get(key)
        if kind == "int":
            low, high = spec["min"], spec["max"]
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                raise TemplateError(key, spec.get("message") or f"{label}只能是 {low} 到 {high}")
        elif kind == "bool":
            if not isinstance(value, bool):
                raise TemplateError(key, f"{label}必须是开或关")
        else:
            if not isinstance(value, str):
                raise TemplateError(key, f"{label}必须为文本")
            if len(value.strip()) > spec.get("max_len", MAX_TEXT):
                raise TemplateError(key, f"{label}不能超过 {spec.get('max_len', MAX_TEXT)} 字")
            if key in non_empty and not value.strip():
                raise TemplateError(key, f"{label}不能为空")


def clean_input(fields: list[dict], params) -> dict:
    """Keep only keys that belong to ``fields``; strip surrounding whitespace on text."""
    out: dict = {}
    if not isinstance(params, dict):
        return out
    for spec in fields:
        key = spec["key"]
        if key in params:
            value = params[key]
            out[key] = value.strip() if isinstance(value, str) else value
    return out


def get_template(conn, template_id: str = BRIEFING_ID) -> dict:
    row = conn.execute(
        "SELECT id, kind, name, params_json, builtin, updated_at FROM templates WHERE id=?",
        (template_id,),
    ).fetchone()
    if row is None:
        return _default_template()
    return {
        "id": row["id"],
        "kind": row["kind"],
        "name": row["name"],
        "params": json.loads(row["params_json"]),
        "builtin": row["builtin"],
        "updated_at": row["updated_at"],
    }


def save_template(conn, params: dict, template_id: str = BRIEFING_ID,
                  allow_model: bool = False) -> dict:
    """Merge ``params`` over the current template, validate, and persist."""
    current = get_template(conn, template_id)
    stored = current["params"] if isinstance(current["params"], dict) else {}
    base = dict(BUILTIN_PARAMS)
    for spec in FIELDS:  # a bad stored value falls back to the default for that key
        key = spec["key"]
        if key in stored:
            try:
                _validate({**BUILTIN_PARAMS, key: stored[key]})
                base[key] = stored[key]
            except TemplateError:
                pass
    if isinstance(stored.get("model"), str) and stored["model"].strip():
        base["model"] = stored["model"]
    merged = {**base, **clean_input(FIELDS, params)}
    if allow_model and "model" in params:
        merged["model"] = params["model"]
    _validate(merged)
    updated_at = clock.stamp()
    conn.execute(
        "INSERT INTO templates (id, kind, name, params_json, builtin, updated_at)"
        " VALUES (?, ?, ?, ?, 0, ?)"
        " ON CONFLICT(id) DO UPDATE SET params_json=excluded.params_json,"
        " builtin=0, updated_at=excluded.updated_at",
        (template_id, current["kind"], current["name"], _dumps(merged), updated_at),
    )
    conn.commit()
    return {
        "id": template_id,
        "kind": current["kind"],
        "name": current["name"],
        "params": merged,
        "builtin": 0,
        "updated_at": updated_at,
    }


def reset_template(conn, template_id: str = BRIEFING_ID) -> dict:
    conn.execute("DELETE FROM templates WHERE id=?", (template_id,))
    conn.commit()
    return _default_template()


def save_builtin(conn, template_id: str, kind: str, name: str, fields: list[dict],
                 merge, non_empty: tuple, params: dict) -> None:
    """Shared save for dd / industry builtin templates (``merge`` sanitizes stored params)."""
    row = conn.execute(
        "SELECT params_json FROM templates WHERE id=?", (template_id,)
    ).fetchone()
    stored = None
    if row is not None:
        try:
            stored = json.loads(row["params_json"])
        except (TypeError, ValueError):
            stored = None
    merged = {**merge(stored), **clean_input(fields, params)}
    check_fields(fields, merged, non_empty=non_empty)
    conn.execute(
        "INSERT INTO templates (id, kind, name, params_json, builtin, updated_at)"
        " VALUES (?, ?, ?, ?, 1, ?)"
        " ON CONFLICT(id) DO UPDATE SET params_json=excluded.params_json,"
        " builtin=1, updated_at=excluded.updated_at",
        (template_id, kind, name, _dumps(merged), clock.stamp()),
    )
    conn.commit()


def reset_builtin(conn, template_id: str) -> None:
    conn.execute("DELETE FROM templates WHERE id=?", (template_id,))
    conn.commit()
