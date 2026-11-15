from panel.industry_research import repo, template


def _record(status="done", at="2026-11-15T10:00:00"):
    return {"status": status, "created_at": at, "model": "deepseek-flash",
            "prompt_tokens": 1, "completion_tokens": 2, "template": {"a": 1},
            "sources": [{"id": "S1"}], "content": {"parts": []}, "error": None}


def test_migration_014_tables(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert {"industry_reports", "stock_industries", "idx_industry_reports_target"} <= names
    assert {r[1] for r in conn.execute("PRAGMA table_info(industry_reports)")} >= {
        "target_kind", "target", "status", "template_json", "sources_json", "content_json"}
    assert {r[1] for r in conn.execute("PRAGMA table_info(stock_industries)")} == {
        "code", "industry", "origin", "source_name", "updated_at"}


def test_report_versions_newest_first(conn):
    a = repo.insert_report(conn, "industry", "白酒", _record(at="2026-11-15T10:00:00"))
    b = repo.insert_report(conn, "industry", "白酒", _record(at="2026-11-15T11:00:00"))
    repo.insert_report(conn, "industry", "银行", _record())
    assert [r["id"] for r in repo.list_reports(conn, "industry", "白酒")] == [b, a]
    assert repo.get_report(conn, a)["sources"] == [{"id": "S1"}]
    assert repo.get_report(conn, 999) is None
    running = repo.insert_report(conn, "industry", "白酒", _record(status="running"))
    assert repo.latest_running(conn, "industry", "白酒")["id"] == running
    repo.save_report(conn, running, _record(status="done"))
    assert repo.latest_running(conn, "industry", "白酒") is None


def test_user_choice_not_overwritten_by_auto(conn):
    repo.set_stock_industry(conn, "600519", "白酒", "report", "食品饮料")
    assert repo.get_stock_industry(conn, "600519")["origin"] == "report"
    repo.set_stock_industry(conn, "600519", "酿酒", "profile")
    assert repo.get_stock_industry(conn, "600519")["industry"] == "酿酒"
    repo.set_stock_industry(conn, "600519", "白酒Ⅱ", "user")
    repo.set_stock_industry(conn, "600519", "其他", "report")
    got = repo.get_stock_industry(conn, "600519")
    assert got["industry"] == "白酒Ⅱ" and got["origin"] == "user"
    repo.set_stock_industry(conn, "600519", "白酒Ⅲ", "user")
    assert repo.get_stock_industry(conn, "600519")["industry"] == "白酒Ⅲ"
    assert repo.get_stock_industry(conn, "000000") is None


def test_stocks_for_industry_lists_instruments(conn):
    conn.execute("INSERT INTO instruments (kind, code, name) VALUES ('stock', '600519', '贵州茅台')")
    conn.execute("INSERT INTO instruments (kind, code, name) VALUES ('fund', '600519', '基金')")
    conn.execute("INSERT INTO instruments (kind, code, name) VALUES ('stock', '000858', '五粮液')")
    conn.commit()
    repo.set_stock_industry(conn, "600519", "白酒", "report")
    repo.set_stock_industry(conn, "000858", "银行", "report")
    repo.set_stock_industry(conn, "300001", "白酒", "report")
    got = repo.stocks_for_industry(conn, "白酒")
    assert [(g["code"], g["name"]) for g in got] == [("600519", "贵州茅台")]
    assert isinstance(got[0]["instrument_id"], int)


def test_template_defaults(conn):
    t = template.get_template(conn)
    assert t["id"] == "industry.default" and t["kind"] == "industry" and t["name"] == "行业研究"
    assert t["params"] == template.DEFAULT_PARAMS
    assert conn.execute("SELECT 1 FROM templates WHERE id='industry.default'").fetchone()
    conn.execute("UPDATE templates SET params_json=? WHERE id='industry.default'",
                 ('{"max_chars": "x", "tone": "简洁", "include_market": false}',))
    conn.commit()
    p = template.get_template(conn)["params"]
    assert p["max_chars"] == 150 and p["tone"] == "简洁" and p["include_market"] is False
