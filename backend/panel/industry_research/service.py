"""Single-flight background generation of industry research reports (Q163/Q170).

Same shape as ``dd.service``: key presence in ``_runs`` is the single-flight signal, a
``running`` placeholder row is written first, and the final write re-checks the workspace
inside one lock section (save + archive).  No network or model call holds the lock.
The saved record does not store the subject; it is rebuilt from ``target_kind/target`` by
:func:`subject_of`.
"""

import json
import logging
import threading

from panel import clock, secrets, settings_store
from panel.briefing.generate import WorkspaceChanged, _unavailable
from panel.data.source import DataUnavailable
from panel.industry import service as industry_service
from panel.industry_research import generate, render, repo, resolve, sources
from panel.industry_research.template import get_template
from panel.instruments import repo as inst_repo
from panel.llm import service as llm_service

log = logging.getLogger("panel.industry_research")

STALE_RUNNING = "上次生成被中断"
FAILED = "行业研究报告生成失败"
ARCHIVE_KIND = "industry"
NO_INDUSTRY = "请先选择所属行业"
NO_HOLDING_INDUSTRY = "前十大持仓都没有对应到同花顺行业"
MISSING_TARGET = "标的不存在"
_KNOWN_ERRORS = {NO_INDUSTRY, NO_HOLDING_INDUSTRY, MISSING_TARGET}

_runs: dict[tuple[str, str, str], dict] = {}
_runs_lock = threading.Lock()


class Unavailable(Exception):
    """Generation cannot start (no key / external model off); message is Chinese."""


class NeedsConfirm(Exception):
    """The estimate reaches half of the daily cap and the user has not confirmed."""


def _estimate(kind: str, used: int, cap: int) -> dict:
    est = generate.ESTIMATE[kind]
    return {"used": used, "cap": cap, "estimate": est,
            "needs_confirm": cap > 0 and used + est >= cap / 2}


def _check_kind(kind: str) -> None:
    if kind not in generate.ESTIMATE:
        raise ValueError("对象类型无效")


def estimate(ctx, kind: str, target: str) -> dict:
    _check_kind(kind)
    ctx.ensure_connection()
    with ctx.lock:
        settings = settings_store.get_all(ctx.conn)
        used = llm_service.usage_totals(ctx.conn, clock.today_cn().isoformat())["tokens"]
    return _estimate(kind, int(used), int(settings.get("llm.daily_token_cap", 0)))


def status(ctx, kind: str, target: str) -> dict:
    ctx.ensure_connection()
    target = str(target)
    with ctx.lock:
        workspace_id = ctx.workspace_id
    with _runs_lock:
        run = _runs.get((workspace_id, kind, target))
        if run is not None:
            return {"state": "running", "report_id": run["report_id"],
                    "progress": run.get("progress"), "error": None}
    idle = {"state": "idle", "report_id": None, "progress": None, "error": None}
    with ctx.lock:
        if ctx.workspace_id != workspace_id or ctx.conn is None:
            return idle
        rows = repo.list_reports(ctx.conn, kind, target)
    if not rows:
        return idle
    row = rows[0]
    if row["status"] == "running":
        return {"state": "error", "report_id": row["id"], "progress": None, "error": STALE_RUNNING}
    if row["status"] in ("done", "error"):
        return {"state": row["status"], "report_id": row["id"], "progress": None,
                "error": row["error"]}
    return idle


def subject_of(conn, target_kind: str, target: str) -> dict:
    """``{"kind", "name", "target"}`` for rendering; the name falls back to the target text."""
    name = str(target)
    if target_kind in ("stock", "fund"):
        try:
            row = inst_repo.get_instrument(conn, int(target))
        except (TypeError, ValueError):
            row = None
        if row is not None:
            name = row["name"]
    return {"kind": target_kind, "name": name, "target": str(target)}


def _archive(conn, subject: dict, rid: int, record: dict) -> None:
    text, citations = render.report_text(subject, record)
    payload = {"text": text, "citations": citations, "target_kind": subject["kind"],
               "target": subject["target"], "report_id": rid}
    conn.execute(
        "INSERT INTO library_archive (kind, ref, title, archived_at, payload_json)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(kind, ref) DO UPDATE SET title=excluded.title,"
        " archived_at=excluded.archived_at, payload_json=excluded.payload_json",
        (ARCHIVE_KIND, f"{subject['kind']}:{subject['target']}:{rid}",
         f"{subject['name']} 行业研究", clock.stamp(),
         json.dumps(payload, ensure_ascii=False, default=str)),
    )
    conn.commit()


def _finish(ctx, kind: str, target: str, rid: int, expected_ws: str, record: dict) -> bool:
    with ctx.lock:
        if ctx.workspace_id != expected_ws or ctx.conn is None:
            log.info("industry report write discarded: workspace changed")
            return False
        if repo.get_report(ctx.conn, rid) is None:
            log.info("industry report write skipped: report removed")
            return False
        repo.save_report(ctx.conn, rid, record)
        if record["status"] == "done":
            _archive(ctx.conn, subject_of(ctx.conn, kind, target), rid, record)
        return True


def _resolve(ctx, kind: str, target: str, today) -> dict:
    """Industry mapping for stock / fund targets; ValueError carries a Chinese reason."""
    with ctx.lock:
        inst = inst_repo.get_instrument(ctx.conn, int(target))
        remembered = None
        if kind == "stock" and inst is not None and inst["kind"] == "stock":
            remembered = repo.get_stock_industry(ctx.conn, inst["code"])
    if inst is None or inst["kind"] != kind:
        raise ValueError(MISSING_TARGET)
    if kind == "stock":
        if remembered is not None:
            return {"industry": remembered["industry"]}
        found = resolve.stock_industry(
            ctx, inst["code"], names=industry_service.industry_names(ctx))
        if not found.get("industry"):
            raise ValueError(NO_INDUSTRY)
        return found
    found = resolve.fund_industries(
        ctx, inst["code"], names=industry_service.industry_names(ctx), today=today)
    if not found.get("industries"):
        raise ValueError(NO_HOLDING_INDUSTRY)
    return found


def _run(ctx, kind: str, target: str, rid: int, expected_ws: str, state: dict) -> None:
    key = (expected_ws, kind, target)
    try:
        with ctx.lock:
            if ctx.workspace_id != expected_ws or ctx.conn is None:
                return
        base = dict(state["placeholder"])
        today = clock.today_cn()
        try:
            resolved = None
            if kind in ("stock", "fund"):
                state["progress"] = "对应行业"
                resolved = _resolve(ctx, kind, target, today)
            gathered = sources.gather(ctx, kind, target, state["template"]["params"],
                                      today=today, resolved=resolved)
            content = generate.run(
                ctx, gathered, state["template"], model=state["model"], expected_ws=expected_ws,
                on_progress=lambda text: state.__setitem__("progress", text),
            )
        except WorkspaceChanged:
            log.info("industry generation aborted: workspace changed")
            return
        except DataUnavailable as exc:
            _finish(ctx, kind, target, rid, expected_ws,
                    {**base, "status": "error", "error": exc.reason or FAILED})
            return
        except ValueError as exc:
            message = str(exc)
            log.info("industry generation stopped rid=%s", rid)
            _finish(ctx, kind, target, rid, expected_ws, {
                **base, "status": "error",
                "error": message if message in _KNOWN_ERRORS else FAILED})
            return
        except Exception as exc:  # noqa: BLE001 - fixed message only, never the exception text
            log.error("industry generation failed type=%s rid=%s", type(exc).__name__, rid)
            _finish(ctx, kind, target, rid, expected_ws, {**base, "status": "error", "error": FAILED})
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
        _finish(ctx, kind, target, rid, expected_ws, record)
    finally:
        with _runs_lock:
            if _runs.get(key) is state:
                _runs.pop(key, None)


def generate_in_background(ctx, kind: str, target: str, *, confirmed: bool) -> int | None:
    """Start one generation; ``None`` when one is already running for this target."""
    ctx.ensure_connection()
    target = str(target)
    _check_kind(kind)
    with ctx.lock:
        workspace_id = ctx.workspace_id
        settings = settings_store.get_all(ctx.conn)
        template = get_template(ctx.conn)
        used = llm_service.usage_totals(ctx.conn, clock.today_cn().isoformat())["tokens"]
    try:
        api_key = secrets.get_api_key(workspace_id)
    except Exception:  # noqa: BLE001 - unreadable keyring behaves like "no key"
        log.warning("industry api key unavailable")
        api_key = None
    reason = _unavailable(settings, api_key)
    if reason:
        raise Unavailable(reason)
    cap = int(settings.get("llm.daily_token_cap", 0))
    if not confirmed and _estimate(kind, int(used), cap)["needs_confirm"]:
        raise NeedsConfirm()

    model = template["params"].get("model") or settings["llm.default_model"]
    placeholder = {
        "status": "running",
        "created_at": clock.stamp(),
        "model": model,
        "prompt_tokens": None,
        "completion_tokens": None,
        "template": template,
        "sources": [],
        "content": {},
        "error": None,
    }
    key = (workspace_id, kind, target)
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
                rid = repo.insert_report(ctx.conn, kind, target, placeholder)
    except Exception:
        release()
        raise
    if rid is None:
        release()
        return None
    state["report_id"] = rid
    thread = threading.Thread(
        target=_run, args=(ctx, kind, target, rid, workspace_id, state),
        name=f"industry-{workspace_id}-{kind}-{target}", daemon=True,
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
