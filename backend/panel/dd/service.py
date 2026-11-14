"""Single-flight background generation of due-diligence reports (design 5.1, Q134/Q139).

Same shape as ``briefing.report_service``: key presence in ``_runs`` is the single-flight
signal, a ``running`` placeholder row is written first, and the final write re-checks the
workspace inside one lock section (save + archive).  No network or model call holds the lock.
"""

import json
import logging
import threading

from panel import clock, secrets, settings_store
from panel.briefing.generate import WorkspaceChanged, _unavailable
from panel.dd import generate, render, repo, sources
from panel.dd.template import get_template
from panel.llm import service as llm_service

log = logging.getLogger("panel.dd")

STALE_RUNNING = "上次生成被中断"
FAILED = "尽调报告生成失败"
ARCHIVE_KIND = "dd"

_runs: dict[tuple[str, int], dict] = {}
_runs_lock = threading.Lock()


class Unavailable(Exception):
    """Generation cannot start (no key / external model off); message is Chinese (Q134)."""


class NeedsConfirm(Exception):
    """The estimate reaches half of the daily cap and the user has not confirmed."""


def _estimate(used: int, cap: int) -> dict:
    est = generate.ESTIMATE_TOKENS
    return {"used": used, "estimate": est, "cap": cap, "confirm": cap > 0 and used + est >= cap / 2}


def estimate(ctx, sid: int) -> dict:
    ctx.ensure_connection()
    with ctx.lock:
        settings = settings_store.get_all(ctx.conn)
        used = llm_service.usage_totals(ctx.conn, clock.today_cn().isoformat())["tokens"]
    return _estimate(int(used), int(settings.get("llm.daily_token_cap", 0)))


def status(ctx, sid: int) -> dict:
    ctx.ensure_connection()
    with ctx.lock:
        workspace_id = ctx.workspace_id
    with _runs_lock:
        run = _runs.get((workspace_id, sid))
        if run is not None:
            return {"state": "running", "report_id": run["report_id"],
                    "progress": run.get("progress"), "message": None}
    idle = {"state": "idle", "report_id": None, "progress": None, "message": None}
    with ctx.lock:
        if ctx.workspace_id != workspace_id or ctx.conn is None:
            return idle
        rows = repo.list_reports(ctx.conn, sid)
    if not rows:
        return idle
    row = rows[0]
    if row["status"] == "running":
        return {"state": "error", "report_id": row["id"], "progress": None, "message": STALE_RUNNING}
    if row["status"] in ("done", "error"):
        return {"state": row["status"], "report_id": row["id"], "progress": None,
                "message": row["error"]}
    return idle


def _archive(conn, subject: dict, rid: int, record: dict) -> None:
    text, citations = render.report_text(subject, record)
    payload = {"text": text, "citations": citations, "subject_id": subject["id"], "report_id": rid}
    day = str(record["created_at"])[:10]
    conn.execute(
        "INSERT INTO library_archive (kind, ref, title, archived_at, payload_json)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(kind, ref) DO UPDATE SET title=excluded.title,"
        " archived_at=excluded.archived_at, payload_json=excluded.payload_json",
        (ARCHIVE_KIND, f"{subject['id']}:{rid}", f"尽调 {subject['name']} {day}", clock.stamp(),
         json.dumps(payload, ensure_ascii=False, default=str)),
    )
    conn.commit()


def _finish(ctx, sid: int, rid: int, expected_ws: str, record: dict) -> bool:
    with ctx.lock:
        if ctx.workspace_id != expected_ws or ctx.conn is None:
            log.info("dd report write discarded: workspace changed")
            return False
        subject = repo.get_subject(ctx.conn, sid)
        if subject is None or repo.get_report(ctx.conn, rid) is None:
            log.info("dd report write skipped: subject or report removed")
            return False
        repo.save_report(ctx.conn, rid, record)
        if record["status"] == "done":
            _archive(ctx.conn, subject, rid, record)
        return True


def _run(ctx, sid: int, rid: int, expected_ws: str, state: dict) -> None:
    key = (expected_ws, sid)
    try:
        with ctx.lock:
            if ctx.workspace_id != expected_ws or ctx.conn is None:
                return
        base = dict(state["placeholder"])
        try:
            gathered = sources.gather(ctx, sid, state["template"]["params"], today=clock.today_cn())
            content = generate.run(
                ctx, gathered, state["template"], model=state["model"], expected_ws=expected_ws,
                on_progress=lambda text: state.__setitem__("progress", text),
            )
        except WorkspaceChanged:
            log.info("dd generation aborted: workspace changed")
            return
        except Exception as exc:  # noqa: BLE001 - report failure, keep the placeholder's data
            log.error("dd generation failed type=%s", type(exc).__name__)
            _finish(ctx, sid, rid, expected_ws, {**base, "status": "error", "error": FAILED})
            return
        usage = content.get("usage") or {}
        record = {
            **base,
            "status": "done",
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "sources": [source.__dict__ for source in gathered.sources],
            "content": content,
            "error": None,
        }
        _finish(ctx, sid, rid, expected_ws, record)
    finally:
        with _runs_lock:
            if _runs.get(key) is state:
                _runs.pop(key, None)


def generate_in_background(ctx, sid: int, *, confirmed: bool) -> int | None:
    """Start one generation; ``None`` when one is already running for this subject."""
    ctx.ensure_connection()
    with ctx.lock:
        workspace_id = ctx.workspace_id
        settings = settings_store.get_all(ctx.conn)
        template = get_template(ctx.conn)
        subject = repo.get_subject(ctx.conn, sid)
        used = llm_service.usage_totals(ctx.conn, clock.today_cn().isoformat())["tokens"]
    if subject is None:
        raise KeyError(sid)
    try:
        api_key = secrets.get_api_key(workspace_id)
    except Exception:  # noqa: BLE001 - unreadable keyring behaves like "no key"
        log.warning("dd api key unavailable")
        api_key = None
    reason = _unavailable(settings, api_key)
    if reason:
        raise Unavailable(reason)
    if not confirmed and _estimate(int(used), int(settings.get("llm.daily_token_cap", 0)))["confirm"]:
        raise NeedsConfirm()

    model = template["params"].get("model") or settings["llm.default_model"]
    started_at = clock.stamp()
    placeholder = {
        "status": "running",
        "created_at": started_at,
        "model": model,
        "prompt_tokens": None,
        "completion_tokens": None,
        "template": template,
        "sources": [],
        "content": {},
        "error": None,
    }
    key = (workspace_id, sid)
    with _runs_lock:
        if key in _runs:
            return None
        state = {"thread": None, "report_id": None, "progress": None, "template": template,
                 "model": model, "placeholder": placeholder}
        _runs[key] = state

    def release() -> None:
        with _runs_lock:
            if _runs.get(key) is state:
                _runs.pop(key, None)

    rid = None
    try:
        with ctx.lock:
            if ctx.workspace_id == workspace_id and ctx.conn is not None:
                rid = repo.insert_report(ctx.conn, sid, placeholder)
    except Exception:
        release()
        raise
    if rid is None:
        release()
        return None
    state["report_id"] = rid
    thread = threading.Thread(
        target=_run, args=(ctx, sid, rid, workspace_id, state),
        name=f"dd-{workspace_id}-{sid}", daemon=True,
    )
    state["thread"] = thread
    try:
        thread.start()
    except Exception:
        release()
        raise
    return rid


def join_all(timeout: float = 10.0) -> int:
    with _runs_lock:
        threads = [run.get("thread") for run in _runs.values()]
    joined = 0
    for thread in threads:
        if thread is not None and thread.is_alive():
            thread.join(timeout)
            joined += 1
    return joined
