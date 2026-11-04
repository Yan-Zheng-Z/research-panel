"""Rule-based market signals for the daily reports (no IO, no AI).

Every function is pure: inputs in, value out. Returns None when the inputs are missing
or the result cannot be computed, so the caller can show "无数据" for that block only.
"""

from __future__ import annotations

WARM_RATIO = 0.6
COLD_RATIO = 0.4
CALM_BAND = 0.3


def market_signal(up: int | None, down: int | None) -> str | None:
    """Breadth signal from advancing / declining counts."""
    if up is None or down is None:
        return None
    total = up + down
    if total == 0:
        return None
    ratio = up / total
    if ratio >= WARM_RATIO:
        return "偏暖"
    if ratio <= COLD_RATIO:
        return "偏冷"
    return "中性"


def overnight_signal(pcts: list[float]) -> str | None:
    """Overnight overseas-index signal (plan Q39).

    All |pct| < 0.3 -> 平稳; otherwise more ups than downs -> 偏强,
    more downs than ups -> 偏弱; a tie -> 平稳.
    """
    if not pcts:
        return None
    if all(abs(p) < CALM_BAND for p in pcts):
        return "隔夜平稳"
    ups = sum(1 for p in pcts if p > 0)
    downs = sum(1 for p in pcts if p < 0)
    if ups > downs:
        return "隔夜偏强"
    if downs > ups:
        return "隔夜偏弱"
    return "隔夜平稳"


def turnover_change(today_yi: float | None, previous_yi: float | None) -> float | None:
    """Percentage change of turnover versus the previous session, 1 decimal place."""
    if today_yi is None or previous_yi is None or previous_yi == 0:
        return None
    return round((today_yi / previous_yi - 1) * 100, 1)


def style_spreads(pct_by_name: dict[str, float]) -> dict[str, float]:
    """Style spreads in percentage points, 2 decimal places.

    A spread is only produced when both of its indices are present.
    """
    spreads: dict[str, float] = {}
    if "中证1000" in pct_by_name and "沪深300" in pct_by_name:
        spreads["中证1000减沪深300"] = round(pct_by_name["中证1000"] - pct_by_name["沪深300"], 2)
    if "创业板指" in pct_by_name and "上证50" in pct_by_name:
        spreads["创业板指减上证50"] = round(pct_by_name["创业板指"] - pct_by_name["上证50"], 2)
    return spreads


def streaks(today_top: list[str], history: list[list[str]]) -> dict[str, int]:
    """Consecutive days (today counts as 1) each name has appeared in the top list.

    history is ordered newest first and holds the top lists of earlier sessions.
    """
    result: dict[str, int] = {}
    for name in today_top:
        count = 1
        for day in history:
            if name not in day:
                break
            count += 1
        result[name] = count
    return result
