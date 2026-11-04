"""Single-flight background generation with a workspace guard and persisted status."""

import logging
import threading
from datetime import datetime

from panel import clock, secrets, settings_store
from panel.briefing import clean, collect, generate, repo
from panel.briefing.window import compute
from panel.market.calendar import load_calendar

log = logging.getLogger("panel.briefing")

_runs: dict[tuple[str, str], dict] = {}
_runs_lock = threading.Lock()

STALE_RUNNING = "上次生成被中断"

# 用户删除过的日期：本次程序运行期间不再自动生成（计划 2026-11-04 A6）
_deleted: set[tuple[str, str]] = set()


def mark_deleted(workspace_id: str, day: str) -> None:
    with _runs_lock:
        _deleted.add((workspace_id, day))


def is_deleted(workspace_id: str, day: str) -> bool:
    with _runs_lock:
        return (workspace_id, day) in _deleted


def clear_deleted() -> None:
    with _runs_lock:
        _deleted.clear()


def is_running(workspace_id: str, day: str) -> bool:
    with _runs_lock:
        return (workspace_id, day) in _runs


def status(ctx, day: str) -> dict:
    """Return ``{"state", "started_at", "message"}`` for one day."""
    ctx.ensure_connection()
    with ctx.lock:
        workspace_id = ctx.workspace_id
    with _runs_lock:
        record = _runs.get((workspace_id, day))
        if record is not None:
            # Presence means armed/started: no second trigger may slip in before start().
            return {
                "state": "running",
                "started_at": record["started_at"],
                "message": None,
            }
    with ctx.lock:
        # Re-read the connection under the lock: a workspace switch closes the old one.
        if ctx.workspace_id != workspace_id or ctx.conn is None:
            return {"state": "idle", "started_at": None, "message": None}
        row = repo.get(ctx.conn, day)
    if row is None:
        return {"state": "idle", "started_at": None, "message": None}
    if row["status"] == "running":
        # A persisted placeholder without an in-memory run means the process died
        # mid-generation; do not keep the UI stuck on "running" forever.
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


def _empty_content(message: str) -> dict:
    return {
        "signal": {"label": None, "basis": None},
        "headline": None,
        "highlights": {"items": [], "error": message, "consistency_done": False},
        "focus": {"items": [], "error": message},
        "watch": {"items": [], "error": message},
        "review": {"items": [], "error": message},
        "holdings": [],
        "macro": {"items": [], "error": message},
        "overnight": {"items": [], "error": message},
        "market_news": {"items": [], "error": message},
        "verification": {"total": 0, "verified": 0, "unverified": 0},
        "omitted": {"classify": 0, "highlights": 0, "review": 0},
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0, "cached_calls": 0},
    }


def _finish(ctx, day: str, expected_ws: str, record: dict) -> bool:
    with ctx.lock:
        if ctx.workspace_id != expected_ws or ctx.conn is None:
            log.info("briefing write discarded: workspace changed day=%s", day)
            return False
        repo.save(ctx.conn, day, record)
        return True


def _run(ctx, day: str, expected_ws: str, state: dict, now: datetime) -> None:
    try:
        with ctx.lock:
            if ctx.workspace_id != expected_ws or ctx.conn is None:
                return
        try:
            collected = collect.gather(ctx, now)
        except Exception as exc:  # noqa: BLE001 - an unexpected collection bug is an error
            log.error("briefing collection failed day=%s type=%s", day, type(exc).__name__)
            _finish(
                ctx,
                day,
                expected_ws,
                {
                    **_placeholder(
                        state["start"],
                        state["end"],
                        state["template"],
                        state["settings"],
                        state["started_at"],
                    ),
                    "status": "error",
                    "content": _empty_content("取数失败"),
                    "error": "取数失败",
                },
            )
            return

        try:
            with ctx.lock:
                if ctx.workspace_id != expected_ws or ctx.conn is None:
                    return
                settings = settings_store.get_all(ctx.conn)
                template = repo.get_template(ctx.conn)
            try:
                api_key = secrets.get_api_key(expected_ws)
            except Exception:  # noqa: BLE001 - unreadable keyring behaves like "no key"
                log.warning("briefing api key unavailable day=%s", day)
                api_key = None
            content = generate.run(
                ctx, collected, template, settings, api_key, expected_ws=expected_ws
            )
        except generate.WorkspaceChanged:
            log.info("briefing generation aborted: workspace changed day=%s", day)
            return
        except Exception as exc:  # noqa: BLE001 - keep the data sections, report AI failure
            log.error("briefing generation failed day=%s type=%s", day, type(exc).__name__)
            content = _empty_content("晨报生成失败")
            template = state["template"]
            settings = state["settings"]

        all_failed = bool(collected.errors) and not collected.sources
        status = "error" if all_failed else "done"
        error = None
        if all_failed:
            reasons = []
            for value in collected.errors.values():
                if value not in reasons:
                    reasons.append(value)
            error = "取数全部失败：" + "；".join(reasons)
        usage = content.get("usage") or {}
        record = {
            "status": status,
            "created_at": state["started_at"],
            "window_start": collected.window_start.isoformat(timespec="seconds"),
            "window_end": collected.window_end.isoformat(timespec="seconds"),
            "model": template["params"].get("model") or settings["llm.default_model"],
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "template": template,
            "sources": [source.__dict__ for source in collected.sources],
            "content": content,
            "error": error,
        }
        # 晨报只保留已核实数字（用户 2026-11-04）：保存前就去掉未核实的
        record = clean.clean_record(record)
        _finish(ctx, day, expected_ws, record)
    finally:
        with _runs_lock:
            if _runs.get((expected_ws, day)) is state:
                _runs.pop((expected_ws, day), None)


def generate_in_background(ctx, day: str, reason: str) -> bool:
    """Start one background briefing generation; False when it is already running."""
    ctx.ensure_connection()
    with ctx.lock:
        workspace_id = ctx.workspace_id
        settings = settings_store.get_all(ctx.conn)
        template = repo.get_template(ctx.conn)
        calendar = load_calendar(ctx.conn)
    now = clock.now_cn()
    start, end = compute(calendar, now)
    started_at = clock.stamp()

    key = (workspace_id, day)
    with _runs_lock:
        # Key presence, not thread liveness, is the single-flight signal: the key is
        # published before the placeholder write and removed only in the thread's finally.
        if key in _runs:
            return False
        state = {
            "started_at": started_at,
            "thread": None,
            "start": start,
            "end": end,
            "settings": settings,
            "template": template,
        }
        _runs[key] = state

    record = _placeholder(start, end, template, settings, started_at)
    wrote = False
    try:
        with ctx.lock:
            if ctx.workspace_id == workspace_id and ctx.conn is not None:
                # archive=True: a finished previous briefing is moved into
                # briefing_versions before the transient running row replaces it.
                repo.save(ctx.conn, day, record)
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
        args=(ctx, day, workspace_id, state, now),
        name=f"briefing-{workspace_id}-{day}",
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
