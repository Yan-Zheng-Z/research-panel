import sys

import pytest

from panel.system import autostart
from panel.system.autostart import is_enabled, set_enabled

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
EXE = r"C:\Users\u\AppData\Local\Programs\ResearchPanel\ResearchPanel.exe"


class FakeReg:
    """In-memory stand-in for winreg; never touches the real registry."""

    HKEY_CURRENT_USER = "HKCU"
    KEY_SET_VALUE = 2
    KEY_READ = 0x20019
    REG_SZ = 1

    def __init__(self):
        self.values = {}
        self.keys = set()

    def CreateKey(self, hive, sub):
        self.keys.add((hive, sub))
        return (hive, sub)

    def OpenKey(self, hive, sub, reserved=0, access=0):
        if (hive, sub) not in self.keys:
            raise FileNotFoundError(sub)
        return (hive, sub)

    def SetValueEx(self, key, name, reserved, typ, value):
        self.values[(key[0], key[1], name)] = value

    def DeleteValue(self, key, name):
        try:
            del self.values[(key[0], key[1], name)]
        except KeyError:
            raise FileNotFoundError(name)

    def QueryValueEx(self, key, name):
        try:
            return self.values[(key[0], key[1], name)], self.REG_SZ
        except KeyError:
            raise FileNotFoundError(name)

    def CloseKey(self, key):
        pass


@pytest.fixture
def fake_reg():
    return FakeReg()


def test_autostart_writes_hkcu_run(fake_reg):
    set_enabled(True, EXE, reg=fake_reg)
    v = fake_reg.values[("HKCU", RUN, "ResearchPanel")]
    assert v == f'"{EXE}" --minimized'
    assert is_enabled(reg=fake_reg)
    set_enabled(False, "", reg=fake_reg)
    assert not is_enabled(reg=fake_reg)


def test_disable_when_never_enabled_is_noop(fake_reg):
    set_enabled(False, "", reg=fake_reg)
    fake_reg.CreateKey("HKCU", RUN)
    set_enabled(False, "", reg=fake_reg)
    assert not is_enabled(reg=fake_reg)


def test_patch_autostart_dev_mode_skips(client, monkeypatch):
    calls = []
    monkeypatch.setattr(autostart, "set_enabled", lambda *a, **k: calls.append(a))
    monkeypatch.delattr(sys, "frozen", raising=False)
    r = client.patch("/api/settings", json={"startup.autostart": True})
    assert r.status_code == 200
    assert calls == []


def test_patch_autostart_frozen_calls_set_enabled(client, monkeypatch):
    calls = []
    monkeypatch.setattr(autostart, "set_enabled", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(autostart, "is_enabled", lambda: bool(calls))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", EXE)
    client.patch("/api/settings", json={"startup.autostart": True})
    client.patch("/api/settings", json={"startup.minimize_to_tray": False})
    assert calls == [(True, EXE)]


@pytest.fixture
def frozen_with_fake_reg(monkeypatch, fake_reg):
    real_set, real_is = autostart.set_enabled, autostart.is_enabled
    monkeypatch.setattr(autostart, "set_enabled", lambda e, exe: real_set(e, exe, reg=fake_reg))
    monkeypatch.setattr(autostart, "is_enabled", lambda: real_is(reg=fake_reg))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", EXE)
    return fake_reg


def test_get_settings_frozen_reports_registry_state(client, frozen_with_fake_reg):
    # registry value is per user: another workspace enabled it, this one stored false
    autostart.set_enabled(True, EXE)
    assert client.get("/api/settings").json()["startup.autostart"] is True
    autostart.set_enabled(False, EXE)
    assert client.get("/api/settings").json()["startup.autostart"] is False


def test_get_settings_dev_mode_reports_stored_value(client, monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(autostart, "is_enabled", lambda: pytest.fail("registry read in dev"))
    client.patch("/api/settings", json={"startup.autostart": True})
    assert client.get("/api/settings").json()["startup.autostart"] is True


def test_patch_autostart_frozen_writes_registry(client, frozen_with_fake_reg):
    r = client.patch("/api/settings", json={"startup.autostart": True})
    assert r.status_code == 200
    assert r.json()["startup.autostart"] is True
    assert ("HKCU", RUN, "ResearchPanel") in frozen_with_fake_reg.values


def test_patch_autostart_registry_failure_does_not_persist(client, ctx, monkeypatch):
    def boom(*a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr(autostart, "set_enabled", boom)
    monkeypatch.setattr(autostart, "is_enabled", lambda: False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", EXE)
    r = client.patch(
        "/api/settings", json={"startup.autostart": True, "startup.minimize_to_tray": False}
    )
    assert r.status_code == 500
    assert r.json()["message"] == "无法写入开机自启设置"
    from panel import settings_store

    with ctx.lock:
        stored = settings_store.get_all(ctx.conn)
    assert stored["startup.autostart"] is False
    assert stored["startup.minimize_to_tray"] is True


def test_patch_autostart_registry_written_before_persist(client, monkeypatch):
    from panel import settings_store

    order = []
    real_set_many = settings_store.set_many
    monkeypatch.setattr(autostart, "set_enabled", lambda *a, **k: order.append("reg"))
    monkeypatch.setattr(autostart, "is_enabled", lambda: True)
    monkeypatch.setattr(
        settings_store, "set_many", lambda c, p: (order.append("db"), real_set_many(c, p))[1]
    )
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", EXE)
    assert client.patch("/api/settings", json={"startup.autostart": True}).status_code == 200
    assert order == ["reg", "db"]


def test_patch_autostart_invalid_value_never_touches_registry(client, monkeypatch):
    calls = []
    monkeypatch.setattr(autostart, "set_enabled", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    r = client.patch("/api/settings", json={"startup.autostart": "yes"})
    assert r.status_code == 422
    assert calls == []
