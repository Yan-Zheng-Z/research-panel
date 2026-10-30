import time
from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from panel.data import akshare_universe
from panel.data.source import DataUnavailable, call_source
from panel.market.calendar import fetch_trade_calendar

# name -> zero-arg adapter returning a DataFrame; later phases register more here.
REGISTRY: dict[str, Callable[[], pd.DataFrame]] = {
    "stocks": akshare_universe.fetch_stocks,
    "funds": akshare_universe.fetch_funds,
    "trade_calendar": fetch_trade_calendar,
}


@dataclass
class CheckResult:
    name: str
    ok: bool
    rows: int
    error: str | None
    elapsed_ms: int


def run(conn, settings: dict, lock=None) -> list[CheckResult]:
    results = []
    for name, fn in list(REGISTRY.items()):
        start = time.monotonic()
        try:
            df = call_source(conn, name, fn, settings=settings, lock=lock)
            ok, rows, error = True, len(df), None
        except DataUnavailable as e:
            ok, rows, error = False, 0, e.reason
        results.append(
            CheckResult(name, ok, rows, error, int((time.monotonic() - start) * 1000))
        )
    return results
