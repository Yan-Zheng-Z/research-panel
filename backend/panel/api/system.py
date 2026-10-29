import logging
from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel

from panel import workspaces
from panel.errors import ApiError
from panel.system import backup

router = APIRouter()
log = logging.getLogger("panel.system")


class BackupBody(BaseModel):
    dest: str


class RestoreBody(BaseModel):
    path: str
    name: str


@router.post("/api/system/backup")
def make_backup(body: BackupBody, request: Request):
    ctx = request.app.state.ctx
    if not body.dest.strip():
        raise ApiError(422, "请选择备份保存位置", field="dest")
    with ctx.lock:
        ws_dir = workspaces.workspace_dir(ctx.data_root, ctx.workspace_id)
        name = next(
            (w.name for w in workspaces.list_workspaces(ctx.data_root) if w.id == ctx.workspace_id),
            "",
        )
        try:
            out = backup.create_backup(ws_dir, Path(body.dest), name, conn=ctx.conn)
        except OSError as e:
            raise ApiError(422, f"无法写入备份文件：{e.strerror or e}", field="dest")
    log.info("backup created")
    return {"path": str(out)}


@router.post("/api/system/restore")
def restore(body: RestoreBody, request: Request):
    ctx = request.app.state.ctx
    name = body.name.strip()
    if not name:
        raise ApiError(422, "工作空间名称不能为空", field="name")
    with ctx.lock:
        try:
            ws = backup.restore_backup(ctx.data_root, Path(body.path), name)
        except backup.BackupError as e:
            raise ApiError(422, e.message)
    log.info("backup restored into %s", ws.id)
    return {
        "workspace": {"id": ws.id, "name": ws.name, "created_at": ws.created_at},
        "notice": "请重新填写 API Key",
    }


@router.get("/api/system/info")
def info(request: Request):
    ctx = request.app.state.ctx
    return {
        "data_root": str(ctx.data_root),
        "workspace_dir": str(workspaces.workspace_dir(ctx.data_root, ctx.workspace_id)),
        "workspace_id": ctx.workspace_id,
    }
