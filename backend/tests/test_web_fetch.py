import httpx
import pytest

from panel.data import web_fetch

PUBLIC = [(2, 1, 6, "", ("93.184.216.34", 0))]


def _client_for(handler, calls=None):
    def make(settings):
        return httpx.Client(transport=httpx.MockTransport(handler))

    return make


@pytest.fixture
def public_dns(monkeypatch):
    monkeypatch.setattr(web_fetch.socket, "getaddrinfo", lambda *a, **k: PUBLIC)


def _no_request(request):
    raise AssertionError("不应发出请求")


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/a", "http://10.0.0.1/", "http://localhost/", "http://[::1]/",
    "http://169.254.169.254/latest", "http://0.0.0.0/", "http://[::ffff:10.0.0.1]/",
])
def test_refuses_private_and_loopback(monkeypatch, url):
    monkeypatch.setattr(web_fetch, "_client", _client_for(_no_request))
    with pytest.raises(web_fetch.FetchRefused, match="本机或内网"):
        web_fetch.fetch_page(url, {})


def test_refuses_domain_resolving_to_private(monkeypatch):
    monkeypatch.setattr(web_fetch.socket, "getaddrinfo", lambda *a, **k: [
        (2, 1, 6, "", ("93.184.216.34", 0)), (2, 1, 6, "", ("192.168.1.5", 0))])
    monkeypatch.setattr(web_fetch, "_client", _client_for(_no_request))
    with pytest.raises(web_fetch.FetchRefused, match="本机或内网"):
        web_fetch.fetch_page("http://intranet.example.com/x", {})


def test_redirect_to_private_refused(monkeypatch, public_dns):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://127.0.0.1:8000/secret"})

    monkeypatch.setattr(web_fetch, "_client", _client_for(handler))
    with pytest.raises(web_fetch.FetchRefused, match="本机或内网"):
        web_fetch.fetch_page("http://example.com/a", {})
    assert seen == ["http://example.com/a"]


def test_redirect_followed_and_limited(monkeypatch, public_dns):
    def ok(request):
        if request.url.path == "/a":
            return httpx.Response(301, headers={"location": "/b"})
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"},
                              content="<html><title>好</title></html>".encode())

    monkeypatch.setattr(web_fetch, "_client", _client_for(ok))
    r = web_fetch.fetch_page("http://example.com/a", {})
    assert r["final_url"] == "http://example.com/b" and "好" in r["html"]

    loop = lambda request: httpx.Response(302, headers={"location": "/again"})  # noqa: E731
    monkeypatch.setattr(web_fetch, "_client", _client_for(loop))
    with pytest.raises(web_fetch.FetchRefused, match="跳转次数"):
        web_fetch.fetch_page("http://example.com/a", {})


def test_size_limit_10mb(monkeypatch, public_dns):
    big = b"a" * (10 * 1024 * 1024 + 1)
    monkeypatch.setattr(web_fetch, "_client", _client_for(
        lambda request: httpx.Response(200, headers={"content-type": "text/html"}, content=big)))
    with pytest.raises(web_fetch.FetchRefused, match="10 MB"):
        web_fetch.fetch_page("http://example.com/", {})
    ok = b"<html>" + b"a" * (10 * 1024 * 1024 - 100) + b"</html>"
    monkeypatch.setattr(web_fetch, "_client", _client_for(
        lambda request: httpx.Response(200, headers={"content-type": "text/html"}, content=ok)))
    assert web_fetch.fetch_page("http://example.com/", {})["body"] == ok


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/a", "javascript:1", "//x"])
def test_non_http_scheme_refused(monkeypatch, url):
    monkeypatch.setattr(web_fetch, "_client", _client_for(_no_request))
    with pytest.raises(web_fetch.FetchRefused):
        web_fetch.fetch_page(url, {})


def test_pdf_returned_as_bytes(monkeypatch, public_dns):
    monkeypatch.setattr(web_fetch, "_client", _client_for(
        lambda request: httpx.Response(200, headers={"content-type": "application/pdf"},
                                       content=b"%PDF-1.4 x")))
    r = web_fetch.fetch_page("https://example.com/a.pdf", {})
    assert r["pdf"] == b"%PDF-1.4 x" and "html" not in r


def test_http_error_and_bad_type(monkeypatch, public_dns):
    monkeypatch.setattr(web_fetch, "_client", _client_for(lambda r: httpx.Response(404)))
    with pytest.raises(web_fetch.FetchRefused, match="404"):
        web_fetch.fetch_page("http://example.com/", {})
    monkeypatch.setattr(web_fetch, "_client", _client_for(
        lambda r: httpx.Response(200, headers={"content-type": "image/png"}, content=b"x")))
    with pytest.raises(web_fetch.FetchRefused, match="类型"):
        web_fetch.fetch_page("http://example.com/", {})


@pytest.mark.parametrize("url", [
    "http://100.64.0.1/", "http://[fec0::1]/", "http://2130706433/", "http://0x7f.0.0.1/",
    "http://017700000001/", "http://192.0.2.1/", "http://[fc00::1]/",
])
def test_non_global_and_legacy_literals_refused(monkeypatch, url):
    monkeypatch.setattr(web_fetch, "_client", _client_for(_no_request))
    with pytest.raises(web_fetch.FetchRefused, match="本机或内网"):
        web_fetch.fetch_page(url, {})


def test_fake_ip_range_gets_specific_message(monkeypatch):
    monkeypatch.setattr(web_fetch.socket, "getaddrinfo",
                        lambda *a, **k: [(2, 1, 6, "", ("198.18.0.23", 0))])
    monkeypatch.setattr(web_fetch, "_client", _client_for(_no_request))
    with pytest.raises(web_fetch.FetchRefused) as e:
        web_fetch.fetch_page("http://example.com/", {})
    assert str(e.value) == ("该网址被解析到代理软件的虚拟地址（198.18.x.x），无法确认是否为内网，"
                            "已拒绝。可在代理软件中关闭 fake-ip 或改用其他模式后重试。")


def test_total_deadline_covers_body_and_hops(monkeypatch, public_dns):
    import time

    monkeypatch.setattr(web_fetch, "TIMEOUT", 0.4)

    class Slow(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(50):
                time.sleep(0.1)
                yield b"a"

    monkeypatch.setattr(web_fetch, "_client", _client_for(
        lambda r: httpx.Response(200, headers={"content-type": "text/html"}, stream=Slow())))
    t0 = time.monotonic()
    with pytest.raises(web_fetch.FetchRefused, match="超时"):
        web_fetch.fetch_page("http://example.com/", {})
    assert time.monotonic() - t0 < 2

    # slow redirects: each hop is fast, the whole call is not
    def hop(request):
        time.sleep(0.15)
        return httpx.Response(302, headers={"location": "/n"})

    monkeypatch.setattr(web_fetch, "_client", _client_for(hop))
    with pytest.raises(web_fetch.FetchRefused, match="超时"):
        web_fetch.fetch_page("http://example.com/", {})
