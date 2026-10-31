"""Briefing time window: from the previous session's close to the generation time."""

from datetime import datetime, time, timedelta

from panel.market.calendar import Calendar

SESSION_CLOSE = time(15, 0)


def compute(cal: Calendar, now: datetime) -> tuple[datetime, datetime]:
    """Return ``(window_start, window_end)`` in naive Beijing time.

    ``window_start`` is 15:00 on the last trading day strictly before ``now``'s day
    (so Monday starts at the previous Friday, and the day after a holiday starts at
    the pre-holiday close). ``window_end`` is ``now`` itself.
    """
    previous = cal.last_trading_day(now.date() - timedelta(days=1))
    return datetime.combine(previous, SESSION_CLOSE), now
