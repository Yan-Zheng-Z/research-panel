import os
import urllib.request

import httpx

_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")
_NO_PROXY = "127.0.0.1,localhost"
_ours: dict[str, str] = {}  # env vars (name -> value) that apply() itself set


def _set(name: str, value: str) -> None:
    os.environ[name] = value
    _ours[name] = value


def _drop_ours() -> None:
    for name, value in _ours.items():
        if os.environ.get(name) == value:
            del os.environ[name]
    _ours.clear()


def _proxy_url(settings: dict) -> str | None:
    mode = settings.get("network.proxy_mode", "system")
    if mode == "manual":
        return settings.get("network.proxy_url") or None
    if mode == "system":
        proxies = urllib.request.getproxies()
        return proxies.get("https") or proxies.get("http")
    return None


def apply(settings: dict) -> None:
    mode = settings.get("network.proxy_mode", "system")
    _drop_ours()
    if mode in ("manual", "none"):
        for k in _VARS:
            os.environ.pop(k, None)
    if mode == "manual":
        url = settings.get("network.proxy_url") or ""
        if url:
            _set("HTTP_PROXY", url)
            _set("HTTPS_PROXY", url)
    elif mode == "system":
        proxies = urllib.request.getproxies()  # env first, then Windows registry
        for scheme, var in (("http", "HTTP_PROXY"), ("https", "HTTPS_PROXY")):
            if proxies.get(scheme) and var not in os.environ:
                _set(var, proxies[scheme])
    _set("NO_PROXY", _NO_PROXY)


def akshare_allowed(settings: dict) -> bool:
    return bool(settings.get("network.akshare_enabled", True))


def llm_allowed(settings: dict) -> bool:
    return bool(settings.get("network.llm_enabled", True))


def httpx_client(settings: dict) -> httpx.Client:
    return httpx.Client(proxy=_proxy_url(settings), trust_env=False, timeout=15.0)
