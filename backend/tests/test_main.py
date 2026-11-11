from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from panel.errors import ApiError
from panel.main import create_app


def test_health_requires_token(client_no_token):
    r = client_no_token.get("/api/health")
    assert r.status_code == 401
    assert r.json() == {"message": "未授权"}


def test_health_rejects_wrong_token(ctx):
    c = TestClient(create_app(ctx), headers={"X-Panel-Token": "bad"})
    assert c.get("/api/health").status_code == 401


def test_health_ok_with_token(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "workspace": "personal"}


def _app_with_probe(ctx):
    app = create_app(ctx)
    router = APIRouter()

    class Body(BaseModel):
        n: int

    @router.get("/api/_boom")
    def boom():
        raise ApiError(404, "找不到", "id")

    @router.get("/api/_boom_nofield")
    def boom2():
        raise ApiError(400, "坏请求")

    @router.post("/api/_val")
    def val(body: Body):
        return {}

    app.include_router(router)
    return TestClient(app, headers={"X-Panel-Token": "t"})


def test_api_error_with_field(ctx):
    r = _app_with_probe(ctx).get("/api/_boom")
    assert r.status_code == 404
    assert r.json() == {"message": "找不到", "field": "id"}


def test_api_error_without_field(ctx):
    r = _app_with_probe(ctx).get("/api/_boom_nofield")
    assert r.status_code == 400
    assert r.json() == {"message": "坏请求"}


def test_validation_error_shape(ctx):
    r = _app_with_probe(ctx).post("/api/_val", json={"n": "x"})
    assert r.status_code == 422
    assert r.json() == {"message": "参数不合法：body.n", "field": "body.n"}


def test_static_dir_mounted(ctx, tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("hi", encoding="utf-8")
    c = TestClient(create_app(ctx, static_dir=static))
    assert c.get("/").text == "hi"
    assert c.get("/api/health").status_code == 401


def test_unknown_api_path_returns_message_body(client):
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert "message" in r.json()
    assert "detail" not in r.json()


def test_wrong_method_returns_message_body(client):
    r = client.post("/api/health")
    assert r.status_code == 405
    assert "message" in r.json()
    assert "detail" not in r.json()
    assert "allow" in r.headers


def test_unhandled_exception_returns_json_500(ctx):
    from fastapi.testclient import TestClient

    from panel.main import create_app

    app = create_app(ctx)

    @app.get("/api/boom")
    def boom():
        raise RuntimeError("sk-abcdefghijklmnop1234")

    with TestClient(app, headers={"X-Panel-Token": "t"}, raise_server_exceptions=False) as c:
        r = c.get("/api/boom")
    assert r.status_code == 500 and r.json() == {"message": "内部错误"}


def test_pyproject_lists_every_panel_package():
    import tomllib
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    listed = set(tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
                 ["tool"]["setuptools"]["packages"])
    base = root / "backend"
    found = {".".join(p.parent.relative_to(base).parts)
             for p in (base / "panel").rglob("__init__.py") if "__pycache__" not in p.parts}
    assert found - listed == set()
