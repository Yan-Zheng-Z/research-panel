import json
from datetime import date
from pathlib import Path

import akshare
import httpx
import pandas as pd

from panel.data import industry_sources

FX = Path(__file__).parent / "fixtures"


def test_industry_index_columns(monkeypatch):
    calls = {}

    def fake(**kw):
        calls.update(kw)
        return pd.read_csv(FX / "akshare" / "ths_industry_index.csv", dtype=str)

    monkeypatch.setattr(akshare, "stock_board_industry_index_ths", fake)
    df = industry_sources.fetch_industry_index("半导体", date(2025, 10, 1), date(2025, 11, 5))
    assert list(df.columns) == ["date", "open", "high", "low", "close", "volume", "amount"]
    assert calls == {"symbol": "半导体", "start_date": "20251001", "end_date": "20251105"}
    assert len(df) > 0 and df["close"].dtype.kind == "f"
    assert df["date"].iloc[0] == "2025-10-09"
    assert df["close"].iloc[0] == 12812.207


def test_industry_reports_pdf_url():
    payload = json.loads((FX / "em_industry_reports.json").read_text(encoding="utf-8"))
    seen = {}

    def handler(request: httpx.Request):
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    df = industry_sources.fetch_industry_reports(date(2026, 10, 11), date(2026, 11, 10), 15, client=client)
    assert list(df.columns) == ["date", "title", "industry", "org", "rating", "info_code", "pdf_url"]
    assert len(df) == len(payload["data"]) > 0
    row = df.iloc[0]
    assert row["pdf_url"] == f"https://pdf.dfcfw.com/pdf/H3_{row['info_code']}_1.pdf"
    assert len(row["date"]) == 10 and row["date"].startswith("2026-")
    assert seen["params"]["qType"] == "1" and seen["params"]["pageSize"] == "15"
    assert seen["params"]["beginTime"] == "2026-10-11" and seen["params"]["endTime"] == "2026-11-10"
