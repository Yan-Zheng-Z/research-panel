import os

import httpx

from panel import net
from panel.settings_store import DEFAULTS


def test_manual_proxy_sets_env(clean_proxy_env):
    net.apply({**DEFAULTS, "network.proxy_mode": "manual", "network.proxy_url": "http://10.0.0.1:8080"})
    assert os.environ["HTTPS_PROXY"] == "http://10.0.0.1:8080"
    assert os.environ["HTTP_PROXY"] == "http://10.0.0.1:8080"
    assert "127.0.0.1" in os.environ["NO_PROXY"]


def test_none_proxy_clears_env(monkeypatch, clean_proxy_env):
    monkeypatch.setenv("HTTPS_PROXY", "x")
    net.apply({**DEFAULTS, "network.proxy_mode": "none"})
    assert "HTTPS_PROXY" not in os.environ and "HTTP_PROXY" not in os.environ
    assert "localhost" in os.environ["NO_PROXY"]


def test_system_mode_uses_getproxies(monkeypatch, clean_proxy_env):
    monkeypatch.setattr(net.urllib.request, "getproxies", lambda: {"https": "http://sys:1", "http": "http://sys:1"})
    net.apply({**DEFAULTS, "network.proxy_mode": "system"})
    assert os.environ["HTTPS_PROXY"] == "http://sys:1"


def test_toggles():
    assert net.akshare_allowed(DEFAULTS) and net.llm_allowed(DEFAULTS)
    assert not net.akshare_allowed({**DEFAULTS, "network.akshare_enabled": False})
    assert not net.llm_allowed({**DEFAULTS, "network.llm_enabled": False})


def test_httpx_client():
    c = net.httpx_client({**DEFAULTS, "network.proxy_mode": "none"})
    assert isinstance(c, httpx.Client)
    c.close()
    c = net.httpx_client({**DEFAULTS, "network.proxy_mode": "manual", "network.proxy_url": "http://10.0.0.1:8080"})
    c.close()


def test_system_after_manual_drops_manual_value(monkeypatch, clean_proxy_env):
    net.apply({**DEFAULTS, "network.proxy_mode": "manual", "network.proxy_url": "http://10.0.0.1:8080"})
    monkeypatch.setattr(net.urllib.request, "getproxies", lambda: {})
    net.apply({**DEFAULTS, "network.proxy_mode": "system"})
    assert "HTTPS_PROXY" not in os.environ and "HTTP_PROXY" not in os.environ


def test_env_restored_between_tests_marker():
    assert os.environ.get("HTTPS_PROXY") != "http://10.0.0.1:8080"
