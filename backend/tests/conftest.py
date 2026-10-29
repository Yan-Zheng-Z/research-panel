import pytest
from fastapi.testclient import TestClient

from panel.context import AppContext
from panel.main import create_app


@pytest.fixture
def ctx(tmp_path):
    c = AppContext(data_root=tmp_path, workspace_id="personal", token="t")
    yield c
    if c.conn is not None:
        c.conn.close()


@pytest.fixture
def client(ctx):
    with TestClient(create_app(ctx), headers={"X-Panel-Token": "t"}) as c:
        yield c


@pytest.fixture
def client_no_token(ctx):
    with TestClient(create_app(ctx)) as c:
        yield c


@pytest.fixture
def fake_keyring():
    import keyring
    from keyring.backend import KeyringBackend
    from keyring.errors import PasswordDeleteError

    class Mem(KeyringBackend):
        priority = 1

        def __init__(self):
            self.d = {}

        def get_password(self, service, username):
            return self.d.get((service, username))

        def set_password(self, service, username, password):
            self.d[(service, username)] = password

        def delete_password(self, service, username):
            if (service, username) not in self.d:
                raise PasswordDeleteError("missing")
            del self.d[(service, username)]

    old = keyring.get_keyring()
    kr = Mem()
    keyring.set_keyring(kr)
    yield kr
    keyring.set_keyring(old)


@pytest.fixture
def clean_proxy_env(monkeypatch):
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "NO_PROXY"):
        monkeypatch.delenv(k, raising=False)
    yield
