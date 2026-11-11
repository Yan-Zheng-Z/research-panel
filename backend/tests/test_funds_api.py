import pytest

from panel.funds import screen, universe
from panel.monitor import repo


@pytest.fixture(autouse=True)
def _reset():
    universe._state.clear()
    screen._universe_ok.clear()
    universe._failed.clear()
    screen._market.clear()


def _seed(ctx):
    ctx.ensure_connection()
    with ctx.lock:
        repo.upsert_fund_stats(ctx.conn, [{"code": "000001", "name": "甲", "ret_1y": 30.0},
                                          {"code": "000002", "name": "乙", "ret_1y": 10.0}])


def test_screen_endpoint(client, ctx):
    _seed(ctx)
    body = client.post("/api/funds/screen", json={"ret_1y_min": 20}).json()
    assert [r["code"] for r in body["rows"]] == ["000001"]
    assert set(body) == {"rows", "needs_detail", "pending", "status", "data_updated_at", "data_stale"}
    assert client.get("/api/funds/refresh/status").json()["state"] == "idle"


def test_schemes_crud_and_run(client, ctx):
    _seed(ctx)
    created = client.post("/api/funds/schemes", json={"name": "A", "criteria": {"ret_1y_min": 20}}).json()
    assert created["criteria"] == {"ret_1y_min": 20.0}
    assert client.post("/api/funds/schemes", json={"name": " ", "criteria": {}}).status_code == 422
    screen._universe_ok[ctx.workspace_id] = True
    run = client.post(f"/api/funds/schemes/{created['id']}/run").json()
    assert run["ok"] and run["codes"] == ["000001"]
    assert client.get("/api/funds/schemes").json()[0]["last_codes"] == ["000001"]
    assert client.post("/api/funds/schemes/999/run").status_code == 404
    client.delete(f"/api/funds/schemes/{created['id']}")
    assert client.get("/api/funds/schemes").json() == []


def test_compare_endpoint_limit(client):
    r = client.post("/api/funds/compare", json={"codes": [str(i) for i in range(7)]})
    assert r.status_code == 422 and r.json()["message"] == "最多对比 6 只"


def test_market_refresh_runs_in_background(client, ctx, monkeypatch):
    import threading
    gate = threading.Event()

    def slow(c):
        gate.wait(5)
        return {"count": 3, "sources": {"open_rank": "ok"}}

    monkeypatch.setattr(universe, "refresh_universe", slow)
    first = client.post("/api/funds/refresh").json()
    assert first["started"] is True and first["universe_state"] == "running"
    assert client.post("/api/funds/refresh").json()["started"] is False  # single flight
    assert client.get("/api/funds/refresh/status").json()["universe_state"] == "running"
    gate.set()
    with screen._ok_lock:
        thread = screen._market[ctx.workspace_id]["thread"]
    thread.join(5)
    status = client.get("/api/funds/refresh/status").json()
    assert status["universe_state"] == "done" and status["universe_result"]["count"] == 3
    assert screen.universe_failed(ctx) is False


def test_delete_missing_scheme_is_404(client, ctx):
    ctx.ensure_connection()
    r = client.delete("/api/funds/schemes/999")
    assert r.status_code == 404 and r.json()["message"] == "方案不存在"
