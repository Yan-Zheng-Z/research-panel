"""Persistence for monitor alerts, fund screening stats and saved screening schemes."""

import json
import logging
import sqlite3
from datetime import timedelta

from panel import clock

log = logging.getLogger("panel.monitor")

STATS_KEEP_DAYS = 7  # a fund not seen by any refresh this long before the latest one no longer matches

_STAT_FIELDS = (
    "name", "fund_type", "scale_yi", "inception", "managers", "tenure_years",
    "ret_1w", "ret_1m", "ret_3m", "ret_6m", "ret_1y", "ret_3y", "is_exchange",
)


def _marks(ids) -> str:
    return ",".join("?" * len(ids))


# ---- alerts ----

def add_alert(conn, rule, instrument_id, day, title, body) -> int | None:
    """Insert an alert; the same (rule, instrument, day) is stored once -> None on repeat."""
    try:
        cur = conn.execute(
            "INSERT INTO alerts (created_at, rule, instrument_id, day, title, body)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (clock.stamp(), rule, instrument_id, day, title, body),
        )
    except sqlite3.IntegrityError:
        conn.rollback()
        return None
    conn.commit()
    return cur.lastrowid


def has_alert(conn, rule: str, instrument_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM alerts WHERE rule=? AND instrument_id=? LIMIT 1", (rule, instrument_id)
    ).fetchone() is not None


def pending_notifications(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM alerts WHERE notified_at IS NULL ORDER BY id"
    ).fetchall()
    return [dict(r) for r in rows]


def mark_notified(conn, ids) -> None:
    ids = list(ids)
    if not ids:
        return
    conn.execute(
        f"UPDATE alerts SET notified_at=? WHERE id IN ({_marks(ids)}) AND notified_at IS NULL",
        (clock.stamp(), *ids),
    )
    conn.commit()


def list_alerts(conn, limit: int = 100) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [dict(r) for r in rows]


def mark_read(conn, ids) -> None:
    ids = list(ids)
    if not ids:
        return
    conn.execute(
        f"UPDATE alerts SET read_at=? WHERE id IN ({_marks(ids)}) AND read_at IS NULL",
        (clock.stamp(), *ids),
    )
    conn.commit()


# ---- fund stats ----

def upsert_fund_stats(conn, rows: list[dict]) -> None:
    """Write screening fields only (None never overwrites a stored value);
    max_dd / sharpe / ann_ret_3y / detail_at are kept."""
    now = clock.stamp()
    sets = ", ".join(f"{f}=COALESCE(excluded.{f}, fund_stats.{f})" for f in _STAT_FIELDS)
    cols = ", ".join(("code", *_STAT_FIELDS, "updated_at"))
    marks = _marks(range(len(_STAT_FIELDS) + 2))
    for row in rows:
        conn.execute(
            f"INSERT INTO fund_stats ({cols}) VALUES ({marks})"
            f" ON CONFLICT(code) DO UPDATE SET {sets}, updated_at=excluded.updated_at",
            (row["code"], *(row.get(f) for f in _STAT_FIELDS), now),
        )
    conn.commit()


def update_fund_detail(conn, code, max_dd, sharpe, ann_ret_3y) -> bool:
    """False (nothing written) when ``code`` has no fund_stats row."""
    cur = conn.execute(
        "UPDATE fund_stats SET max_dd=COALESCE(?, max_dd), sharpe=COALESCE(?, sharpe),"
        " ann_ret_3y=COALESCE(?, ann_ret_3y), detail_at=? WHERE code=?",
        (max_dd, sharpe, ann_ret_3y, clock.stamp(), code),
    )
    conn.commit()
    if cur.rowcount == 0:
        log.info("fund detail for unknown code=%s ignored", code)
        return False
    return True


def _years_ago(years: float) -> str:
    today = clock.today_cn()
    whole = int(years)
    try:
        d = today.replace(year=today.year - whole)
    except ValueError:  # Feb 29
        d = today.replace(year=today.year - whole, day=28)
    d = d - timedelta(days=round((years - whole) * 365))
    return d.isoformat()


def query_fund_stats(conn, criteria: dict, limit: int) -> list[dict]:
    """Funds matching every given criterion (AND). A missing / None criterion and an empty
    ``types`` list mean "no filter". Rows whose ``updated_at`` is more than STATS_KEEP_DAYS
    older than the latest refresh (funds gone from every source) are kept but never match."""
    where = [
        "updated_at >= strftime('%Y-%m-%dT%H:%M:%S', (SELECT MAX(updated_at) FROM fund_stats), ?)"
    ]
    args: list = [f"-{STATS_KEEP_DAYS} days"]
    if criteria.get("types"):
        # stored types carry a sub-type ("混合型-偏股", "商品（不含QDII）"); the UI sends the family
        parts = []
        for t in criteria["types"]:
            parts.append("fund_type = ? OR fund_type LIKE ? || '-%' OR fund_type LIKE ? || '（%'")
            args += [t, t, t]
        where.append("(" + " OR ".join(parts) + ")")
    simple = (
        ("scale_min", "scale_yi >= ?"),
        ("scale_max", "scale_yi <= ?"),
        ("ret_1y_min", "ret_1y >= ?"),
        ("ann_ret_3y_min", "ann_ret_3y >= ?"),
        ("max_dd_max", "max_dd <= ?"),
        ("sharpe_min", "sharpe >= ?"),
        ("tenure_years_min", "tenure_years >= ?"),
    )
    for key, clause in simple:
        if criteria.get(key) is not None:
            where.append(clause)
            args.append(criteria[key])
    if criteria.get("inception_years_min") is not None:
        where.append("inception <= ?")
        args.append(_years_ago(criteria["inception_years_min"]))
    sql = "SELECT * FROM fund_stats WHERE " + " AND ".join(where)
    sql += " ORDER BY ret_1y DESC, code LIMIT ?"
    return [dict(r) for r in conn.execute(sql, (*args, limit)).fetchall()]


# ---- screening schemes ----

def _scheme(row) -> dict:
    d = dict(row)
    d["criteria"] = json.loads(d.pop("criteria_json"))
    codes = d.pop("last_codes_json")
    d["last_codes"] = json.loads(codes) if codes else None
    return d


def save_scheme(conn, name: str, criteria: dict) -> int:
    """Create a scheme, or overwrite the criteria of the one with the same name. Changed
    criteria drop the stored result, so the next rerun starts a new baseline (no diff).
    Criteria are compared as parsed JSON, so key order of older rows does not matter."""
    text = json.dumps(criteria, ensure_ascii=False, sort_keys=True)
    row = conn.execute("SELECT criteria_json FROM screen_schemes WHERE name=?", (name,)).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO screen_schemes (name, criteria_json, created_at) VALUES (?, ?, ?)",
            (name, text, clock.stamp()),
        )
    elif json.loads(row[0]) == json.loads(text):
        conn.execute("UPDATE screen_schemes SET criteria_json=? WHERE name=?", (text, name))
    else:
        conn.execute(
            "UPDATE screen_schemes SET criteria_json=?, last_codes_json=NULL, last_run_at=NULL WHERE name=?",
            (text, name),
        )
    conn.commit()
    return conn.execute("SELECT id FROM screen_schemes WHERE name=?", (name,)).fetchone()[0]


def list_schemes(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM screen_schemes ORDER BY id").fetchall()
    return [_scheme(r) for r in rows]


def get_scheme(conn, scheme_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM screen_schemes WHERE id=?", (scheme_id,)).fetchone()
    return _scheme(row) if row is not None else None


def delete_scheme(conn, scheme_id: int) -> None:
    conn.execute("DELETE FROM screen_schemes WHERE id=?", (scheme_id,))
    conn.commit()


def set_scheme_result(conn, scheme_id: int, codes: list[str], at: str) -> None:
    conn.execute(
        "UPDATE screen_schemes SET last_run_at=?, last_codes_json=? WHERE id=?",
        (at, json.dumps(list(codes), ensure_ascii=False), scheme_id),
    )
    conn.commit()
