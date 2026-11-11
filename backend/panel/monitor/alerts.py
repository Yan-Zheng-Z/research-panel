"""Alert rules over the local caches: daily move, portfolio drawdown, major notices,
fund-manager change and screening-scheme changes. Alerts are stored first (deduped per
rule / instrument / day), then handed to a registered notifier (the tray balloon)."""

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import date

from panel import settings_store
from panel.data import store
from panel.funds import screen
from panel.monitor import portfolio, repo

log = logging.getLogger("panel.alerts")

NOTICE_KEYWORDS = ("重大", "停牌", "复牌", "退市", "问询", "处罚", "立案", "终止上市", "风险提示")
NO_INSTRUMENT = 0  # SQLite UNIQUE treats NULLs as distinct, so portfolio-level alerts use 0
_NAME_LIMIT = 5

_notifier: Callable[[str, str], None] | None = None


def set_notifier(fn: Callable[[str, str], None] | None) -> None:
    global _notifier
    _notifier = fn


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _held(conn, today: date) -> list[dict]:
    """Held instruments (one row per instrument across accounts) with today's move in %."""
    agg: dict[int, dict] = {}
    for c in portfolio.current_values(conn, today):
        inst = c["instrument"]
        row = agg.setdefault(inst["id"], {"instrument": inst, "change": None, "price": None})
        if c["today_change"] is not None and c["price_kind"] != "cost" and c["quantity"]:
            row["change"] = c["today_change"]
            row["price"] = c["value"] / c["quantity"]
    out = []
    for row in agg.values():
        pct = None
        price, change = row["price"], row["change"]
        if change is not None and price is not None and price - change:
            pct = change / (price - change) * 100
        out.append({"instrument": row["instrument"], "pct": pct})
    return out


def _check_daily_move(conn, today: date, settings: dict) -> list[int]:
    limit = _num(settings["alerts.daily_move_pct"])
    ids = []
    for h in _held(conn, today):
        pct = h["pct"]
        if pct is None or limit is None or abs(pct) < limit:
            continue
        inst = h["instrument"]
        word = "上涨" if pct > 0 else "下跌"
        new = repo.add_alert(
            conn, "daily_move", inst["id"], today.isoformat(),
            f"{inst['name']} 今日{word} {abs(pct):.2f}%",
            f"{inst['name']}（{inst['code']}）今日{word} {abs(pct):.2f}%，超过提醒阈值 {limit:g}%。",
        )
        if new is not None:
            ids.append(new)
    return ids


def _check_drawdown(conn, today: date, settings: dict) -> list[int]:
    """Current drawdown of the time-weighted index from its running peak. One alert per
    episode: the rule is keyed by the peak date, so a portfolio that stays under water
    alerts once, and only a new peak followed by a new breach alerts again."""
    limit = _num(settings["alerts.drawdown_pct"])
    points = portfolio.daily_series(conn, today)["points"]
    if limit is None or not points:
        return []
    peak = points[0]
    for p in points:  # running peak; a return to the old high starts a new episode
        if p["index"] >= peak["index"]:
            peak = p
    if not peak["index"]:
        return []
    dd = points[-1]["index"] / peak["index"] - 1
    if dd * 100 > -limit:
        return []
    rule = f"drawdown:{peak['date']}"
    if repo.has_alert(conn, rule, NO_INSTRUMENT):
        return []
    new = repo.add_alert(
        conn, rule, NO_INSTRUMENT, today.isoformat(),
        f"组合回撤 {dd * 100:.2f}%",
        f"组合较 {peak['date']} 的高点回撤 {dd * 100:.2f}%，超过提醒阈值 -{limit:g}%。",
    )
    return [new] if new is not None else []


def _check_notices(conn, today: date) -> list[int]:
    ids = []
    day = today.isoformat()
    for h in _held(conn, today):
        inst = h["instrument"]
        dataset = {"stock": "notices", "fund": "announcements"}.get(inst["kind"])
        if dataset is None:
            continue
        block = store.get_block(conn, inst["kind"], inst["code"], dataset)
        rows = block.data if block and isinstance(block.data, list) else []
        seen = set()
        for r in rows:
            if not isinstance(r, dict) or str(r.get("date") or "")[:10] != day:
                continue
            title = str(r.get("title") or "")
            if not any(k in title for k in NOTICE_KEYWORDS) or title in seen:
                continue
            seen.add(title)
            digest = hashlib.sha1(title.encode("utf-8")).hexdigest()[:8]
            new = repo.add_alert(
                conn, f"notice:{digest}", inst["id"], day,
                f"{inst['name']} 有重大公告", title,
            )
            if new is not None:
                ids.append(new)
    return ids


def _manager_names(payload_json: str) -> set[str]:
    try:
        rows = json.loads(payload_json)
    except ValueError:
        return set()
    if not isinstance(rows, list):
        return set()
    return {str(r.get("name")) for r in rows if isinstance(r, dict) and r.get("name")}


def _check_managers(conn, today: date) -> list[int]:
    """Compare the two latest `managers` snapshots of each held fund / ETF."""
    ids = []
    for h in _held(conn, today):
        inst = h["instrument"]
        if inst["kind"] not in ("fund", "etf"):
            continue
        snaps = conn.execute(
            "SELECT day, payload_json FROM snapshots WHERE kind=? AND code=? AND dataset='managers'"
            " ORDER BY day DESC LIMIT 2",
            (inst["kind"], inst["code"]),
        ).fetchall()
        if len(snaps) < 2:
            continue
        new_names = _manager_names(snaps[0]["payload_json"])
        old_names = _manager_names(snaps[1]["payload_json"])
        if not new_names or not old_names or new_names == old_names:
            continue
        gone, came = sorted(old_names - new_names), sorted(new_names - old_names)
        parts = []
        if gone:
            parts.append("离任：" + "、".join(gone))
        if came:
            parts.append("新任：" + "、".join(came))
        new = repo.add_alert(
            conn, "manager_change", inst["id"], snaps[0]["day"],  # snapshot day: no repeats
            f"{inst['name']} 基金经理变更", "；".join(parts),
        )
        if new is not None:
            ids.append(new)
    return ids


def check(ctx, today: date) -> list[int]:
    """Run the enabled rules against the local caches; returns the ids of new alerts."""
    ctx.ensure_connection()
    with ctx.lock:
        conn = ctx.conn
        if conn is None:
            return []
        settings = settings_store.get_all(conn)
        if not settings.get("alerts.enabled"):
            return []
        ids: list[int] = []
        for key, fn in (
            ("alert.daily_move.enabled", lambda: _check_daily_move(conn, today, settings)),
            ("alert.drawdown.enabled", lambda: _check_drawdown(conn, today, settings)),
            ("alert.notice.enabled", lambda: _check_notices(conn, today)),
            ("alert.manager_change.enabled", lambda: _check_managers(conn, today)),
        ):
            if not settings.get(key):
                continue
            try:
                ids += fn()
            except Exception:  # noqa: BLE001 - one broken rule must not hide the others
                log.exception("alert rule %s failed", key)
        return ids



MAX_NOTIFY_ATTEMPTS = 3
SUMMARY_TITLE = "研究面板提醒"
_attempts: dict[tuple[str, int], int] = {}


def flush(ctx) -> int:
    """Hand not-yet-notified alerts to the notifier (outside the lock) and mark them.
    One pending alert -> its own toast; several -> one summary toast. A failed toast stays
    pending and is retried; after MAX_NOTIFY_ATTEMPTS failures it is marked notified.
    Without a notifier, or with the ``alerts.enabled`` master switch off, nothing is shown
    or marked, so alerts stay pending for later."""
    notify = _notifier
    if notify is None:
        return 0
    with ctx.lock:
        if ctx.conn is None:
            return 0
        if not settings_store.get_all(ctx.conn).get("alerts.enabled"):
            return 0  # master switch off: no toasts; pending ones wait until it is back on
        ws = ctx.workspace_id
        pending = repo.pending_notifications(ctx.conn)
    if not pending:
        return 0
    if len(pending) == 1:
        title, body = pending[0]["title"], pending[0]["body"]
    else:
        head = "；".join(a["title"] for a in pending[:3])
        title, body = SUMMARY_TITLE, f"{len(pending)} 条新提醒：{head}"
    keys = [(ws, a["id"]) for a in pending]
    try:
        notify(title, body)
        done = [a["id"] for a in pending]
        for k in keys:
            _attempts.pop(k, None)
    except Exception:  # noqa: BLE001 - a broken toast must not stop the loop
        log.warning("alert notifier failed")
        done = []
        for k in keys:
            _attempts[k] = _attempts.get(k, 0) + 1
            if _attempts[k] >= MAX_NOTIFY_ATTEMPTS:
                done.append(k[1])
                del _attempts[k]
    if done:
        with ctx.lock:
            if ctx.workspace_id == ws and ctx.conn is not None:
                repo.mark_notified(ctx.conn, done)
    return len(done)

def _names(conn, codes: list[str]) -> str:
    out = []
    for c in codes[:_NAME_LIMIT]:
        row = conn.execute("SELECT name FROM fund_stats WHERE code=?", (c,)).fetchone()
        out.append(f"{row['name']}（{c}）" if row and row["name"] else c)
    text = "、".join(out)
    return text + f" 等共 {len(codes)} 只" if len(codes) > _NAME_LIMIT else text




def check_schemes(ctx, today: date) -> bool:
    """Weekly rerun of every saved scheme over the stored market data (the caller makes
    sure today's market refresh has finished; no network here).
    Each scheme with changes gets its own `scheme:<id>` alert, so a retry after a partial
    failure still reports the schemes that succeeded late. True when every scheme ran ok."""
    ctx.ensure_connection()
    with ctx.lock:
        if ctx.conn is None:
            return True
        ws = ctx.workspace_id
        cfg = settings_store.get_all(ctx.conn)
        enabled = cfg.get("alerts.enabled") and cfg.get("alert.scheme.enabled")
        schemes = repo.list_schemes(ctx.conn)
    if not enabled or not schemes:
        return True
    all_ok = True
    for s in schemes:
        res = screen.run_scheme(ctx, s["id"])
        if not res["ok"]:
            all_ok = False
            continue
        if not (res["added"] or res["removed"]):
            continue
        with ctx.lock:
            if ctx.conn is None or ctx.workspace_id != ws:
                return False  # the workspace changed: never write into another one
            parts = []
            if res["added"]:
                parts.append(f"新增 {len(res['added'])} 只：{_names(ctx.conn, res['added'])}")
            if res["removed"]:
                parts.append(f"移出 {len(res['removed'])} 只：{_names(ctx.conn, res['removed'])}")
            repo.add_alert(
                ctx.conn, f"scheme:{s['id']}", NO_INSTRUMENT, today.isoformat(),
                f"筛选方案「{s['name']}」结果有变化", "；".join(parts),
            )
    return all_ok