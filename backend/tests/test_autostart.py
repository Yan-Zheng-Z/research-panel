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
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", EXE)
    client.patch("/api/settings", json={"startup.autostart": True})
    client.patch("/api/settings", json={"startup.minimize_to_tray": False})
    assert calls == [(True, EXE)]
