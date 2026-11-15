"""Field definitions, save and reset for the three builtin templates."""

import json

import pytest

from panel.briefing import repo as briefing
from panel.briefing.repo import TemplateError
from panel.dd import template as dd
from panel.industry_research import template as industry

MODULES = {"briefing": briefing, "dd": dd, "industry": industry}
EXPECTED_KEYS = {
    "briefing": ["highlight_count", "tone", "focus", "extra"],
    "dd": ["writing", "max_chars", "tone", "include_personnel_notices",
           "include_holdings", "include_library"],
    "industry": ["writing", "max_chars", "tone", "include_market", "include_report_heat"],
}
ROW_ID = {"briefing": "briefing", "dd": dd.DD_TEMPLATE_ID, "industry": industry.TEMPLATE_ID}
BAD = {
    "briefing": ("highlight_count", 6),
    "dd": ("max_chars", 0),
    "industry": ("include_market", "yes"),
}


def test_fields_cover_editable_params():
    for name, module in MODULES.items():
        assert [f["key"] for f in module.FIELDS] == EXPECTED_KEYS[name]
        assert all(f["label"] and f["type"] in {"text", "textarea", "int", "bool"}
                   for f in module.FIELDS)
        assert "model" not in {f["key"] for f in module.FIELDS}
        assert set(EXPECTED_KEYS[name]) <= set(module.DEFAULTS)


def test_save_merges_partial_params(conn):
    saved = dd.save_template(conn, {"max_chars": 200})
    assert saved["params"]["max_chars"] == 200
    assert saved["params"]["writing"] == dd.DEFAULT_PARAMS["writing"]
    saved = dd.save_template(conn, {"include_holdings": False})
    assert saved["params"]["max_chars"] == 200
    assert saved["params"]["include_holdings"] is False
    saved = industry.save_template(conn, {"writing": "  只写事实  "})
    assert saved["params"]["writing"] == "只写事实"
    assert saved["params"]["max_chars"] == 150
    saved = briefing.save_template(conn, {"highlight_count": 4})
    assert saved["params"]["highlight_count"] == 4
    assert saved["params"]["tone"] == briefing.BUILTIN_PARAMS["tone"]
    assert briefing.save_template(conn, {"extra": " 多看政策 "})["params"]["extra"] == "多看政策"


def test_save_rejects_invalid_values(conn):
    for name, (field, value) in BAD.items():
        module = MODULES[name]
        before = module.get_template(conn)["params"]
        with pytest.raises(TemplateError) as error:
            module.save_template(conn, {field: value})
        assert error.value.field == field
        assert module.get_template(conn)["params"] == before
    for module, field, value in [
        (dd, "tone", "  "), (dd, "writing", ""), (dd, "max_chars", 401),
        (dd, "max_chars", 49), (dd, "tone", "口" * 501),
        (industry, "max_chars", True), (industry, "writing", "写" * 501),
        (briefing, "focus", "重" * 501), (briefing, "highlight_count", True),
    ]:
        with pytest.raises(TemplateError) as error:
            module.save_template(conn, {field: value})
        assert error.value.field == field
    assert industry.save_template(conn, {"writing": "", "tone": ""})["params"]["writing"] == ""


def test_save_survives_bad_stored_values(conn):
    conn.execute(
        "INSERT INTO templates (id, kind, name, params_json, builtin, updated_at)"
        " VALUES ('dd.fund', 'dd', '基金尽调', ?, 1, '2026-01-01 00:00:00')",
        (json.dumps({"max_chars": "很多", "tone": "冷静"}),),
    )
    conn.commit()
    saved = dd.save_template(conn, {"include_library": False})
    assert saved["params"]["max_chars"] == 150 and saved["params"]["tone"] == "冷静"
    conn.execute(
        "INSERT INTO templates (id, kind, name, params_json, builtin, updated_at)"
        " VALUES ('briefing', 'briefing', '晨报', ?, 0, '2026-01-01 00:00:00')",
        (json.dumps({"highlight_count": 99, "focus": "风险"}),),
    )
    conn.commit()
    saved = briefing.save_template(conn, {"tone": "克制"})
    assert saved["params"]["highlight_count"] == 3 and saved["params"]["focus"] == "风险"


def test_reset_restores_defaults(conn):
    for module in MODULES.values():
        default = module.get_template(conn)["params"]
        key = module.FIELDS[0]["key"]
        value = 5 if key == "highlight_count" else "改过"
        module.save_template(conn, {key: value})
        assert module.get_template(conn)["params"][key] == value
        assert module.reset_template(conn)["params"] == default
        assert module.get_template(conn)["params"] == default
    assert conn.execute("SELECT 1 FROM templates WHERE id='briefing'").fetchone() is None


def test_unknown_keys_ignored(conn):
    for module in MODULES.values():
        saved = module.save_template(conn, {"bogus": 1, "model": "deepseek-v4-pro"})
        assert "bogus" not in saved["params"]
    assert briefing.get_template(conn)["params"]["model"] is None
    for module in (dd, industry):
        assert set(module.get_template(conn)["params"]) == set(module.DEFAULT_PARAMS)


def test_stored_int_out_of_range_falls_back(conn):
    for module, row_id, kind in [(dd, "dd.fund", "dd"), (industry, "industry.default", "industry")]:
        conn.execute("DELETE FROM templates WHERE id=?", (row_id,))
        conn.execute(
            "INSERT INTO templates (id, kind, name, params_json, builtin, updated_at)"
            " VALUES (?, ?, 'x', ?, 1, '2026-01-01 00:00:00')",
            (row_id, kind, json.dumps({"max_chars": 5000, "tone": "冷静"})),
        )
        conn.commit()
        assert module.get_template(conn)["params"]["max_chars"] == 150
        saved = module.save_template(conn, {"tone": "平实"})
        assert saved["params"]["max_chars"] == 150 and saved["params"]["tone"] == "平实"
