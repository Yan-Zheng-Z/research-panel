from panel.workspaces import workspace_dir


def test_system_info_reports_paths(client, ctx):
    r = client.get("/api/system/info")
    assert r.status_code == 200
    body = r.json()
    assert body["data_root"] == str(ctx.data_root)
    assert body["workspace_id"] == ctx.workspace_id
    assert body["workspace_dir"] == str(workspace_dir(ctx.data_root, ctx.workspace_id))
