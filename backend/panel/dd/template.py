"""The builtin "基金尽调" template (design 9): only writing wishes and data switches.

The framework itself is fixed; this block offers no save API.  A stored ``templates`` row
with id ``dd.fund`` overrides the defaults key by key; a value of the wrong type falls
back to the default for that key.
"""

import json

from panel import clock
from panel.briefing.repo import MAX_TEXT, TemplateError, check_fields, clean_input

DD_TEMPLATE_ID = "dd.fund"
DD_TEMPLATE_KIND = "dd"
DD_TEMPLATE_NAME = "基金尽调"
DEFAULT_PARAMS: dict = {
    "writing": "结论先行，只根据资料写，不评价好坏、不给买卖建议、不做业绩预测。",
    "max_chars": 150,
    "tone": "客观、简洁",
    "include_personnel_notices": True,
    "include_holdings": True,
    "include_library": True,
}
FIELDS: list[dict] = [
    {"key": "writing", "label": "写作要求", "type": "textarea", "max_len": MAX_TEXT},
    {"key": "max_chars", "label": "每个检查点字数上限", "type": "int", "min": 50, "max": 400},
    {"key": "tone", "label": "口吻", "type": "text", "max_len": MAX_TEXT},
    {"key": "include_personnel_notices", "label": "带入近一年人事公告", "type": "bool"},
    {"key": "include_holdings", "label": "带入前十大持仓", "type": "bool"},
    {"key": "include_library", "label": "检索资料库", "type": "bool"},
]
DEFAULTS = DEFAULT_PARAMS
NON_EMPTY = ("writing", "tone")


def _valid(key: str, value) -> bool:
    default = DEFAULT_PARAMS[key]
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        return isinstance(value, int) and not isinstance(value, bool) and value > 0
    if isinstance(default, str):
        return isinstance(value, str) and bool(value.strip())
    return False


def _merge(stored) -> dict:
    params = dict(DEFAULT_PARAMS)
    if isinstance(stored, dict):
        for key in DEFAULT_PARAMS:
            if key in stored and _valid(key, stored[key]):
                params[key] = stored[key]
    return params


def get_template(conn) -> dict:
    row = conn.execute(
        "SELECT params_json FROM templates WHERE id=?", (DD_TEMPLATE_ID,)
    ).fetchone()
    stored = None
    if row is not None:
        try:
            stored = json.loads(row["params_json"])
        except (TypeError, ValueError):
            stored = None
    return {
        "id": DD_TEMPLATE_ID,
        "kind": DD_TEMPLATE_KIND,
        "name": DD_TEMPLATE_NAME,
        "params": _merge(stored),
        "builtin": 1,
    }


def save_template(conn, params: dict) -> dict:
    """Merge ``params`` (only keys in FIELDS) over the current values, validate, persist."""
    row = conn.execute(
        "SELECT params_json FROM templates WHERE id=?", (DD_TEMPLATE_ID,)
    ).fetchone()
    stored = None
    if row is not None:
        try:
            stored = json.loads(row["params_json"])
        except (TypeError, ValueError):
            stored = None
    merged = {**_merge(stored), **clean_input(FIELDS, params)}
    check_fields(FIELDS, merged, non_empty=NON_EMPTY)
    updated_at = clock.stamp()
    conn.execute(
        "INSERT INTO templates (id, kind, name, params_json, builtin, updated_at)"
        " VALUES (?, ?, ?, ?, 1, ?)"
        " ON CONFLICT(id) DO UPDATE SET params_json=excluded.params_json,"
        " builtin=1, updated_at=excluded.updated_at",
        (DD_TEMPLATE_ID, DD_TEMPLATE_KIND, DD_TEMPLATE_NAME, json.dumps(merged, ensure_ascii=False), updated_at),
    )
    conn.commit()
    return get_template(conn)


def reset_template(conn) -> dict:
    conn.execute("DELETE FROM templates WHERE id=?", (DD_TEMPLATE_ID,))
    conn.commit()
    return get_template(conn)
