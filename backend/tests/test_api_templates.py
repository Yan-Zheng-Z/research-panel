from panel.api import templates as templates_api

ITEM = "/api/templates/item"


def test_requires_token(client_no_token):
    assert client_no_token.get("/api/templates").status_code == 401
    assert client_no_token.put(f"{ITEM}/dd.fund", json={}).status_code == 401
    assert client_no_token.post(f"{ITEM}/dd.fund/reset").status_code == 401


def test_list_three_templates_in_order(client):
    items = client.get("/api/templates").json()
    assert [i["id"] for i in items] == ["briefing", "dd.fund", "industry.default"]
    assert [i["used_by"] for i in items] == [
        "晨报、午报、复盘、周报、月报", "基金尽调报告", "行业页分析、股票 / 基金的行业研究"]
    for i in items:
        assert i["model"] == "deepseek-flash"
        assert i["modified"] is False and i["updated_at"] is None
        assert i["params"] == i["defaults"]
        assert [f["key"] for f in i["fields"]] == list(i["params"])
        assert {"kind", "name"} <= set(i)


def test_put_saves_and_marks_modified(client):
    items = client.get("/api/templates").json()
    dd = items[1]
    key = next(f["key"] for f in dd["fields"] if f["type"] == "int")
    value = next(f for f in dd["fields"] if f["key"] == key)["max"]
    r = client.put(f"{ITEM}/dd.fund", json={key: value})
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == "dd.fund" and body["params"][key] == value
    assert body["modified"] is (value != dd["defaults"][key])
    r = client.put(f"{ITEM}/industry.default", json={})
    assert r.json()["modified"] is False and r.json()["updated_at"] is None
    r = client.put(f"{ITEM}/briefing", json={"tone": "更简洁"})
    assert r.json()["modified"] is True and r.json()["updated_at"]
    assert client.get("/api/templates").json()[0]["params"]["tone"] == "更简洁"


def test_put_invalid_422_with_field(client):
    r = client.put(f"{ITEM}/briefing", json={"highlight_count": 6})
    assert r.status_code == 422 and r.json()["field"] == "highlight_count"
    assert client.get("/api/templates").json()[0]["modified"] is False
    assert client.put(f"{ITEM}/briefing", json=[1]).status_code == 422


def test_reset_clears_modified(client):
    client.put(f"{ITEM}/briefing", json={"tone": "x"})
    r = client.post(f"{ITEM}/briefing/reset")
    assert r.status_code == 200
    assert r.json()["modified"] is False and r.json()["updated_at"] is None
    assert r.json()["params"] == r.json()["defaults"]


def test_unknown_template_404(client):
    r = client.put(f"{ITEM}/nope", json={})
    assert r.status_code == 404 and r.json()["message"] == "模板不存在"
    assert client.post(f"{ITEM}/nope/reset").status_code == 404


def test_save_workspace_switch_409(client, ctx, monkeypatch):
    real = templates_api._workspace

    def switching(c):
        ws = real(c)
        c.workspace_id = "other"
        return ws

    monkeypatch.setattr(templates_api, "_workspace", switching)
    r = client.put(f"{ITEM}/briefing", json={"tone": "x"})
    ctx.workspace_id = "personal"
    assert r.status_code == 409 and r.json()["message"] == "工作空间已切换，请重试"
    monkeypatch.undo()
    assert client.get("/api/templates").json()[0]["modified"] is False


def test_briefing_template_endpoints_unchanged(client):
    got = client.get("/api/templates/briefing").json()
    assert {"id", "kind", "name", "params", "builtin", "updated_at"} <= set(got)
    put = client.put("/api/templates/briefing", json={"tone": "旧路由"})
    assert put.status_code == 200 and put.json()["params"]["tone"] == "旧路由"
    assert put.json()["builtin"] == 0
    reset = client.post("/api/templates/briefing/reset")
    assert reset.status_code == 200 and reset.json()["params"]["tone"] != "旧路由"
    assert client.put("/api/templates/briefing", json={"highlight_count": 9}).status_code == 422
    # the old drawer route can still set / clear the model
    m = client.put("/api/templates/briefing", json={"model": "deepseek-flash"})
    assert m.status_code == 200 and m.json()["params"]["model"] == "deepseek-flash"
    assert client.get("/api/templates/briefing").json()["params"]["model"] == "deepseek-flash"
    bad = client.put("/api/templates/briefing", json={"model": "   "})
    assert bad.status_code == 422 and bad.json()["field"] == "model"
    cleared = client.put("/api/templates/briefing", json={"model": None})
    assert cleared.status_code == 200 and cleared.json()["params"]["model"] is None
    # the generic route leaves model read-only
    client.put("/api/templates/briefing", json={"model": "deepseek-flash"})
    g = client.put("/api/templates/item/briefing", json={"model": "other"})
    assert g.status_code == 200
    assert client.get("/api/templates/briefing").json()["params"]["model"] == "deepseek-flash"
