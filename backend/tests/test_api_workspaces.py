def test_list_and_create(client):
    r = client.get("/api/workspaces")
    assert r.status_code == 200
    body = r.json()
    assert [w["id"] for w in body["workspaces"]] == ["personal", "work"]
    assert body["current"] == "personal"
    r = client.post("/api/workspaces", json={"name": "研究"})
    assert r.status_code == 200 and r.json()["id"].startswith("ws-")
    assert len(client.get("/api/workspaces").json()["workspaces"]) == 3


def test_activate_switches_connection(client, ctx):
    client.post("/api/workspaces/work/activate").raise_for_status()
    assert ctx.workspace_id == "work"
    assert client.get("/api/health").json()["workspace"] == "work"
    assert ctx.conn.execute("select count(*) from accounts").fetchone()[0] == 2
    assert client.get("/api/workspaces").json()["current"] == "work"


def test_activate_unknown_404(client):
    r = client.post("/api/workspaces/nope/activate")
    assert r.status_code == 404 and r.json()["message"] == "工作空间不存在"


def test_create_blank_name_422(client):
    assert client.post("/api/workspaces", json={"name": "  "}).status_code == 422
