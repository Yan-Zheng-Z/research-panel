"""The builtin "行业研究" template: only writing wishes and data switches.

The framework itself is fixed.  A stored ``templates`` row with id ``industry.default``
overrides the defaults key by key; a value of the wrong type falls back to the default.
The default row is written on the first read.
"""

import json

from panel import clock
from panel.briefing.repo import MAX_TEXT, reset_builtin, save_builtin

TEMPLATE_ID = "industry.default"
TEMPLATE_KIND = "industry"
TEMPLATE_NAME = "行业研究"
DEFAULT_PARAMS: dict = {
    "writing": "",
    "tone": "",
    "max_chars": 150,
    "include_market": True,
    "include_report_heat": True,
}
FIELDS: list[dict] = [
    {"key": "writing", "label": "写作要求", "type": "textarea", "max_len": MAX_TEXT},
    {"key": "max_chars", "label": "每个要点字数上限", "type": "int", "min": 50, "max": 400},
    {"key": "tone", "label": "口吻", "type": "text", "max_len": MAX_TEXT},
    {"key": "include_market", "label": "带入行情数据", "type": "bool"},
    {"key": "include_report_heat", "label": "带入研报热度", "type": "bool"},
]
DEFAULTS = DEFAULT_PARAMS
NON_EMPTY = ()


def _valid(key: str, value) -> bool:
    default = DEFAULT_PARAMS[key]
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        spec = next(f for f in FIELDS if f["key"] == key)
        return (isinstance(value, int) and not isinstance(value, bool)
                and spec["min"] <= value <= spec["max"])
    if isinstance(default, str):
        return isinstance(value, str)
    return False


def _merge(stored) -> dict:
    params = dict(DEFAULT_PARAMS)
    if isinstance(stored, dict):
        for key in DEFAULT_PARAMS:
            if key in stored and _valid(key, stored[key]):
                params[key] = stored[key]
    return params


def get_template(conn) -> dict:
    """Writes the default row on first read, so the caller must hold ctx.lock."""
    row = conn.execute(
        "SELECT params_json FROM templates WHERE id=?", (TEMPLATE_ID,)
    ).fetchone()
    stored = None
    if row is None:
        conn.execute(
            "INSERT INTO templates (id, kind, name, params_json, builtin, updated_at)"
            " VALUES (?, ?, ?, ?, 1, ?)",
            (TEMPLATE_ID, TEMPLATE_KIND, TEMPLATE_NAME,
             json.dumps(DEFAULT_PARAMS, ensure_ascii=False), clock.stamp()),
        )
        conn.commit()
    else:
        try:
            stored = json.loads(row["params_json"])
        except (TypeError, ValueError):
            stored = None
    return {
        "id": TEMPLATE_ID,
        "kind": TEMPLATE_KIND,
        "name": TEMPLATE_NAME,
        "params": _merge(stored),
        "builtin": 1,
    }


def save_template(conn, params: dict) -> dict:
    """Merge ``params`` (only keys in FIELDS) over the current values, validate, persist."""
    save_builtin(conn, TEMPLATE_ID, TEMPLATE_KIND, TEMPLATE_NAME, FIELDS, _merge, NON_EMPTY, params)
    return get_template(conn)


def reset_template(conn) -> dict:
    reset_builtin(conn, TEMPLATE_ID)
    return get_template(conn)
