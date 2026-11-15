import pytest
from fastapi.testclient import TestClient

from panel.context import AppContext
from panel.main import create_app


def _join_briefing_threads(timeout: float = 10.0) -> None:
    """Wait for background briefing runs (they hold ctx.conn and call the network)."""
    from panel.briefing import service as briefing_service

    from panel.briefing import report_service

    with briefing_service._runs_lock:
        threads = [s.get("thread") for s in briefing_service._runs.values()]
    with report_service._runs_lock:
        threads += [s.get("thread") for s in report_service._runs.values()]
    from panel.funds import universe

    with universe._state_lock:
        threads += [s.get("thread") for s in universe._state.values()]
    from panel.funds import screen as fund_screen

    with fund_screen._ok_lock:
        threads += [s.get("thread") for s in fund_screen._market.values()]
    for t in threads:
        if t is not None and t.is_alive():
            t.join(timeout)
    from panel.library import check, ingest

    from panel.api import chat as chat_api

    chat_api.join_all(timeout)
    from panel.dd import service as dd_service

    dd_service.join_all(timeout)
    from panel.industry_research import service as industry_research_service

    industry_research_service.join_all(timeout)
    ingest.join_all(timeout)
    check.join_rebuild(timeout)


@pytest.fixture(autouse=True)
def _join_briefing_runs():
    yield
    _join_briefing_threads()


@pytest.fixture
def ctx(tmp_path):
    c = AppContext(data_root=tmp_path, workspace_id="personal", token="t")
    yield c
    _join_briefing_threads()  # must finish before the connection is closed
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


_PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "NO_PROXY")


@pytest.fixture(autouse=True)
def _restore_proxy_env():
    import os

    from panel import net

    saved = {k: os.environ.get(k) for k in _PROXY_VARS}
    saved_ours = dict(net._ours)
    yield
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    net._ours.clear()
    net._ours.update(saved_ours)


@pytest.fixture
def clean_proxy_env():
    import os

    for k in _PROXY_VARS:
        os.environ.pop(k, None)
    yield


@pytest.fixture
def conn(ctx):
    ctx.ensure_connection()
    return ctx.conn


@pytest.fixture
def fixture_frames():
    from pathlib import Path

    import pandas as pd

    d = Path(__file__).parent / "fixtures"
    return (
        pd.read_csv(d / "stock_list.csv", dtype=str),
        pd.read_csv(d / "fund_list.csv", dtype=str),
    )


@pytest.fixture
def conn_with_fixture_universe(conn, fixture_frames, monkeypatch):
    from panel.data import akshare_universe
    from panel.instruments import repo

    # never hit the network: an online refresh just re-serves the fixture lists
    monkeypatch.setattr(akshare_universe, "fetch_stocks", lambda: fixture_frames[0])
    monkeypatch.setattr(akshare_universe, "fetch_funds", lambda: fixture_frames[1])

    repo.replace_universe(conn, repo.build_rows(*fixture_frames))
    # make the cache look old so a refresh is attempted
    conn.execute(
        "UPDATE source_status SET last_success_at='2020-01-01T00:00:00' WHERE source='universe'"
    )
    conn.commit()
    yield conn
    # background refreshes must finish while the fetchers are still patched
    t = repo.refresh_in_flight()
    if t is not None:
        t.join(10)


@pytest.fixture(autouse=True)
def _join_universe_refresh():
    yield
    from panel.instruments import repo

    t = repo.refresh_in_flight()
    if t is not None:
        t.join(10)


@pytest.fixture
def cn_clock(monkeypatch):
    """Freeze the app's Beijing clock (panel.clock) at `cn_clock.now`.

    `now` is a Beijing wall time (naive = Beijing). The frozen value is fed in as a UTC
    instant, so nothing depends on the machine's own zone (it runs AUS Eastern)."""
    from datetime import datetime, timezone

    from panel import clock

    class _Clock:
        now = datetime(2030, 1, 2, 21, 30, 0)

    c = _Clock()
    monkeypatch.setattr(clock, "_utcnow", lambda: clock.to_cn(c.now).astimezone(timezone.utc))
    return c


@pytest.fixture(autouse=True)
def _clear_deleted_briefings():
    """删除晨报会记在进程内（本次运行不再自动生成）；测试之间不能串。"""
    yield
    from panel.briefing import service as briefing_service

    briefing_service.clear_deleted()


@pytest.fixture(autouse=True)
def _reset_alert_attempts():
    """alerts 的失败重试次数记在模块里；测试之间不能串。"""
    from panel.monitor import alerts

    alerts._attempts.clear()
    yield
    alerts._attempts.clear()


@pytest.fixture(autouse=True)
def _clear_deleted_reports():
    yield
    from panel.briefing import report_service

    report_service.clear_deleted()


@pytest.fixture(autouse=True)
def _no_market_network(request, monkeypatch):
    """午报/复盘取数函数默认禁止联网；需要数据的测试再 monkeypatch 一次（后者生效）。

    test_market_sources 在 akshare 层打补丁并直接调用这些函数，所以跳过它。"""
    if request.module.__name__.endswith(("test_market_sources", "test_fund_universe_sources", "test_industry_sources", "test_web_fetch")):
        return
    from panel.data import fund_universe_sources, industry_sources, market_sources, web_fetch

    def blocked(*args, **kwargs):
        raise RuntimeError("测试中禁止联网")

    for module in (market_sources, fund_universe_sources, industry_sources, web_fetch):
        for name in dir(module):
            if name.startswith("fetch_") and callable(getattr(module, name)):
                monkeypatch.setattr(module, name, blocked)


@pytest.fixture(autouse=True)
def _fake_ocr(monkeypatch):
    """Normal tests never construct the real RapidOCR."""
    from panel.library import ocr

    monkeypatch.setattr(ocr, "get_engine", lambda: (lambda image: ["假OCR文字"]))


class _FakeEmbedder:
    """Char-trigram hash -> 512-d, L2-normalised, deterministic. Similar texts score higher."""

    model_id = "fake-trigram"

    def embed(self, texts):
        import zlib

        import numpy as np

        out = np.zeros((len(texts), 512), dtype=np.float32)
        for i, t in enumerate(texts):
            s = f"  {t} "
            for j in range(len(s) - 2):
                out[i, zlib.crc32(s[j : j + 3].encode("utf-8")) % 512] += 1.0
            n = float(np.linalg.norm(out[i]))
            if n:
                out[i] /= n
        return out


@pytest.fixture(autouse=True)
def _fake_embedder(request, monkeypatch):
    """Normal tests never load the real embedding model (the real-model module opts out)."""
    if request.module.__name__.endswith("test_library_real_models"):
        return
    from panel.library import embed

    fake = _FakeEmbedder()
    monkeypatch.setattr(embed, "get_embedder", lambda: fake)
