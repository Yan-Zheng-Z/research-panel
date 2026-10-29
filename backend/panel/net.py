import os
import urllib.request

import httpx

_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")
_NO_PROXY = "127.0.0.1,localhost"
_original: dict[str, str] | None = None


def _snapshot() -> None:
    global _original
    if _original is None:
        _original = {k: os.environ[k] for k in _VARS if k in os.environ}


def _proxy_url(settings: dict) -> str | None:
    mode = settings.get("network.proxy_mode", "system")
    if mode == "manual":
        return settings.get("network.proxy_url") or None
    if mode == "system":
        proxies = urllib.request.getproxies()
        return proxies.get("https") or proxies.get("http")
    return None


def apply(settings: dict) -> None:
    _snapshot()
    mode = settings.get("network.proxy_mode", "system")
    for k in _VARS:
        os.environ.pop(k, None)
    if mode == "manual":
        url = settings.get("network.proxy_url") or ""
        if url:
            os.environ["HTTP_PROXY"] = url
            os.environ["HTTPS_PROXY"] = url
    elif mode == "system":
        os.environ.update(_original or {})
        proxies = urllib.request.getproxies()  # env first, then Windows registry
        for scheme, var in (("http", "HTTP_PROXY"), ("https", "HTTPS_PROXY")):
            if proxies.get(scheme) and var not in os.environ:
                os.environ[var] = proxies[scheme]
    os.environ["NO_PROXY"] = _NO_PROXY


def akshare_allowed(settings: dict) -> bool:
    return bool(settings.get("network.akshare_enabled", True))


def llm_allowed(settings: dict) -> bool:
    return bool(settings.get("network.llm_enabled", True))


def httpx_client(settings: dict) -> httpx.Client:
    return httpx.Client(proxy=_proxy_url(settings), trust_env=False, timeout=15.0)
