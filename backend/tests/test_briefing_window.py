from datetime import date, datetime

from panel.briefing.window import compute
from panel.market.calendar import Calendar


def test_window_regular_day():
    # Tuesday 08:30 -> Monday 15:00 (the previous trading session's close)
    cal = Calendar(None)
    start, end = compute(cal, datetime(2026, 11, 3, 8, 30))
    assert start == datetime(2026, 11, 2, 15, 0)
    assert end == datetime(2026, 11, 3, 8, 30)


def test_window_after_holiday():
    # 2026-10-08 is the first trading day after the National Day holiday;
    # the window starts at the pre-holiday close (2026-09-30 15:00).
    cal = Calendar({date(2026, 9, 30), date(2026, 10, 8), date(2026, 10, 9)})
    start, end = compute(cal, datetime(2026, 10, 8, 8, 30))
    assert start == datetime(2026, 9, 30, 15, 0)
    assert end == datetime(2026, 10, 8, 8, 30)
