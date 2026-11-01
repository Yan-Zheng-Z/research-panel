import logging
import os
import shutil
import tempfile
import urllib.request
from pathlib import Path

import httpx

log = logging.getLogger("panel.net")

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


def _default_ca_candidates() -> list[Path]:
    out: list[Path] = []
    for var in ("ProgramData", "PUBLIC"):
        base = os.environ.get(var)
        if base:
            out.append(Path(base) / "ResearchPanel")
    # The Windows temp dir is not always usable (or not ASCII when the project
    # lives under a non-ASCII path); the per-user temp folder is the reliable spot.
    profile = os.environ.get("USERPROFILE")
    if profile:
        out.append(Path(profile) / "AppData" / "Local" / "Temp" / "ResearchPanel")
    system_root = os.environ.get("SystemRoot")
    if system_root:
        out.append(Path(system_root) / "Temp" / "ResearchPanel")
    out.append(Path(tempfile.gettempdir()) / "ResearchPanel")
    return out


# Diagnostics for smoke: why each ASCII CA candidate failed (never contains data).
CA_ERRORS: list[str] = []


def _windows_short_path(path: Path) -> Path | None:
    """Return an ASCII 8.3 short path for ``path`` when Windows provides one.

    The project lives under ``操作面板``; the short form (e.g. ``C119~1``) is
    pure ASCII and points at the same file, so curl_cffi can read the bundled
    CA without copying anything.
    """
    if os.name != "nt":
        return None
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))
        short = buf.value
        if n and short and str(short).isascii() and Path(short).exists():
            return Path(short)
    except (AttributeError, OSError):
        pass
    return None


def ensure_ascii_ca_bundle(
    src: Path | None = None, candidates: list[Path] | None = None
) -> Path | None:
    """curl_cffi cannot open a CA file under a non-ASCII path; make sure one exists at an ASCII path."""
    CA_ERRORS.clear()
    if src is None:
        import certifi

        src = Path(certifi.where())
    src = Path(src)
    chosen: Path | None = None
    if str(src).isascii():
        chosen = src
    else:
        # An explicit candidate list means the caller wants the copy semantics
        # (tests do this); production uses the bundled file's ASCII short path.
        if candidates is None:
            short = _windows_short_path(src)
            if short is not None:
                chosen = short
        if not src.exists():
            CA_ERRORS.append(f"src missing: {src}")
        if chosen is None:
            pool = _default_ca_candidates() if candidates is None else candidates
            for d in pool:
                d = Path(d)
                target = d / "cacert.pem"
                if not str(target).isascii():
                    CA_ERRORS.append(f"non-ascii: {target}")
                    continue
                try:
                    d.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, target)
                except OSError as e:
                    CA_ERRORS.append(f"{target}: {type(e).__name__}: {e}")
                    continue
                chosen = target
                break
    if chosen is None:
        log.warning("no ASCII-safe location for CA bundle: %s", src)
        return None
    os.environ["CURL_CA_BUNDLE"] = str(chosen)
    os.environ["SSL_CERT_FILE"] = str(chosen)
    return chosen
