"""私募净值表与托管估值表的读取与核对。纯函数，不碰数据库和网络。"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re

_EXCEL_EPOCH = dt.date(1899, 12, 30)
_VALUE_PRIORITY = ("单位净值", "累计净值", "复权净值", "净值")
_DATE_PRIORITY = ("净值日期", "估值日期")
_EPS = 1e-9


class TableError(Exception):
    pass


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def read_rows(data: bytes, ext: str) -> list[list[str]]:
    ext = (ext or "").lower().lstrip(".")
    try:
        if ext == "xlsx":
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            try:
                for ws in wb.worksheets:
                    ws.reset_dimensions()  # stored dimensions can be wrong; read every row
                    rows = [[_cell(v) for v in r] for r in ws.iter_rows(values_only=True)]
                    if any(c.strip() for r in rows for c in r):
                        return rows
            finally:
                wb.close()
            return []
        if ext == "csv":
            text = None
            for enc in ("utf-8-sig", "gb18030"):
                try:
                    text = data.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if text is None:
                raise TableError("未能识别")
            return [list(r) for r in csv.reader(io.StringIO(text))]
    except TableError:
        raise
    except Exception:
        raise TableError("未能识别") from None
    raise TableError("未能识别")


def _parse_date(s: str) -> str | None:
    s = (s or "").strip()
    if not s:
        return None
    s = re.sub(r"[ T]+\d{1,2}:\d{2}(:\d{2})?(\.\d+)?$", "", s)
    try:
        m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
        if m:
            return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日?", s)
        if m:
            return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        if re.fullmatch(r"\d{8}", s):
            return dt.date(int(s[:4]), int(s[4:6]), int(s[6:])).isoformat()
        if re.fullmatch(r"\d{5}(\.0+)?", s):
            n = int(float(s))
            if 30000 <= n <= 60000:
                return (_EXCEL_EPOCH + dt.timedelta(days=n)).isoformat()
    except ValueError:
        return None
    return None


def _parse_num(s: str) -> float | None:
    t = re.sub(r"[,\s]", "", s or "")
    if not t:
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return v if v == v and abs(v) != float("inf") else None


def _norm_header(c: str) -> str:
    """'基金单位净值(元)' -> '单位净值'; '份额净值' -> '净值'."""
    t = re.sub(r"\s+", "", c or "")
    t = re.sub(r"[(（][^()（）]*元[^()（）]*[)）]$", "", t)
    return re.sub(r"^(基金|份额)", "", t)


def _date_column(cells: list[str]) -> int | None:
    """净值日期/估值日期 first, then an exact 日期/date, then any other 日期 header."""
    for name in _DATE_PRIORITY:
        if name in cells:
            return cells.index(name)
    exact = next((j for j, c in enumerate(cells) if c == "日期" or c.lower() == "date"), None)
    if exact is not None:
        return exact
    return next((j for j, c in enumerate(cells) if "日期" in c), None)


def detect_columns(rows: list[list[str]]) -> dict | None:
    for i, row in enumerate(rows[:15]):
        cells = [_norm_header(c) for c in row]
        date_idx = _date_column(cells)
        if date_idx is None:
            continue
        for name in _VALUE_PRIORITY:
            for j, c in enumerate(cells):
                if c == name:
                    return {"header_row": i, "date": date_idx, "value": j, "value_name": name}
    return None


def series(rows: list[list[str]], cols: dict) -> list[dict]:
    out: dict[str, float] = {}
    for row in rows[cols["header_row"] + 1:]:
        if max(cols["date"], cols["value"]) >= len(row):
            continue
        d = _parse_date(row[cols["date"]])
        v = _parse_num(row[cols["value"]])
        if d is None or v is None:
            continue
        out[d] = v
    return [{"date": d, "value": out[d]} for d in sorted(out)]


def _daily_valuation(rows: list[list[str]]) -> dict | None:
    value = None
    for row in rows:
        for j, c in enumerate(row):
            c = (c or "").strip()
            if "单位净值" in c and "累计" not in c and "复权" not in c:
                value = next((v for v in (_parse_num(x) for x in row[j + 1:]) if v is not None), None)
                if value is not None:
                    break
        if value is not None:
            break
    if value is None:
        return None
    date = None
    labelled = False
    for row in rows:
        for j, c in enumerate(row):
            c = c or ""
            if "估值日期" in c:
                labelled = True
                rest = c[c.index("估值日期") + 4:].strip().lstrip(":：").strip()
                cands = [rest] + list(row[j + 1:])
                date = next((d for d in (_parse_date(x) for x in cands) if d), None)
                if date:
                    break
        if date:
            break
    if date is None and not labelled:  # only a sheet without the label falls back to a scan
        for row in rows[:10]:
            date = next((d for d in (_parse_date(x) for x in row) if d), None)
            if date:
                break
    if date is None:
        return None
    return {"date": date, "value": value}


def custody_points(files: list[list[list[str]]]) -> list[dict]:
    merged: dict[str, float] = {}
    for rows in files:
        cols = detect_columns(rows)
        if cols is not None:
            pts = series(rows, cols)
        else:
            one = _daily_valuation(rows)
            pts = [one] if one else []
        for p in pts:
            merged[p["date"]] = p["value"]
    return [{"date": d, "value": merged[d]} for d in sorted(merged)]


def compare(nav: list[dict], custody: list[dict], threshold: float = 0.0002) -> dict:
    n = {p["date"]: p["value"] for p in nav}
    c = {p["date"]: p["value"] for p in custody}
    matched = 0
    differ: list[dict] = []
    for d in sorted(set(n) & set(c)):
        m, cu = round(n[d], 4), round(c[d], 4)
        diff = round(m - cu, 4)
        if abs(diff) >= threshold - _EPS:
            differ.append({"date": d, "manager": m, "custody": cu, "diff": diff})
        else:
            matched += 1
    return {"matched": matched, "differ": differ, "custody_only": len(set(c) - set(n))}
