import datetime as dt
import io

import openpyxl
import pytest

from panel.dd import nav_table as nt


def _xlsx(rows) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_detects_columns_below_title_rows():
    data = _xlsx([
        ["某某私募基金净值表", None, None],
        [None, None, None],
        ["净值日期", "单位净值", "累计净值"],
        [dt.datetime(2024, 1, 2), 1.0234, 1.2234],
    ])
    rows = nt.read_rows(data, "xlsx")
    cols = nt.detect_columns(rows)
    assert cols is not None
    assert cols["header_row"] == 2 and cols["date"] == 0 and cols["value"] == 1
    assert cols["value_name"] == "单位净值"
    assert nt.series(rows, cols) == [{"date": "2024-01-02", "value": 1.0234}]


def test_parses_mixed_date_formats():
    data = _xlsx([
        ["日期", "单位净值"],
        [dt.datetime(2024, 1, 1), 1.0],
        ["2024/1/2", 1.1],
        ["20240103", 1.2],
        ["45295", 1.3],  # 2024-01-04
        ["合计", 9.9],
    ])
    rows = nt.read_rows(data, "xlsx")
    pts = nt.series(rows, nt.detect_columns(rows))
    assert [p["date"] for p in pts] == ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04"]
    assert len(pts) == 4


def test_prefers_unit_nav_over_accumulated():
    rows = [["日期", "累计净值", "单位净值"], ["2024-01-02", "2.0", "1.0"]]
    cols = nt.detect_columns(rows)
    assert cols["value"] == 2 and cols["value_name"] == "单位净值"
    rows = [["日期", "复权净值", "累计净值"], ["2024-01-02", "3.0", "2.0"]]
    assert nt.detect_columns(rows)["value_name"] == "累计净值"


def test_csv_gb18030():
    data = "净值日期,单位净值\n2024-01-02,\"1,002.5\"\n2024-01-03,1.0300\n".encode("gb18030")
    rows = nt.read_rows(data, "csv")
    cols = nt.detect_columns(rows)
    assert cols is not None
    assert nt.series(rows, cols) == [{"date": "2024-01-02", "value": 1002.5}, {"date": "2024-01-03", "value": 1.03}]
    with pytest.raises(nt.TableError):
        nt.read_rows(b"x", "xls")


def test_unknown_layout_returns_none():
    assert nt.detect_columns([["名称", "数量"], ["a", "1"]]) is None
    # 有日期列但没有净值列
    assert nt.detect_columns([["日期", "备注"]]) is None


def test_custody_daily_valuation_sheets():
    f1 = nt.read_rows(_xlsx([
        ["某产品估值表"], ["估值日期：2024-01-02"], ["科目", "金额"],
        ["单位净值", 1.0234], ["累计单位净值", 1.5],
    ]), "xlsx")
    f2 = nt.read_rows(_xlsx([
        ["估值日期", "2024-01-03"], ["单位净值", None, "1.0300"],
    ]), "xlsx")
    pts = nt.custody_points([f1, f2])
    assert pts == [{"date": "2024-01-02", "value": 1.0234}, {"date": "2024-01-03", "value": 1.03}]


def test_compare_flags_diff_at_threshold():
    nav = [{"date": "2024-01-02", "value": 1.0234}, {"date": "2024-01-03", "value": 1.0300},
           {"date": "2024-01-04", "value": 1.0}]
    cus = [{"date": "2024-01-02", "value": 1.0232}, {"date": "2024-01-03", "value": 1.0299},
           {"date": "2024-01-09", "value": 1.0}]
    r = nt.compare(nav, cus)
    assert r["matched"] == 1 and r["custody_only"] == 1
    assert r["differ"] == [{"date": "2024-01-02", "manager": 1.0234, "custody": 1.0232, "diff": 0.0002}]


def test_detects_unit_nav_with_yuan_suffix():
    for name in ("单位净值(元)", "单位净值（元）", "基金单位净值", "份额净值", " 单位 净值 "):
        cols = nt.detect_columns([["日期", name], ["2024-01-02", "1.01"]])
        assert cols is not None and cols["value"] == 1, name
    cols = nt.detect_columns([["日期", "份额累计净值", "基金单位净值(元)"]])
    assert cols["value"] == 2


def test_detects_unit_nav_with_other_unit_suffixes():
    for name in ("单位净值(元/份)", "单位净值（人民币元）", "累计净值(元/单位)"):
        cols = nt.detect_columns([["净值日期", name], ["2024-01-02", "1.01"]])
        assert cols is not None and cols["value"] == 1, name


def test_prefers_nav_date_over_inception_date():
    rows = [["成立日期", "净值日期", "单位净值"], ["2020-05-06", "2024-01-02", "1.01"],
            ["2020-05-06", "2024-01-03", "1.02"]]
    cols = nt.detect_columns(rows)
    assert cols["date"] == 1
    assert len(nt.series(rows, cols)) == 2
    cols = nt.detect_columns([["成立日期", "日期", "单位净值"]])
    assert cols["date"] == 1
    cols = nt.detect_columns([["成立日期", "估值日期", "单位净值"]])
    assert cols["date"] == 1


def test_parse_date_chinese_format():
    assert nt._parse_date("2024年01月02日") == "2024-01-02"
    assert nt._parse_date("2024年1月2日") == "2024-01-02"


def test_custody_valuation_date_without_colon():
    rows = [["成立日期", "2020-05-06"], ["估值日期 2024-01-02"], ["单位净值", "1.0234"]]
    assert nt.custody_points([rows]) == [{"date": "2024-01-02", "value": 1.0234}]


def test_custody_valuation_date_chinese_format():
    rows = [["估值日期：2024年01月02日"], ["单位净值", "1.0234"]]
    assert nt.custody_points([rows]) == [{"date": "2024-01-02", "value": 1.0234}]


def test_custody_label_without_parsable_date_gives_nothing():
    rows = [["成立日期", "2020-05-06"], ["估值日期：待定"], ["单位净值", "1.0234"]]
    assert nt.custody_points([rows]) == []


def test_custody_without_label_scans_first_rows():
    rows = [["某产品估值表", "2024-01-05"], ["单位净值", "1.0234"]]
    assert nt.custody_points([rows]) == [{"date": "2024-01-05", "value": 1.0234}]


def test_read_rows_resets_bogus_dimensions():
    import zipfile
    data = _xlsx([["日期", "单位净值"], ["2024-01-02", 1.01], ["2024-01-03", 1.02]])
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            body = src.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                body = body.replace(b'<dimension ref="A1:B3"/>', b'<dimension ref="A1"/>')
                assert b'<dimension ref="A1"/>' in body
            dst.writestr(info, body)
    rows = nt.read_rows(out.getvalue(), "xlsx")
    assert rows[2] == ["2024-01-03", "1.02"]
