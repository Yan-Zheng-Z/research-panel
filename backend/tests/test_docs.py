import httpx
import pytest

from panel import net
from panel.instruments import repo
from panel.workspaces import workspace_dir


@pytest.fixture
def iid(client, ctx):
    with ctx.lock:
        return repo.add_instrument(ctx.conn, "stock", "600519", "贵州茅台", "SH")


@pytest.fixture
def fake_httpx(monkeypatch):
    state = {"body": b"%PDF-1.4 report", "calls": 0}

    def handler(request):
        state["calls"] += 1
        return httpx.Response(200, content=state["body"])

    def fake_client(settings):
        return httpx.Client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(net, "httpx_client", fake_client)
    return state


def _upload(client, iid, name="a.pdf", data=b"%PDF-1.4 x"):
    return client.post(
        f"/api/instruments/{iid}/files",
        files={"file": (name, data, "application/pdf")},
    )


def test_note_roundtrip(client, iid):
    assert client.get(f"/api/instruments/{iid}/note").json() == {"html": "", "updated_at": None}
    r = client.put(f"/api/instruments/{iid}/note", json={"html": "<p>你好</p>"})
    assert r.status_code == 200 and r.json()["html"] == "<p>你好</p>"
    got = client.get(f"/api/instruments/{iid}/note").json()
    assert got["html"] == "<p>你好</p>" and got["updated_at"]


def test_note_too_long_rejected(client, iid):
    r = client.put(f"/api/instruments/{iid}/note", json={"html": "x" * (2 * 1024 * 1024 + 1)})
    assert r.status_code == 422 and r.json()["message"] == "笔记过长"


def test_note_unknown_instrument(client):
    assert client.get("/api/instruments/999/note").status_code == 404


def test_upload_chinese_filename_and_download(client, iid):
    r = _upload(client, iid, "三季报 摘要.pdf")
    doc = r.json()
    assert doc["filename"].endswith("三季报 摘要.pdf")
    assert doc["category"] == "attachment"
    g = client.get(f"/api/files/{doc['id']}")
    assert g.content == b"%PDF-1.4 x"
    assert "filename*=UTF-8''" in g.headers["content-disposition"]
    assert "%E4%B8%89" in g.headers["content-disposition"]
    items = client.get(f"/api/instruments/{iid}/files").json()["items"]
    assert items[0]["id"] == doc["id"] and "source_url" in items[0]


def test_unsafe_filename_sanitized(client, ctx, iid):
    doc = _upload(client, iid, r"..\..\evil:.pdf").json()
    base = workspace_dir(ctx.data_root, ctx.workspace_id) / "files" / "instruments" / "stock_600519"
    files = list(base.iterdir())
    assert len(files) == 1 and files[0].is_file()
    assert not any(c in doc["filename"] for c in '\\/:*?"<>|')


def test_duplicate_upload_returns_existing(client, iid):
    a = _upload(client, iid).json()
    b = _upload(client, iid).json()
    assert a["id"] == b["id"]
    assert len(client.get(f"/api/instruments/{iid}/files").json()["items"]) == 1


def test_delete_removes_disk_file(client, ctx, iid):
    doc = _upload(client, iid).json()
    base = workspace_dir(ctx.data_root, ctx.workspace_id) / "files"
    assert len(list(base.rglob("*.pdf"))) == 1
    assert client.delete(f"/api/files/{doc['id']}").json() == {"ok": True}
    assert list(base.rglob("*.pdf")) == []
    assert client.get(f"/api/files/{doc['id']}").status_code == 404


def test_delete_with_missing_disk_file(client, ctx, iid):
    doc = _upload(client, iid).json()
    base = workspace_dir(ctx.data_root, ctx.workspace_id) / "files"
    for p in base.rglob("*.pdf"):
        p.unlink()
    assert client.delete(f"/api/files/{doc['id']}").json() == {"ok": True}
    assert client.get(f"/api/instruments/{iid}/files").json()["items"] == []


def test_upload_too_large(client, iid, monkeypatch):
    from panel.docs import repo as docs_repo

    monkeypatch.setattr(docs_repo, "MAX_FILE_BYTES", 5)
    r = _upload(client, iid, data=b"123456")
    assert r.status_code == 422


def _research(client, iid, url="https://pdf.dfcfw.com/pdf/H3_AP202609211829719676_1.pdf"):
    return client.post(
        f"/api/archive/{iid}/research/download",
        json={"url": url, "title": "深度报告", "date": "2026-10-01"},
    )


def test_research_download_rejects_foreign_host(client, iid):
    assert _research(client, iid, "https://example.com/x.pdf").status_code == 422
    assert _research(client, iid, "http://data.eastmoney.com/x.pdf").status_code == 422
    assert _research(client, iid, "https://eastmoney.com.evil.com/x.pdf").status_code == 422


def test_research_download_rejects_non_pdf(client, iid, fake_httpx):
    fake_httpx["body"] = b"<html>no</html>"
    r = _research(client, iid, "https://data.eastmoney.com/x.pdf")
    assert r.status_code == 422


def test_research_download_saves_pdf(client, iid, fake_httpx):
    url = "https://data.eastmoney.com/x.pdf"
    r = _research(client, iid, url)
    assert r.status_code == 200
    doc = r.json()
    assert doc["category"] == "research" and doc["title"] == "2026-10-01 深度报告"
    assert doc["source_url"] == url
    assert client.get(f"/api/files/{doc['id']}").content == b"%PDF-1.4 report"
    items = client.get(f"/api/instruments/{iid}/files").json()["items"]
    assert items[0]["source_url"] == url


def test_research_download_offline(client, iid, fake_httpx):
    client.patch("/api/settings", json={"network.akshare_enabled": False})
    r = _research(client, iid, "https://data.eastmoney.com/x.pdf")
    assert r.status_code == 422 and fake_httpx["calls"] == 0


def test_research_download_accepts_dfcfw(client, iid, fake_httpx):
    assert _research(client, iid).status_code == 200


@pytest.mark.parametrize("url", [
    "https://xdfcfw.com/a.pdf",
    "https://pdf.dfcfw.com.attacker.com/a.pdf",
    "https://xeastmoney.com/a.pdf",
    "https://evil.eastmoney.com.attacker.com/a.pdf",
    "http://pdf.dfcfw.com/a.pdf",
])
def test_research_download_rejects_bad_hosts(client, iid, fake_httpx, url):
    assert _research(client, iid, url).status_code == 422
    assert fake_httpx["calls"] == 0


def test_research_download_redirect_rejected(client, iid, monkeypatch):
    def handler(request):
        return httpx.Response(302, headers={"location": "https://example.com/x.pdf"})

    monkeypatch.setattr(
        net, "httpx_client",
        lambda s: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert _research(client, iid).status_code == 422


def test_dedupe_backfills_source_url(client, iid, fake_httpx):
    a = _upload(client, iid, "r.pdf", b"%PDF-1.4 report").json()
    assert a["source_url"] is None
    url = "https://pdf.dfcfw.com/pdf/H3_1.pdf"
    b = _research(client, iid, url).json()
    assert b["id"] == a["id"] and b["source_url"] == url and b["category"] == "research"
    items = client.get(f"/api/instruments/{iid}/files").json()["items"]
    assert len(items) == 1 and items[0]["source_url"] == url


def test_research_download_aborts_after_workspace_switch(client, ctx, iid, monkeypatch):
    from panel.api import docs as docs_api

    def switching_download(settings, url):
        ctx.switch_workspace("work")  # the user switches while the PDF downloads
        with ctx.lock:  # same instrument id exists in the other workspace too
            repo.add_instrument(ctx.conn, "fund", "110011", "别的标的", None)
        return b"%PDF-1.4 report"

    monkeypatch.setattr(docs_api, "_download", switching_download)
    r = _research(client, iid)
    assert r.status_code == 409 and r.json()["message"] == "工作空间已切换，研报未保存"
    with ctx.lock:
        assert ctx.conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
    for ws in ("personal", "work"):
        files = workspace_dir(ctx.data_root, ws) / "files"
        assert not files.exists() or not any(p.is_file() for p in files.rglob("*"))
