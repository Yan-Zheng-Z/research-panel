"""Fetch one web page for the library, refusing anything that points at the local machine
or a private network (SSRF guard).

Every hop (the first URL and each redirect ``Location``) is checked: scheme must be
http/https and every address the host resolves to must be a public one. Redirects are
followed by hand (max 5), the body is streamed and cut off at 10 MB, 20 s timeout.
Known limitation: DNS may answer differently between our check and the actual connect
(rebinding); this check cannot close that gap. Never logs URLs or page text.
"""

import ipaddress
import socket
import time
from urllib.parse import urljoin, urlsplit

import httpx

from panel import net
from panel.clock import stamp

MAX_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5
TIMEOUT = 20.0


class FetchRefused(Exception):
    """Refused or failed fetch; the message is a short Chinese reason."""


def _bad_ip(ip: ipaddress._BaseAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved
            or ip.is_multicast or ip.is_unspecified)


def _check_url(url: str) -> str:
    """Raise FetchRefused unless ``url`` is http(s) to a public host. Returns the host."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        parts.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        raise FetchRefused("网址不合法") from None
    if parts.scheme not in ("http", "https"):
        raise FetchRefused("仅支持 http / https 网址")
    if not host:
        raise FetchRefused("网址不合法")
    if host == "localhost" or host.endswith(".localhost"):
        raise FetchRefused("不允许访问本机或内网地址")
    try:
        addrs = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError:
            raise FetchRefused("无法解析网址的域名") from None
        addrs = []
        for info in infos:
            try:
                addrs.append(ipaddress.ip_address(info[4][0].split("%")[0]))
            except ValueError:
                raise FetchRefused("无法解析网址的域名") from None
        if not addrs:
            raise FetchRefused("无法解析网址的域名")
    if any(_bad_ip(a) for a in addrs):
        raise FetchRefused("不允许访问本机或内网地址")
    return host


def _client(settings: dict) -> httpx.Client:
    return net.httpx_client(settings)


def _get(client: httpx.Client, url: str) -> tuple[int, dict, bytes]:
    """One request, no redirect following; body capped at MAX_BYTES."""
    buf = bytearray()
    deadline = time.monotonic() + TIMEOUT
    with client.stream("GET", url, follow_redirects=False, timeout=TIMEOUT) as resp:
        headers = {k.lower(): v for k, v in resp.headers.items()}
        if 300 <= resp.status_code < 400:
            return resp.status_code, headers, b""
        for chunk in resp.iter_bytes():
            buf.extend(chunk)
            if len(buf) > MAX_BYTES:
                raise FetchRefused("网页过大（上限 10 MB）")
            if time.monotonic() > deadline:
                raise FetchRefused("网页下载超时")
        return resp.status_code, headers, bytes(buf)


def _decode(body: bytes, content_type: str) -> str:
    charset = None
    for part in content_type.split(";")[1:]:
        k, _, v = part.partition("=")
        if k.strip().lower() == "charset":
            charset = v.strip().strip('"\'')
    for enc in ([charset] if charset else []) + ["utf-8"]:
        try:
            return body.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("gb18030", errors="replace")


def fetch_page(url: str, settings: dict) -> dict:
    """-> {"final_url","content_type","html","body","fetched_at"} for a web page, or
    {"final_url","content_type","pdf","fetched_at"} for a PDF. Raises FetchRefused."""
    current = url
    try:
        with _client(settings) as client:
            for _ in range(MAX_REDIRECTS + 1):
                _check_url(current)
                status, headers, body = _get(client, current)
                if 300 <= status < 400:
                    loc = headers.get("location")
                    if not loc:
                        raise FetchRefused("网页跳转无效")
                    current = urljoin(current, loc)
                    continue
                if status != 200:
                    raise FetchRefused(f"网页下载失败（HTTP {status}）")
                ctype = headers.get("content-type", "")
                low = ctype.lower()
                out = {"final_url": current, "content_type": ctype, "fetched_at": stamp()}
                if "pdf" in low or body[:1024].lstrip().startswith(b"%PDF"):
                    return {**out, "pdf": body}
                if "html" in low or low.startswith("text/") or not low:
                    return {**out, "html": _decode(body, ctype), "body": body}
                raise FetchRefused("不支持的网页内容类型")
            raise FetchRefused("网页跳转次数过多")
    except FetchRefused:
        raise
    except httpx.HTTPError:
        raise FetchRefused("网页下载失败，请检查网络") from None
