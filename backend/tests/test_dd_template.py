"""Builtin due-diligence template: defaults and per-key fallback for bad params."""

import json

from panel import clock
from panel.dd import template


def test_template_defaults_and_bad_params(conn):
    got = template.get_template(conn)
    assert got["id"] == template.DD_TEMPLATE_ID == "dd.fund"
    assert got["kind"] == "dd"
    assert got["name"] == "基金尽调"
    assert got["builtin"] == 1
    assert got["params"] == template.DEFAULT_PARAMS
    assert template.DEFAULT_PARAMS["max_chars"] == 150

    params = {
        "writing": "只写事实",
        "max_chars": "很多",  # wrong type
        "tone": 3,  # wrong type
        "include_holdings": False,
        "include_library": "yes",  # wrong type
        "unknown": 1,
    }
    conn.execute(
        "INSERT INTO templates (id, kind, name, params_json, builtin, updated_at)"
        " VALUES (?, 'dd', '基金尽调', ?, 1, ?)",
        ("dd.fund", json.dumps(params, ensure_ascii=False), clock.stamp()),
    )
    conn.commit()
    got = template.get_template(conn)
    assert got["params"]["writing"] == "只写事实"
    assert got["params"]["include_holdings"] is False
    assert got["params"]["max_chars"] == 150
    assert got["params"]["tone"] == template.DEFAULT_PARAMS["tone"]
    assert got["params"]["include_library"] is True
    assert "unknown" not in got["params"]

    conn.execute("UPDATE templates SET params_json='not json' WHERE id='dd.fund'")
    conn.commit()
    assert template.get_template(conn)["params"] == template.DEFAULT_PARAMS
