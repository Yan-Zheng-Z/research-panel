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
