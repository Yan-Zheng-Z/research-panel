import httpx

from panel.llm import probe
from panel.llm.probe import ProbeResult


def _client(status=None, exc=None):
    def handler(request):
        if exc:
            raise exc
        assert request.url.path == "/models"
        assert request.headers["Authorization"] == "Bearer sk-key"
        return httpx.Response(status)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_ok():
    assert probe.test_connection("https://api.deepseek.com", "sk-key", _client(200)) == ProbeResult(True, "连接成功")


def test_probe_401():
    assert probe.test_connection("https://api.deepseek.com/", "sk-key", _client(401)) == ProbeResult(False, "API Key 无效")


def test_402():
    assert probe.test_connection("https://x", "sk-key", _client(402)) == ProbeResult(False, "账户余额不足")


def test_network_error_has_no_key():
    r = probe.test_connection("https://x", "sk-key", _client(exc=httpx.ConnectError("sk-key leaked")))
    assert r == ProbeResult(False, "无法连接：ConnectError")
    assert "sk-key" not in r.message


def test_other_status():
    assert not probe.test_connection("https://x", "sk-key", _client(500)).ok


def test_api_test_llm(client, fake_keyring, monkeypatch):
    from panel import net

    client.put("/api/settings/api-key", json={"key": "sk-key"})
    monkeypatch.setattr(
        net, "httpx_client", lambda s: httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    )
    r = client.post("/api/settings/test-llm")
    assert r.status_code == 200 and r.json() == {"ok": False, "message": "API Key 无效"}
