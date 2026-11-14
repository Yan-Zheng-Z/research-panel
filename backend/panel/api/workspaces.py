from dataclasses import asdict

from fastapi import APIRouter, Request
from pydantic import BaseModel

from panel import net, settings_store, workspaces
from panel.errors import ApiError
from panel.library import ingest

router = APIRouter()


class CreateBody(BaseModel):
    name: str


@router.get("/api/workspaces")
def list_all(request: Request):
    ctx = request.app.state.ctx
    return {
        "workspaces": [asdict(w) for w in workspaces.list_workspaces(ctx.data_root)],
        "current": ctx.workspace_id,
    }


@router.post("/api/workspaces")
def create(body: CreateBody, request: Request):
    name = body.name.strip()
    if not name:
        raise ApiError(422, "工作空间名称不能为空", field="name")
    ctx = request.app.state.ctx
    with ctx.lock:
        return asdict(workspaces.create_workspace(ctx.data_root, name))


@router.post("/api/workspaces/{ws_id}/activate")
def activate(ws_id: str, request: Request):
    ctx = request.app.state.ctx
    if ws_id not in {w.id for w in workspaces.list_workspaces(ctx.data_root)}:
        raise ApiError(404, "工作空间不存在")
    with ctx.lock:
        ctx.switch_workspace(ws_id)
        workspaces.set_current(ctx.data_root, ws_id)
        net.apply(settings_store.get_all(ctx.conn))
    ingest.resume_pending(ctx)  # this workspace's unfinished library items
    return {"ok": True, "workspace": ws_id}
