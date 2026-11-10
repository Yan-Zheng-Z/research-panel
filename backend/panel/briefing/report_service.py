"""Single-flight background generation for the midday report (午报) and close review (复盘).

Same shape as ``service.py`` (briefing): key presence in ``_runs`` is the single-flight
signal, a ``running`` placeholder row is written first, every write re-checks the
workspace, and the record is cleaned before it is saved.  After a successful run the
market snapshot is appended (``reports_repo.add_snapshot``) through the same guard.
"""

import logging
import threading
from datetime import date, datetime, time, timedelta

from panel import clock, secrets, settings_store
from panel.briefing import clean, collect, report_generate, reports_repo, repo
from panel.briefing import market as market_mod
from panel.briefing.generate import WorkspaceChanged
from panel.market.calendar import load_calendar
from panel.monitor import portfolio_report

log = logging.getLogger("panel.briefing")

_runs: dict[tuple[str, str, str], dict] = {}
_runs_lock = threading.Lock()

STALE_RUNNING = "上次生成被中断"

# 用户删除过的 (工作空间, 日期, 类型)：本次运行期间不再自动生成
_deleted: set[tuple[str, str, str]] = set()


def mark_deleted(workspace_id: str, day: str, kind: str) -> None:
    with _runs_lock:
        _deleted.add((workspace_id, day, kind))


def is_deleted(workspace_id: str, day: str, kind: str) -> bool:
    with _runs_lock:
        return (workspace_id, day, kind) in _deleted


def clear_deleted() -> None:
    with _runs_lock:
        _deleted.clear()


def is_running(workspace_id: str, day: str, kind: str) -> bool:
    with _runs_lock:
        return (workspace_id, day, kind) in _runs


def status(ctx, day: str, kind: str) -> dict:
    """Return ``{"state", "started_at", "message"}`` for one report."""
    ctx.ensure_connection()
    with ctx.lock:
        workspace_id = ctx.workspace_id
    with _runs_lock:
        record = _runs.get((workspace_id, day, kind))
        if record is not None:
            return {"state": "running", "started_at": record["started_at"], "message": None}
    with ctx.lock:
        if ctx.workspace_id != workspace_id or ctx.conn is None:
            return {"state": "idle", "started_at": None, "message": None}
        row = reports_repo.get(ctx.conn, day, kind)
    if row is None:
        return {"state": "idle", "started_at": None, "message": None}
    if row["status"] == "running":
        return {"state": "error", "started_at": row["created_at"], "message": STALE_RUNNING}
    state = row["status"] if row["status"] in ("done", "error") else "idle"
    return {"state": state, "started_at": row["created_at"], "message": row["error"]}


def _placeholder(start: datetime, end: datetime, template: dict, settings: dict, at: str) -> dict:
    return {
        "status": "running",
        "created_at": at,
        "window_start": start.isoformat(timespec="seconds"),
        "window_end": end.isoformat(timespec="seconds"),
        "model": template["params"].get("model") or settings["llm.default_model"],
        "prompt_tokens": None,
        "completion_tokens": None,
        "template": template,
        "sources": [],
        "content": {},
        "error": None,
    }


def _empty_content(kind: str, message: str) -> dict:
    block = {"items": [], "error": message}
    content = {
        "signal": {"label": None, "basis": None},
        "headline": None,
        "bubbles": [],
        "highlights": {"items": [], "error": message, "consistency_done": False},
        "angles": [],
        "focus": dict(block),
        "holdings": [],
        "review": dict(block),
        "watch": dict(block),
        "more": {"industries": [], "concepts": [], "flows": []},
        "verification": {"total": 0, "verified": 0, "unverified": 0},
        "omitted": {"classify": 0, "highlights": 0, "review": 0},
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0, "cached_calls": 0},
    }
    if kind == "close":
        content["tomorrow"] = {"macro": [], "error": message}
        content["nav_updated"] = False
    return content


def _finish(ctx, day: str, kind: str, expected_ws: str, record: dict) -> bool:
    with ctx.lock:
        if ctx.workspace_id != expected_ws or ctx.conn is None:
            log.info("report write discarded: workspace changed day=%s kind=%s", day, kind)
            return False
        reports_repo.save(ctx.conn, day, kind, record)
        return True


def _finish_with_snapshot(ctx, day: str, kind: str, expected_ws: str, record: dict, snapshot) -> bool:
    """Save the record and (only when it is a real result) append the market snapshot."""
    with ctx.lock:
        if ctx.workspace_id != expected_ws or ctx.conn is None:
            log.info("report write discarded: workspace changed day=%s kind=%s", day, kind)
            return False
        reports_repo.save(ctx.conn, day, kind, record)
        if record["status"] == "done" and snapshot:
            reports_repo.add_snapshot(ctx.conn, day, kind, snapshot)
        return True


def _previous_trading_day(conn, day: str) -> str:
    calendar = load_calendar(conn)
    return calendar.last_trading_day(date.fromisoformat(day) - timedelta(days=1)).isoformat()


def _earlier(conn, day: str, kind: str) -> dict:
    """Earlier records whose watch items this report reviews (caller holds ``ctx.lock``).

    午报回看晨报的“盘中待验证”和上一交易日复盘的“明日关注”（早上没有盘中数据，
    验证不了复盘的观察点，Q57）；复盘回看晨报和午报。
    """
    return {
        "morning": repo.get(conn, day),
        "midday": reports_repo.get(conn, day, "midday") if kind == "close" else None,
        "previous_close": (
            reports_repo.get(conn, _previous_trading_day(conn, day), "close") if kind == "midday" else None
        ),
    }


def next_trading_day(calendar, today: date) -> date:
    day = today + timedelta(days=1)
    for _ in range(30):
        if calendar.is_trading_day(day):
            return day
        day += timedelta(days=1)
    return today + timedelta(days=1)


def _window(kind: str, morning: dict | None, now: datetime) -> tuple[datetime, datetime]:
    midnight = datetime.combine(now.date(), datetime.min.time())
    if kind == "midday" and morning is not None:
        try:
            start = datetime.fromisoformat(str(morning.get("window_end")))
            if start.tzinfo is not None:
                start = clock.to_cn(start).replace(tzinfo=None)
            if start <= now:
                return start, now
        except (TypeError, ValueError):
            pass
    return midnight, now


def _run_portfolio(ctx, day: str, kind: str, expected_ws: str, state: dict, now: datetime) -> None:
    """周报 / 月报：本期组合数字 + 持仓新闻，由 ``portfolio_report`` 生成（无市场快照）。"""
    name = reports_repo.NAMES[kind]
    period_start, period_end = state["period"]
    try:
        with ctx.lock:
            if ctx.workspace_id != expected_ws or ctx.conn is None:
                return
            settings = settings_store.get_all(ctx.conn)
            template = repo.get_template(ctx.conn)
        try:
            api_key = secrets.get_api_key(expected_ws)
        except Exception:  # noqa: BLE001 - unreadable keyring behaves like "no key"
            log.warning("report api key unavailable day=%s kind=%s", day, kind)
            api_key = None
        error = None
        try:
            content = portfolio_report.run(
                ctx, kind, period_start, period_end,
                template=template, settings=settings, api_key=api_key,
                now=now, expected_ws=expected_ws,
            )
        except WorkspaceChanged:
            log.info("report generation aborted: workspace changed day=%s kind=%s", day, kind)
            return
        except Exception as exc:  # noqa: BLE001 - keep the placeholder's data, report failure
            log.error("report generation failed day=%s kind=%s type=%s", day, kind, type(exc).__name__)
            content = portfolio_report.empty_content(kind, f"{name}生成失败")
            template, settings = state["template"], state["settings"]
            error = f"{name}生成失败"
        sources = content.pop("sources", [])
        usage = content.get("usage") or {}
        record = {
            "status": "error" if error else "done",
            "created_at": state["started_at"],
            "window_start": state["start"].isoformat(timespec="seconds"),
            "window_end": state["end"].isoformat(timespec="seconds"),
            "model": template["params"].get("model") or settings["llm.default_model"],
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "template": template,
            "sources": [source.__dict__ for source in sources],
            "content": content,
            "error": error,
        }
        _finish(ctx, day, kind, expected_ws, clean.clean_record(record))
    finally:
        with _runs_lock:
            key = (expected_ws, day, kind)
            if _runs.get(key) is state:
                _runs.pop(key, None)


def _run(ctx, day: str, kind: str, expected_ws: str, state: dict, now: datetime) -> None:
    key = (expected_ws, day, kind)
    name = reports_repo.NAMES[kind]
    try:
        with ctx.lock:
            if ctx.workspace_id != expected_ws or ctx.conn is None:
                return
        if kind in portfolio_report.KINDS:
            _run_portfolio(ctx, day, kind, expected_ws, state, now)
            return
        window = (state["start"], state["end"])
        include = frozenset({"flash", "macro"}) if kind == "close" else frozenset({"flash"})
        macro_day = state.get("macro_day")
        try:
            collected = collect.gather(
                ctx, now, window=window, include=include, macro_day=macro_day
            )
            market = market_mod.gather_market(ctx, now, kind)
        except Exception as exc:  # noqa: BLE001 - an unexpected collection bug is an error
            log.error("report collection failed day=%s kind=%s type=%s", day, kind, type(exc).__name__)
            _finish(
                ctx,
                day,
                kind,
                expected_ws,
                {
                    **_placeholder(
                        state["start"], state["end"], state["template"], state["settings"],
                        state["started_at"],
                    ),
                    "status": "error",
                    "content": _empty_content(kind, "取数失败"),
                    "error": "取数失败",
                },
            )
            return

        sources: list = []
        try:
            with ctx.lock:
                if ctx.workspace_id != expected_ws or ctx.conn is None:
                    return
                settings = settings_store.get_all(ctx.conn)
                template = repo.get_template(ctx.conn)
                earlier = _earlier(ctx.conn, day, kind)
            earlier = {
                origin: (clean.clean_record(rec) if rec is not None else None)
                for origin, rec in earlier.items()
            }
            try:
                api_key = secrets.get_api_key(expected_ws)
            except Exception:  # noqa: BLE001 - unreadable keyring behaves like "no key"
                log.warning("report api key unavailable day=%s kind=%s", day, kind)
                api_key = None
            # numbered once here; ``run`` renumbers idempotently to the same ids
            sources = report_generate.section_sources(kind, collected, market)
            content = report_generate.run(
                ctx, kind, collected, market, template, settings, api_key,
                earlier=earlier, expected_ws=expected_ws,
            )
        except WorkspaceChanged:
            log.info("report generation aborted: workspace changed day=%s kind=%s", day, kind)
            return
        except Exception as exc:  # noqa: BLE001 - keep the data, report AI failure
            log.error("report generation failed day=%s kind=%s type=%s", day, kind, type(exc).__name__)
            content = _empty_content(kind, f"{name}生成失败")
            template = state["template"]
            settings = state["settings"]

        errors = {**collected.errors, **market.errors}
        all_failed = bool(errors) and not sources
        status_ = "error" if all_failed else "done"
        error = None
        if all_failed:
            reasons = []
            for value in errors.values():
                if value not in reasons:
                    reasons.append(value)
            error = "取数全部失败：" + "；".join(reasons)
        usage = content.get("usage") or {}
        record = {
            "status": status_,
            "created_at": state["started_at"],
            "window_start": collected.window_start.isoformat(timespec="seconds"),
            "window_end": collected.window_end.isoformat(timespec="seconds"),
            "model": template["params"].get("model") or settings["llm.default_model"],
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "template": template,
            "sources": [source.__dict__ for source in sources],
            "content": content,
            "error": error,
        }
        record = clean.clean_record(record)
        snapshot = market.snapshot if market_mod.snapshot_in_window(kind, now) else None
        _finish_with_snapshot(ctx, day, kind, expected_ws, record, snapshot)
    finally:
        with _runs_lock:
            if _runs.get(key) is state:
                _runs.pop(key, None)


def generate_in_background(ctx, day: str, kind: str, reason: str) -> bool:
    """Start one background generation; False when it is already running."""
    if kind not in reports_repo.KINDS:
        raise ValueError(kind)
    ctx.ensure_connection()
    with ctx.lock:
        workspace_id = ctx.workspace_id
        settings = settings_store.get_all(ctx.conn)
        template = repo.get_template(ctx.conn)
        calendar = load_calendar(ctx.conn)
        morning = repo.get(ctx.conn, day)
    now = clock.now_cn()
    start, end = _window(kind, morning, now)
    period = None
    if kind in portfolio_report.KINDS:
        period = portfolio_report.period(calendar, kind, date.fromisoformat(day))
        start = datetime.combine(period[0], time.min)
        end = datetime.combine(period[1], time(23, 59, 59))
    macro_day = next_trading_day(calendar, now.date()) if kind == "close" else None
    started_at = clock.stamp()

    key = (workspace_id, day, kind)
    with _runs_lock:
        if key in _runs:
            return False
        state = {
            "started_at": started_at,
            "thread": None,
            "start": start,
            "end": end,
            "macro_day": macro_day,
            "period": period,
            "settings": settings,
            "template": template,
        }
        _runs[key] = state

    record = _placeholder(start, end, template, settings, started_at)
    wrote = False
    try:
        with ctx.lock:
            if ctx.workspace_id == workspace_id and ctx.conn is not None:
                reports_repo.save(ctx.conn, day, kind, record)
                wrote = True
    except Exception:
        with _runs_lock:
            if _runs.get(key) is state:
                _runs.pop(key, None)
        raise
    if not wrote:
        with _runs_lock:
            if _runs.get(key) is state:
                _runs.pop(key, None)
        return False

    thread = threading.Thread(
        target=_run,
        args=(ctx, day, kind, workspace_id, state, now),
        name=f"report-{kind}-{workspace_id}-{day}",
        daemon=True,
    )
    state["thread"] = thread
    try:
        thread.start()
    except Exception:
        with _runs_lock:
            if _runs.get(key) is state:
                _runs.pop(key, None)
        raise
    return True


def update_nav(ctx, day: str) -> bool:
    """Refresh only the fund quote of today's close review from the local cache.

    The AI text is untouched and no history version is created.  Returns True when every
    fund holding now shows the day's net value (``nav_updated``), so a caller can stop
    retrying; False when the review is missing/unfinished or some fund is still pending.
    """
    ctx.ensure_connection()
    with ctx.lock:
        if ctx.conn is None:
            return False
        record = reports_repo.get(ctx.conn, day, "close")
        if record is None or record["status"] != "done":
            return False
        content = record["content"]
        holdings = content.get("holdings") if isinstance(content, dict) else None
        if not isinstance(holdings, list):
            return False
        changed = False
        funds = 0
        settled = 0
        for holding in holdings:
            inst = holding.get("instrument") if isinstance(holding, dict) else None
            if not isinstance(inst, dict) or inst.get("kind") != "fund":
                continue
            funds += 1
            quote = collect._quote_of(ctx.conn, inst)
            if quote is not None and quote != holding.get("quote"):
                holding["quote"] = quote
                changed = True
            current = holding.get("quote")
            if (
                isinstance(current, dict)
                and current.get("kind") == "nav"
                and str(current.get("as_of") or "")[:10] == day
            ):
                settled += 1
        done = settled == funds
        if done != bool(content.get("nav_updated")):
            content["nav_updated"] = done
            changed = True
        if changed:
            reports_repo.save(ctx.conn, day, "close", record, archive=False)
        return done
