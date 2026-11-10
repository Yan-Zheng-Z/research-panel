import pandas as pd
import pytest

from panel.data import industry_sources, market_sources
from panel.industry import service

BLOCK_KEYS = {"status", "data", "fetched_at", "source", "error", "last_success_at", "stale"}


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    service.clear_caches()
    monkeypatch.setattr("panel.data.source.time.sleep", lambda s: None)


def _industries():
    return pd.DataFrame(
        [
            {"name": "半导体", "pct": 10.5, "amount_yi": 2672.3, "net_inflow_yi": 260.7,
             "up": 188, "down": 2, "leader": "京仪装备", "leader_pct": 20.0},
        ]
    )


def _flow():
    return pd.DataFrame(
        [
            {"name": "半导体", "pct": 10.5, "inflow_yi": 900.0, "outflow_yi": 640.0, "net_yi": 260.0},
            {"name": "银行", "pct": 0.1, "inflow_yi": 1.0, "outflow_yi": 2.0, "net_yi": -1.0},
        ]
    )


def _index():
    return pd.DataFrame(
        {"date": ["2026-11-06", "2026-11-09"], "open": [1.0, 2.0], "high": [1.0, 2.0],
         "low": [1.0, 2.0], "close": [1.5, 2.5], "volume": [10.0, 20.0], "amount": [100.0, 200.0]}
    )


def _reports(industries):
    return pd.DataFrame(
        [
            {"date": "2026-11-10", "title": f"报告{i}", "industry": ind, "org": "某证券", "rating": "买入",
             "info_code": f"AP{i}", "pdf_url": f"https://pdf.dfcfw.com/pdf/H3_AP{i}_1.pdf"}
            for i, ind in enumerate(industries)
        ]
    )


def test_industry_list_block_format(client, monkeypatch):
    calls = []

    def fake():
        calls.append(1)
        return _industries()

    monkeypatch.setattr(market_sources, "fetch_ths_industries", fake)
    b = client.get("/api/industry").json()
    assert set(b) == BLOCK_KEYS and b["status"] == "ok" and b["error"] is None
    assert b["fetched_at"] and b["data"][0]["name"] == "半导体"
    assert set(b["data"][0]) >= {"pct", "amount_yi", "net_inflow_yi", "up", "down", "leader", "leader_pct"}
    client.get("/api/industry")
    assert len(calls) == 1  # 60 秒内走缓存


def test_industry_detail_reports_matched_by_name(client, monkeypatch):
    monkeypatch.setattr(industry_sources, "fetch_industry_index", lambda n, s, e: _index())
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", lambda: _flow())
    monkeypatch.setattr(
        industry_sources, "fetch_industry_reports",
        lambda begin, end, page_size=50, page_no=1, client=None: _reports(["半导体", "数字芯片设计", "半导体Ⅱ", "银行", "电力"]),
    )
    r = client.get("/api/industry/半导体").json()
    assert set(r) == {"index", "flow", "reports"}
    for b in r.values():
        assert set(b) == BLOCK_KEYS and b["status"] == "ok"
    assert [x["industry"] for x in r["reports"]["data"]] == ["半导体", "半导体Ⅱ"]
    assert r["reports"]["data"][0]["pdf_url"].startswith("https://pdf.dfcfw.com/")
    assert r["flow"]["data"]["net_yi"] == 260.0
    assert [p["close"] for p in r["index"]["data"]] == [1.5, 2.5]


def test_industry_detail_one_block_failing(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("同花顺挂了")

    monkeypatch.setattr(industry_sources, "fetch_industry_index", boom)
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", lambda: _flow())
    monkeypatch.setattr(
        industry_sources, "fetch_industry_reports",
        lambda begin, end, page_size=50, page_no=1, client=None: _reports(["半导体"]),
    )
    r = client.get("/api/industry/半导体").json()
    assert r["index"]["status"] == "error" and r["index"]["data"] is None and r["index"]["error"]
    assert r["flow"]["status"] == "ok" and r["reports"]["status"] == "ok"
    assert len(r["reports"]["data"]) == 1


def test_industry_matches_containment():
    m = service.industry_matches
    assert m("半导体", "半导体") and m("半导体", "半导体Ⅱ") and m("半导体Ⅱ", "半导体")
    assert m("电力", "电力设备") and m("电力设备", "电力")  # 包含关系双向成立
    assert not m("银行", "电力") and not m("", "电力")


def test_industry_flow_containment_fallback_prefers_shortest(client, monkeypatch):
    flow = pd.DataFrame(
        [
            {"name": "电力设备及新能源", "pct": 1.0, "inflow_yi": 1.0, "outflow_yi": 1.0, "net_yi": 5.0},
            {"name": "电力设备", "pct": 1.0, "inflow_yi": 1.0, "outflow_yi": 1.0, "net_yi": 7.0},
        ]
    )
    monkeypatch.setattr(industry_sources, "fetch_industry_index", lambda n, s, e: _index())
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", lambda: flow)
    monkeypatch.setattr(industry_sources, "fetch_industry_reports", lambda *a, **k: _reports([]))
    r = client.get("/api/industry/电力").json()
    assert r["flow"]["status"] == "ok" and r["flow"]["data"]["net_yi"] == 7.0


def test_industry_flow_not_found(client, monkeypatch):
    monkeypatch.setattr(industry_sources, "fetch_industry_index", lambda n, s, e: _index())
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", lambda: _flow())
    monkeypatch.setattr(industry_sources, "fetch_industry_reports", lambda *a, **k: _reports([]))
    r = client.get("/api/industry/钢铁").json()
    assert r["flow"]["status"] == "error" and r["flow"]["error"] == "资金流表中没有该行业"
    assert r["index"]["status"] == "ok"


def test_industry_list_error_block(client, monkeypatch):
    def boom():
        raise RuntimeError("连不上")

    monkeypatch.setattr(market_sources, "fetch_ths_industries", boom)
    b = client.get("/api/industry").json()
    assert set(b) == BLOCK_KEYS and b["status"] == "error" and b["data"] is None and b["error"]


def test_industry_list_cache_expires(client, monkeypatch):
    calls = []
    now = [1000.0]
    monkeypatch.setattr(service, "_monotonic", lambda: now[0])
    monkeypatch.setattr(market_sources, "fetch_ths_industries", lambda: calls.append(1) or _industries())
    client.get("/api/industry")
    now[0] += 30
    client.get("/api/industry")
    assert len(calls) == 1
    now[0] += 31
    client.get("/api/industry")
    assert len(calls) == 2


def test_industry_reports_multi_page_stops_at_short_page(client, monkeypatch):
    pages = []

    def fake(begin, end, page_size=50, page_no=1, client=None):
        pages.append(page_no)
        n = page_size if page_no < 3 else 5
        return _reports(["半导体"] * n)

    monkeypatch.setattr(industry_sources, "fetch_industry_index", lambda n, s, e: _index())
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", lambda: _flow())
    monkeypatch.setattr(industry_sources, "fetch_industry_reports", fake)
    r = client.get("/api/industry/半导体").json()
    assert pages == [1, 2, 3] and len(r["reports"]["data"]) == 205


def test_industry_reports_page_cap_and_cache(client, monkeypatch):
    pages = []
    now = [0.0]
    monkeypatch.setattr(service, "_monotonic", lambda: now[0])

    def fake(begin, end, page_size=50, page_no=1, client=None):
        pages.append(page_no)
        return _reports(["半导体"] * page_size)  # 永远满页

    monkeypatch.setattr(industry_sources, "fetch_industry_index", lambda n, s, e: _index())
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", lambda: _flow())
    monkeypatch.setattr(industry_sources, "fetch_industry_reports", fake)
    client.get("/api/industry/半导体")
    assert pages == list(range(1, 16))
    client.get("/api/industry/银行")  # 6 小时内不再联网
    assert len(pages) == 15
    now[0] += 6 * 3600 + 1
    client.get("/api/industry/银行")
    assert len(pages) == 30


def test_industry_cached_reports_keep_real_fetch_time(client, monkeypatch):
    stamps = iter(["2026-11-10 09:00:00", "2026-11-10 09:00:01", "2026-11-10 09:00:02",
                   "2026-11-10 09:00:03", "2026-11-10 09:00:04", "2026-11-10 09:00:05"])
    monkeypatch.setattr(service.clock, "stamp", lambda: next(stamps))
    monkeypatch.setattr(industry_sources, "fetch_industry_index", lambda n, s, e: _index())
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", lambda: _flow())
    monkeypatch.setattr(industry_sources, "fetch_industry_reports", lambda *a, **k: _reports(["半导体"]))
    first = client.get("/api/industry/半导体").json()["reports"]
    second = client.get("/api/industry/半导体").json()["reports"]
    assert first["fetched_at"] == second["fetched_at"] == first["last_success_at"]
    assert second["last_success_at"] == first["fetched_at"]


def _hang(release, seen=None):
    def fake(*a, **k):
        if seen is not None:
            seen.append(getattr(market_sources._ths_local, "wait", None))
        release.wait(5)
        return _flow()

    return fake


def test_industry_detail_bounded_when_source_hangs(client, monkeypatch):
    import threading
    import time

    release = threading.Event()
    seen = []
    monkeypatch.setattr(service, "BLOCK_TIMEOUT", 0.3)
    monkeypatch.setattr(industry_sources, "fetch_industry_index", lambda n, s, e: _index())
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", _hang(release, seen))
    monkeypatch.setattr(industry_sources, "fetch_industry_reports", lambda *a, **k: _reports(["半导体"]))
    try:
        t0 = time.monotonic()
        r = client.get("/api/industry/半导体").json()
        elapsed = time.monotonic() - t0
    finally:
        release.set()
    assert elapsed < 2.0
    assert r["flow"]["status"] == "error" and r["flow"]["error"] == "数据源响应超时，稍后重试"
    assert set(r["flow"]) == BLOCK_KEYS
    assert r["index"]["status"] == "ok" and r["reports"]["status"] == "ok"
    assert seen == [service.THS_WAIT]  # user-facing calls wait less for the THS lock


def test_industry_list_bounded_when_source_hangs(client, monkeypatch):
    import threading
    import time

    release = threading.Event()
    monkeypatch.setattr(service, "BLOCK_TIMEOUT", 0.3)
    monkeypatch.setattr(market_sources, "fetch_ths_industries", _hang(release))
    try:
        t0 = time.monotonic()
        b = client.get("/api/industry").json()
        elapsed = time.monotonic() - t0
    finally:
        release.set()
    assert elapsed < 2.0
    assert set(b) == BLOCK_KEYS and b["status"] == "error" and b["error"] == "数据源响应超时，稍后重试"


def test_industry_user_paths_do_not_retry(client, monkeypatch):
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise RuntimeError("连不上")

    monkeypatch.setattr(market_sources, "fetch_ths_industries", boom)
    monkeypatch.setattr(industry_sources, "fetch_industry_index", boom)
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", boom)
    monkeypatch.setattr(industry_sources, "fetch_industry_reports", boom)
    client.get("/api/industry")
    client.get("/api/industry/半导体")
    assert len(calls) == 4  # one try per block, no retries


def _detail_sources(monkeypatch, reports):
    monkeypatch.setattr(industry_sources, "fetch_industry_index", lambda n, s, e: _index())
    monkeypatch.setattr(market_sources, "fetch_ths_fund_flow", lambda: _flow())
    monkeypatch.setattr(industry_sources, "fetch_industry_reports", reports)


def test_industry_reports_prefer_exact_over_sibling(client, monkeypatch):
    _detail_sources(monkeypatch, lambda *a, **k: _reports(["电力", "电力设备", "电力Ⅱ", "电网设备"]))
    r = client.get("/api/industry/电力").json()
    assert [x["industry"] for x in r["reports"]["data"]] == ["电力", "电力Ⅱ"]
    service.clear_caches()
    _detail_sources(monkeypatch, lambda *a, **k: _reports(["电力设备及新能源", "新能源电力设备综合", "银行"]))
    r = client.get("/api/industry/电力设备").json()  # no same name: the closest containing name
    assert [x["industry"] for x in r["reports"]["data"]] == ["电力设备及新能源"]


def test_best_industry_matches():
    m = service.best_matches
    assert m("半导体", ["半导体", "半导体Ⅱ", "数字芯片设计"]) == {"半导体", "半导体Ⅱ"}
    assert m("电力", ["电力设备", "电力设备及新能源", "银行"]) == {"电力设备"}
    assert m("银行", ["电力"]) == set()


def test_industry_reports_concurrent_misses_fetch_once(client, monkeypatch):
    import threading

    gate = threading.Event()
    pages = []

    def slow(begin, end, page_size=50, page_no=1, client=None):
        pages.append(page_no)
        gate.wait(5)
        return _reports(["半导体"])

    _detail_sources(monkeypatch, slow)
    settings = {}
    out = []
    threads = [threading.Thread(target=lambda: out.append(service._all_reports(settings))) for _ in range(3)]
    for t in threads:
        t.start()
    import time

    time.sleep(0.2)
    gate.set()
    for t in threads:
        t.join(5)
    assert pages == [1] and len(out) == 3


def test_industry_reports_failure_cached_for_a_while(client, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(service, "_monotonic", lambda: now[0])
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise RuntimeError("连不上")

    _detail_sources(monkeypatch, boom)
    assert client.get("/api/industry/半导体").json()["reports"]["status"] == "error"
    assert client.get("/api/industry/银行").json()["reports"]["status"] == "error"
    assert len(calls) == 1  # the failure is remembered for a few minutes
    now[0] += service.REPORT_FAIL_TTL_S + 1
    client.get("/api/industry/半导体")
    assert len(calls) == 2


def test_industry_reports_later_page_failure_keeps_earlier_pages(client, monkeypatch):
    def fake(begin, end, page_size=50, page_no=1, client=None):
        if page_no == 3:
            raise RuntimeError("第三页挂了")
        return _reports(["半导体"] * page_size)

    _detail_sources(monkeypatch, fake)
    b = client.get("/api/industry/半导体").json()["reports"]
    assert b["status"] == "ok" and len(b["data"]) == 200
    assert b["error"] == "研报只取到前 2 页，其余稍后重试"


def test_industry_name_with_slash(client, monkeypatch):
    seen = []
    monkeypatch.setattr(service, "detail", lambda ctx, name: seen.append(name) or {})
    assert client.get("/api/industry/电力%2F新能源").status_code == 200
    assert client.get("/api/industry/电力/新能源").status_code == 200
    assert seen == ["电力/新能源", "电力/新能源"]
