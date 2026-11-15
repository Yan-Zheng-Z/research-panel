"""Unified templates API: briefing, fund due-diligence and industry research templates.

通用路由挂在 ``/api/templates/item/{tid}``，不与晨报旧路由 ``/api/templates/briefing`` 冲突
（旧路由行为不变，返回旧结构）。
"""

from fastapi import APIRouter, Request

from panel.briefing import repo as briefing_repo
from panel.dd import template as dd_template
from panel.errors import ApiError
from panel.industry_research import template as industry_template

router = APIRouter()

MODEL = "deepseek-flash"
# (id, module, used_by) -- 顺序固定（Q185）
_REGISTRY = [
    (briefing_repo.BRIEFING_ID, briefing_repo, "晨报、午报、复盘、周报、月报"),
    (dd_template.DD_TEMPLATE_ID, dd_template, "基金尽调报告"),
    (industry_template.TEMPLATE_ID, industry_template, "行业页分析、股票 / 基金的行业研究"),
]


def _entry(tid: str):
    for entry in _REGISTRY:
        if entry[0] == tid:
            return entry
    raise ApiError(404, "模板不存在")


def _workspace(ctx) -> str:
    return ctx.workspace_id


def _restrict(module, values) -> dict:
    values = values if isinstance(values, dict) else {}
    return {f["key"]: values.get(f["key"]) for f in module.FIELDS}


def _item(conn, tid: str, module, used_by: str) -> dict:
    current = module.get_template(conn)
    params = _restrict(module, current.get("params"))
    defaults = _restrict(module, module.DEFAULTS)
    modified = params != defaults
    updated_at = None
    if modified:
        row = conn.execute("SELECT updated_at FROM templates WHERE id=?", (tid,)).fetchone()
        if row is not None:
            updated_at = row["updated_at"]
    return {
        "id": tid,
        "kind": current["kind"],
        "name": current["name"],
        "used_by": used_by,
        "fields": module.FIELDS,
        "params": params,
        "defaults": defaults,
        "modified": modified,
        "updated_at": updated_at,
        "model": MODEL,
    }


@router.get("/api/templates")
def list_templates(request: Request):
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    with ctx.lock:
        return [_item(ctx.conn, tid, module, used_by) for tid, module, used_by in _REGISTRY]


def _write(request: Request, tid: str, action):
    tid, module, used_by = _entry(tid)
    ctx = request.app.state.ctx
    ctx.ensure_connection()
    workspace_id = _workspace(ctx)
    with ctx.lock:
        if ctx.workspace_id != workspace_id or ctx.conn is None:
            raise ApiError(409, "工作空间已切换，请重试")
        try:
            action(ctx.conn, module)
        except briefing_repo.TemplateError as e:
            raise ApiError(422, str(e), field=e.field) from None
        return _item(ctx.conn, tid, module, used_by)


@router.put("/api/templates/item/{tid}")
def save_template(tid: str, body: dict, request: Request):
    return _write(request, tid, lambda conn, module: module.save_template(conn, body))


@router.post("/api/templates/item/{tid}/reset")
def reset_template(tid: str, request: Request):
    return _write(request, tid, lambda conn, module: module.reset_template(conn))
