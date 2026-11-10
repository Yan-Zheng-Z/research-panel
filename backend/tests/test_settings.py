import os

import pytest

from panel.db import connect, run_migrations
from panel.settings_store import DEFAULTS, SettingsError, get_all, set_many


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "a.db")
    run_migrations(c)
    yield c
    c.close()


def test_defaults(conn):
    s = get_all(conn)
    assert s == DEFAULTS
    assert s["refresh.intraday_seconds"] == 30 and s["llm.base_url"] == "https://api.deepseek.com"
    assert s["llm.default_model"] == "deepseek-flash"
    assert s["llm.daily_token_cap"] == 3000000


def test_set_many_persists_and_merges(conn):
    out = set_many(conn, {"alerts.daily_move_pct": 7, "briefing.time": "09:15"})
    assert out["alerts.daily_move_pct"] == 7
    assert get_all(conn)["briefing.time"] == "09:15"
    assert get_all(conn)["alerts.drawdown_pct"] == 15


def test_refresh_floor(conn):
    with pytest.raises(SettingsError) as e:
        set_many(conn, {"refresh.intraday_seconds": 10})
    assert e.value.field == "refresh.intraday_seconds"
    assert e.value.message == "盘中刷新间隔不能小于 15 秒"
    assert get_all(conn)["refresh.intraday_seconds"] == 30


def test_refresh_boundary_ok(conn):
    assert set_many(conn, {"refresh.intraday_seconds": 15})["refresh.intraday_seconds"] == 15


@pytest.mark.parametrize("bad", ["8:30", "25:00", "08:60", "abc"])
def test_briefing_time_format(conn, bad):
    with pytest.raises(SettingsError) as e:
        set_many(conn, {"briefing.time": bad})
    assert e.value.field == "briefing.time"


def test_report_settings_defaults(conn):
    s = get_all(conn)
    assert s["report.midday.time"] == "12:10"
    assert s["report.close.time"] == "15:30"
    assert s["report.midday.enabled"] is True
    assert s["report.close.enabled"] is True


@pytest.mark.parametrize("key", ["report.midday.time", "report.close.time"])
@pytest.mark.parametrize("bad", ["25:00", "1210"])
def test_report_time_rejects_bad_format(conn, key, bad):
    with pytest.raises(SettingsError) as e:
        set_many(conn, {key: bad})
    assert e.value.field == key
    assert e.value.message == "简报时间格式应为 HH:MM"


def test_manual_proxy_requires_url(conn):
    with pytest.raises(SettingsError) as e:
        set_many(conn, {"network.proxy_mode": "manual", "network.proxy_url": "10.0.0.1:80"})
    assert e.value.field == "network.proxy_url"
    with pytest.raises(SettingsError):
        set_many(conn, {"network.proxy_mode": "manual"})
    set_many(conn, {"network.proxy_mode": "manual", "network.proxy_url": "http://10.0.0.1:80"})


def test_unknown_key_and_bad_type(conn):
    with pytest.raises(SettingsError):
        set_many(conn, {"nope": 1})
    with pytest.raises(SettingsError):
        set_many(conn, {"alerts.enabled": "yes"})
    with pytest.raises(SettingsError):
        set_many(conn, {"network.proxy_mode": "weird"})


def test_failed_patch_is_atomic(conn):
    with pytest.raises(SettingsError):
        set_many(conn, {"alerts.drawdown_pct": 20, "refresh.intraday_seconds": 1})
    assert get_all(conn)["alerts.drawdown_pct"] == 15


def test_api_settings_roundtrip(client, fake_keyring, clean_proxy_env):
    r = client.get("/api/settings")
    assert r.status_code == 200 and r.json()["has_api_key"] is False
    r = client.patch("/api/settings", json={"alerts.daily_move_pct": 8})
    assert r.status_code == 200 and r.json()["alerts.daily_move_pct"] == 8


def test_api_patch_422(client, fake_keyring):
    r = client.patch("/api/settings", json={"refresh.intraday_seconds": 10})
    assert r.status_code == 422
    assert r.json() == {"message": "盘中刷新间隔不能小于 15 秒", "field": "refresh.intraday_seconds"}


@pytest.mark.parametrize("key", ["report.midday.time", "report.close.time"])
def test_api_report_time_422(client, fake_keyring, key):
    r = client.patch("/api/settings", json={key: "1210"})
    assert r.status_code == 422
    assert r.json() == {"message": "简报时间格式应为 HH:MM", "field": key}


def test_patch_applies_proxy(client, fake_keyring, clean_proxy_env):
    r = client.patch(
        "/api/settings",
        json={"network.proxy_mode": "manual", "network.proxy_url": "http://10.0.0.9:3128"},
    )
    assert r.status_code == 200 and os.environ["HTTPS_PROXY"] == "http://10.0.0.9:3128"


def test_settings_api_never_returns_key(client, fake_keyring):
    client.put("/api/settings/api-key", json={"key": "sk-secret000000000000"})
    body = client.get("/api/settings").text
    assert "sk-secret" not in body and '"has_api_key":true' in body.replace(" ", "")
    assert fake_keyring.d[("ResearchPanel", "personal:llm_api_key")] == "sk-secret000000000000"
    client.delete("/api/settings/api-key")
    assert client.get("/api/settings").json()["has_api_key"] is False
    assert client.delete("/api/settings/api-key").status_code == 200


def test_api_key_isolated_per_workspace(client, fake_keyring):
    client.put("/api/settings/api-key", json={"key": "sk-personal0000000000"})
    ws = client.post("/api/workspaces", json={"name": "团队"}).json()["id"]
    client.post(f"/api/workspaces/{ws}/activate")
    assert client.get("/api/settings").json()["has_api_key"] is False


def test_empty_key_rejected(client, fake_keyring):
    r = client.put("/api/settings/api-key", json={"key": "  "})
    assert r.status_code == 422 and r.json()["field"] == "key"


def test_test_llm_blocked_when_disabled(client, fake_keyring):
    client.put("/api/settings/api-key", json={"key": "sk-secret000000000000"})
    client.patch("/api/settings", json={"network.llm_enabled": False})
    r = client.post("/api/settings/test-llm")
    assert r.status_code == 409 and r.json()["message"] == "外部大模型已在设置中关闭"


def test_test_llm_without_key_409(client, fake_keyring):
    assert client.post("/api/settings/test-llm").status_code == 409


def test_activate_applies_workspace_proxy(client, fake_keyring, clean_proxy_env):
    ws = client.post("/api/workspaces", json={"name": "代理区"}).json()["id"]
    client.post(f"/api/workspaces/{ws}/activate")
    client.patch(
        "/api/settings",
        json={"network.proxy_mode": "manual", "network.proxy_url": "http://10.1.1.1:8080"},
    )
    client.post("/api/workspaces/personal/activate")
    assert os.environ.get("HTTPS_PROXY") != "http://10.1.1.1:8080"
    client.post(f"/api/workspaces/{ws}/activate")
    assert os.environ["HTTPS_PROXY"] == "http://10.1.1.1:8080"


def test_keyring_failure_is_api_error(client, fake_keyring, monkeypatch):
    from keyring.errors import NoKeyringError, PasswordSetError

    def raise_set(*a):
        raise PasswordSetError("x")

    def raise_get(*a):
        raise NoKeyringError("x")

    monkeypatch.setattr(fake_keyring, "set_password", raise_set)
    r = client.put("/api/settings/api-key", json={"key": "sk-secret000000000000"})
    assert r.status_code == 500 and r.json() == {"message": "无法访问 Windows 凭据管理器"}
    monkeypatch.setattr(fake_keyring, "get_password", raise_get)
    r = client.get("/api/settings")
    assert r.status_code == 500 and r.json() == {"message": "无法访问 Windows 凭据管理器"}


def test_reasoning_effort_defaults_and_validation(conn):
    from panel import settings_store

    got = settings_store.get_all(conn)
    assert got["llm.reasoning_effort.briefing"] == "none"
    assert got["llm.reasoning_effort.workspace"] == "none"
    settings_store.set_many(conn, {"llm.reasoning_effort.workspace": "high"})
    with pytest.raises(settings_store.SettingsError) as e:
        settings_store.set_many(conn, {"llm.reasoning_effort.briefing": "turbo"})
    assert e.value.field == "llm.reasoning_effort.briefing"


def test_alert_settings_defaults_and_validation(conn):
    s = get_all(conn)
    assert s["alerts.enabled"] is True
    assert s["alerts.daily_move_pct"] == 5 and s["alerts.drawdown_pct"] == 15
    for k in ("alert.daily_move.enabled", "alert.drawdown.enabled", "alert.notice.enabled",
              "alert.manager_change.enabled", "alert.scheme.enabled"):
        assert s[k] is True
    assert "alert.daily_move.pct" not in s and "alert.drawdown.pct" not in s
    assert set_many(conn, {"alerts.daily_move_pct": 7.5})["alerts.daily_move_pct"] == 7.5
    for key in ("alerts.daily_move_pct", "alerts.drawdown_pct"):
        with pytest.raises(SettingsError):
            set_many(conn, {key: 0})
        with pytest.raises(SettingsError):
            set_many(conn, {key: 100.5})
        assert set_many(conn, {key: 100})[key] == 100
    with pytest.raises(SettingsError):
        set_many(conn, {"alert.notice.enabled": "yes"})
