import pytest


class FakeReg:
    HKEY_LOCAL_MACHINE = "HKLM"
    HKEY_CURRENT_USER = "HKCU"

    def __init__(self):
        self._data: dict[tuple[str, str], dict[str, str]] = {}

    def set(self, hive, path, name, value):
        self._data.setdefault((hive, path), {})[name] = value

    def OpenKey(self, hive, path):
        if (hive, path) not in self._data:
            raise FileNotFoundError(path)
        return (hive, path)

    def QueryValueEx(self, key, name):
        vals = self._data[key]
        if name not in vals:
            raise FileNotFoundError(name)
        return vals[name], 1

    def CloseKey(self, key):
        pass


@pytest.fixture
def fake_reg():
    return FakeReg()
