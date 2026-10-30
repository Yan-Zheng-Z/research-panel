import logging
import sys

from fastapi import APIRouter, Request
from pydantic import BaseModel

from panel import net, settings_store
from panel import secrets as panel_secrets
from panel.errors import ApiError
from panel.llm import probe
from panel.system import autostart

router = APIRouter()
log = logging.getLogger("panel.settings")


class ApiKeyBody(BaseModel):
    key: str


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _view(ctx) -> dict:
    out = settings_store.get_all(ctx.conn)
    out["has_api_key"] = panel_secrets.get_api_key(ctx.workspace_id) is not None
    if _frozen():
        # 注册表里的开机自启是按用户的，不随工作空间变化：以注册表实际状态为准
        try:
            out["startup.autostart"] = autostart.is_enabled()
        except OSError:
            log.warning("autostart registry read failed", exc_info=True)
    return out


def _write_autostart(enabled: bool) -> None:
    try:
        autostart.set_enabled(enabled, sys.executable)
    except Exception:
        log.warning("autostart registry update failed", exc_info=True)
        raise ApiError(500, "无法写入开机自启设置", field="startup.autostart")


@router.get("/api/settings")
def read(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        return _view(ctx)


@router.patch("/api/settings")
def patch(body: dict, request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        try:
            merged = settings_store.preview(ctx.conn, body)
        except settings_store.SettingsError as e:
            raise ApiError(422, e.message, field=e.field)
        wrote_registry = False
        if "startup.autostart" in body:
            enabled = bool(merged["startup.autostart"])
            if _frozen():
                try:
                    previous = autostart.is_enabled()
                except OSError:
                    previous = not enabled
                _write_autostart(enabled)
                wrote_registry = True
            else:
                log.info("dev mode: skip autostart registry update (enabled=%s)", enabled)
        try:
            merged = settings_store.set_many(ctx.conn, body)
        except Exception:
            if wrote_registry:
                try:
                    autostart.set_enabled(previous, sys.executable)
                except Exception:
                    log.warning("autostart registry revert failed", exc_info=True)
            raise
        net.apply(merged)
        return _view(ctx)


@router.put("/api/settings/api-key")
def put_key(body: ApiKeyBody, request: Request):
    ctx = request.app.state.ctx
    key = body.key.strip()
    if not key:
        raise ApiError(422, "API Key 不能为空", field="key")
    with ctx.lock:
        panel_secrets.set_api_key(ctx.workspace_id, key)
    return {"has_api_key": True}


@router.delete("/api/settings/api-key")
def delete_key(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        panel_secrets.set_api_key(ctx.workspace_id, None)
    return {"has_api_key": False}


@router.post("/api/settings/test-llm")
def test_llm(request: Request):
    ctx = request.app.state.ctx
    with ctx.lock:
        settings = settings_store.get_all(ctx.conn)
        key = panel_secrets.get_api_key(ctx.workspace_id)
    if not net.llm_allowed(settings):
        raise ApiError(409, "外部大模型已在设置中关闭")
    if not key:
        raise ApiError(409, "尚未设置 API Key")
    with net.httpx_client(settings) as client:
        result = probe.test_connection(settings["llm.base_url"], key, client)
    log.info("llm connection test ok=%s", result.ok)
    return {"ok": result.ok, "message": result.message}
