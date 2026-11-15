import pandas as pd
import pytest

from panel.data import industry_sources, market_sources
from panel.data.source import DataUnavailable
from panel.industry import service


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    service.clear_caches()
    monkeypatch.setattr("panel.data.source.time.sleep", lambda s: None)
    yield
    service.clear_caches()


def _row(name, pct):
    return {"name": name, "pct": pct, "amount_yi": 100.0, "net_inflow_yi": 1.0,
            "up": 10, "down": 2, "leader": "龙头", "leader_pct": 3.0}


def _reports():
    return pd.DataFrame(
        [{"date": "2026-11-10", "title": f"报告{i}", "industry": "半导体", "org": "某证券", "rating": "买入",
          "info_code": f"AP{i}", "pdf_url": f"https://pdf.dfcfw.com/pdf/H3_AP{i}_1.pdf"} for i in range(3)]
    )


def test_recent_reports_reuses_cache(ctx, conn, monkeypatch):
    calls = []

    def fake(*a, **k):
        calls.append(1)
        return _reports()

    monkeypatch.setattr(industry_sources, "fetch_industry_reports", fake)
    settings = service._settings(ctx)
    first = service.recent_reports(settings)
    second = service.recent_reports(settings)
    assert [r["title"] for r in first] == ["报告0", "报告1", "报告2"]
    assert second == first
    assert len(calls) == 1


def test_industry_names_raises_when_list_fails(ctx, conn, monkeypatch):
    def boom():
        raise RuntimeError("断网")

    monkeypatch.setattr(market_sources, "fetch_ths_industries", boom)
    with pytest.raises(DataUnavailable) as e:
        service.industry_names(ctx)
    assert e.value.source == "同花顺行业板块"
    assert e.value.reason
    with pytest.raises(DataUnavailable):
        service.board_row(ctx, "半导体")


def test_board_row_matches_name(ctx, conn, monkeypatch):
    df = pd.DataFrame([_row("半导体", 1.5), _row("电力", 0.2), _row("电力设备", 0.3)])
    monkeypatch.setattr(market_sources, "fetch_ths_industries", lambda: df)
    assert service.industry_names(ctx) == ["半导体", "电力", "电力设备"]
    assert service.board_row(ctx, "半导体")["pct"] == 1.5
    assert service.board_row(ctx, "电力")["name"] == "电力"
    assert service.board_row(ctx, "半导体Ⅱ")["name"] == "半导体"
    assert service.board_row(ctx, "不存在的行业") is None
