import json

from panel import clock
from panel.monitor import repo


def test_alert_unique_per_rule_instrument_day(conn):
    first = repo.add_alert(conn, "drop", 1, "2026-11-10", "t", "b")
    assert isinstance(first, int)
    assert repo.add_alert(conn, "drop", 1, "2026-11-10", "t2", "b2") is None
    assert repo.add_alert(conn, "drop", 1, "2026-11-11", "t", "b") is not None
    assert repo.add_alert(conn, "drop", 2, "2026-11-10", "t", "b") is not None


def test_pending_and_mark_notified(conn):
    a = repo.add_alert(conn, "r", 1, "2026-11-10", "t", "b")
    b = repo.add_alert(conn, "r", 2, "2026-11-10", "t", "b")
    assert {x["id"] for x in repo.pending_notifications(conn)} == {a, b}
    repo.mark_notified(conn, [a])
    assert [x["id"] for x in repo.pending_notifications(conn)] == [b]
    assert len(repo.list_alerts(conn)) == 2
    repo.mark_read(conn, [a, b])
    assert all(x["read_at"] for x in repo.list_alerts(conn))
    repo.mark_read(conn, [])


def _row(code, **kw):
    base = {"code": code, "name": code, "fund_type": "混合型", "scale_yi": 10.0,
            "inception": "2015-01-01", "managers": "甲", "tenure_years": 3.0,
            "ret_1y": 10.0}
    base.update(kw)
    return base


def test_fund_stats_upsert_keeps_detail(conn):
    repo.upsert_fund_stats(conn, [_row("000001")])
    repo.update_fund_detail(conn, "000001", 12.5, 1.1, 8.0)
    repo.upsert_fund_stats(conn, [_row("000001", ret_1y=20.0)])
    got = repo.query_fund_stats(conn, {}, 10)[0]
    assert got["ret_1y"] == 20.0
    assert got["max_dd"] == 12.5 and got["sharpe"] == 1.1 and got["ann_ret_3y"] == 8.0
    assert got["detail_at"]


def test_query_fund_stats_criteria(conn):
    today = clock.today_cn()
    recent = f"{today.year - 1}-01-01"
    repo.upsert_fund_stats(conn, [
        _row("A", fund_type="股票型", scale_yi=5, ret_1y=30, tenure_years=5),
        _row("B", fund_type="混合型", scale_yi=50, ret_1y=20, tenure_years=1),
        _row("C", fund_type="混合型", scale_yi=20, ret_1y=5, inception=recent),
        _row("D", fund_type="混合型", scale_yi=None, ret_1y=None),
    ])
    for code, dd, sh in (("A", 10, 1.5), ("B", 25, 0.5), ("C", 5, 2.0)):
        repo.update_fund_detail(conn, code, dd, sh, 8.0)

    def codes(c):
        return [r["code"] for r in repo.query_fund_stats(conn, c, 10)]

    assert codes({}) == ["A", "B", "C", "D"]
    assert codes({"types": ["股票型"]}) == ["A"]
    assert codes({"scale_min": 10, "scale_max": 30}) == ["C"]
    assert codes({"inception_years_min": 3}) == ["A", "B", "D"]
    assert codes({"ret_1y_min": 10}) == ["A", "B"]
    assert codes({"max_dd_max": 12}) == ["A", "C"]
    assert codes({"sharpe_min": 1.0}) == ["A", "C"]
    assert codes({"tenure_years_min": 3}) == ["A", "C", "D"]
    assert codes({"ann_ret_3y_min": 7}) == ["A", "B", "C"]
    assert len(repo.query_fund_stats(conn, {}, 2)) == 2


def test_schemes_crud(conn):
    sid = repo.save_scheme(conn, "方案1", {"ret_1y_min": 10})
    assert repo.get_scheme(conn, sid)["criteria"] == {"ret_1y_min": 10}
    assert [s["name"] for s in repo.list_schemes(conn)] == ["方案1"]
    repo.set_scheme_result(conn, sid, ["000001", "000002"], "2026-11-10 10:00:00")
    s = repo.get_scheme(conn, sid)
    assert s["last_codes"] == ["000001", "000002"]
    assert s["last_run_at"] == "2026-11-10 10:00:00"
    assert json.loads(conn.execute(
        "SELECT last_codes_json FROM screen_schemes").fetchone()[0]) == ["000001", "000002"]
    assert repo.save_scheme(conn, "方案1", {"x": 1}) == sid
    assert repo.get_scheme(conn, sid)["criteria"] == {"x": 1}
    repo.delete_scheme(conn, sid)
    assert repo.get_scheme(conn, sid) is None


def test_fund_stats_none_never_overwrites(conn):
    repo.upsert_fund_stats(conn, [_row("000001")])
    repo.upsert_fund_stats(conn, [{"code": "000001", "ret_1y": 7.0}])
    got = repo.query_fund_stats(conn, {}, 10)[0]
    assert got["ret_1y"] == 7.0 and got["scale_yi"] == 10.0 and got["managers"] == "甲"
    repo.update_fund_detail(conn, "000001", 12.5, 1.1, 8.0)
    repo.update_fund_detail(conn, "000001", 9.0, None, None)
    got = repo.query_fund_stats(conn, {}, 10)[0]
    assert got["max_dd"] == 9.0 and got["sharpe"] == 1.1 and got["ann_ret_3y"] == 8.0


def test_query_fund_types_match_real_type_prefixes(conn):
    # real fund_types values carry a sub-type after "-" (or a note in full-width brackets)
    repo.upsert_fund_stats(conn, [
        _row("A", fund_type="混合型-偏股", ret_1y=50),
        _row("B", fund_type="债券型-长债", ret_1y=40),
        _row("C", fund_type="指数型-股票", ret_1y=30),
        _row("D", fund_type="QDII-普通股票", ret_1y=20),
        _row("E", fund_type="FOF-稳健型", ret_1y=10),
        _row("F", fund_type="商品（不含QDII）", ret_1y=5),
        _row("G", fund_type="股票型", ret_1y=4),
        _row("H", fund_type="混合型基金", ret_1y=3),  # not the "混合型" family by prefix rule
    ])

    def codes(types):
        return [r["code"] for r in repo.query_fund_stats(conn, {"types": types}, 10)]

    assert codes(["混合型"]) == ["A"]
    assert codes(["债券型", "指数型"]) == ["B", "C"]
    assert codes(["QDII"]) == ["D"]
    assert codes(["FOF"]) == ["E"]
    assert codes(["商品"]) == ["F"]
    assert codes(["股票型"]) == ["G"]
    assert codes(["混合型-偏股"]) == ["A"]  # a full value still matches exactly


def test_editing_scheme_criteria_resets_last_result(conn):
    sid = repo.save_scheme(conn, "方案1", {"ret_1y_min": 10})
    repo.set_scheme_result(conn, sid, ["000001"], "2026-11-10 10:00:00")
    assert repo.save_scheme(conn, "方案1", {"ret_1y_min": 10}) == sid  # same criteria: kept
    assert repo.get_scheme(conn, sid)["last_codes"] == ["000001"]
    repo.save_scheme(conn, "方案1", {"ret_1y_min": 20})  # changed: old result no longer applies
    s = repo.get_scheme(conn, sid)
    assert s["criteria"] == {"ret_1y_min": 20}
    assert s["last_codes"] is None and s["last_run_at"] is None


def test_mark_notified_keeps_first_stamp(conn, cn_clock):
    from datetime import datetime

    a = repo.add_alert(conn, "r", 1, "2026-11-10", "t", "b")
    cn_clock.now = datetime(2026, 11, 10, 10, 0, 0)
    repo.mark_notified(conn, [a])
    cn_clock.now = datetime(2026, 11, 10, 11, 0, 0)
    repo.mark_notified(conn, [a])
    assert repo.list_alerts(conn)[0]["notified_at"] == "2026-11-10T10:00:00"


def test_update_fund_detail_unknown_code_returns_false(conn):
    repo.upsert_fund_stats(conn, [_row("000001")])
    assert repo.update_fund_detail(conn, "000001", 1.0, 1.0, 1.0) is True
    assert repo.update_fund_detail(conn, "999999", 1.0, 1.0, 1.0) is False
    assert conn.execute("SELECT COUNT(*) FROM fund_stats").fetchone()[0] == 1


def test_empty_types_list_means_no_filter(conn):
    repo.upsert_fund_stats(conn, [_row("A", fund_type="股票型"), _row("B", fund_type=None)])
    assert {r["code"] for r in repo.query_fund_stats(conn, {"types": []}, 10)} == {"A", "B"}


def test_combined_criteria_are_and(conn):
    repo.upsert_fund_stats(conn, [
        _row("A", fund_type="股票型", scale_yi=5, ret_1y=30),
        _row("B", fund_type="股票型", scale_yi=50, ret_1y=30),
        _row("C", fund_type="混合型-偏股", scale_yi=5, ret_1y=30),
        _row("D", fund_type="股票型", scale_yi=5, ret_1y=1),
        _row("E", fund_type="股票型", scale_yi=5, ret_1y=30),
    ])
    for code in "ABCD":
        repo.update_fund_detail(conn, code, 10.0, 1.0, 8.0)
    repo.update_fund_detail(conn, "E", 10.0, 0.1, 8.0)
    got = repo.query_fund_stats(conn, {"types": ["股票型"], "scale_max": 10, "ret_1y_min": 10, "sharpe_min": 0.5}, 10)
    assert [r["code"] for r in got] == ["A"]


def test_inception_boundary_is_inclusive(conn, cn_clock):
    from datetime import datetime

    cn_clock.now = datetime(2026, 11, 10, 10, 0, 0)
    repo.upsert_fund_stats(conn, [
        _row("A", inception="2023-11-10"),  # exactly 3 years
        _row("B", inception="2023-11-11"),  # one day short
    ])
    assert [r["code"] for r in repo.query_fund_stats(conn, {"inception_years_min": 3}, 10)] == ["A"]


def test_stale_fund_stats_rows_do_not_match(conn, cn_clock):
    from datetime import datetime

    cn_clock.now = datetime(2026, 10, 1, 16, 0, 0)
    repo.upsert_fund_stats(conn, [_row("GONE"), _row("OLDBUTOK")])
    cn_clock.now = datetime(2026, 11, 4, 16, 0, 0)
    repo.upsert_fund_stats(conn, [_row("WEEK")])  # 6 days before the latest refresh: still matches
    cn_clock.now = datetime(2026, 11, 10, 16, 0, 0)
    repo.upsert_fund_stats(conn, [_row("NEW"), _row("OLDBUTOK")])
    # GONE was last seen > 7 days before the latest refresh: kept in the table, but no longer matches
    assert {r["code"] for r in repo.query_fund_stats(conn, {}, 10)} == {"NEW", "OLDBUTOK", "WEEK"}
    assert conn.execute("SELECT COUNT(*) FROM fund_stats").fetchone()[0] == 4


def test_resaving_unsorted_legacy_criteria_keeps_result(conn):
    conn.execute(
        "INSERT INTO screen_schemes (name, criteria_json, created_at, last_codes_json, last_run_at)"
        " VALUES ('旧方案', '{\"scale_max\": 30, \"ret_1y_min\": 10}', '2026-11-01T10:00:00', '[\"000001\"]',"
        " '2026-11-01T10:00:00')"
    )
    conn.commit()
    sid = repo.save_scheme(conn, "旧方案", {"ret_1y_min": 10, "scale_max": 30})
    s = repo.get_scheme(conn, sid)
    assert s["last_codes"] == ["000001"] and s["last_run_at"] == "2026-11-01T10:00:00"
    repo.save_scheme(conn, "旧方案", {"ret_1y_min": 20, "scale_max": 30})
    assert repo.get_scheme(conn, sid)["last_codes"] is None
