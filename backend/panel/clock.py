"""The single Beijing clock (ruling P14).

Every stored timestamp is naive Beijing time (``YYYY-MM-DDTHH:MM:SS``) and every
"today" / staleness comparison uses Beijing time, whatever zone the machine runs in.
Intentionally-UTC stamps (workspace registry, backup manifest) do not use this module.

Tests freeze time for the whole app by patching ``_utcnow``.
"""

from datetime import date, datetime, timedelta, timezone

CN_TZ = timezone(timedelta(hours=8))


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def now_cn_aware() -> datetime:
    """Current Beijing time, tz-aware (CN_TZ)."""
    return _utcnow().astimezone(CN_TZ)


def now_cn() -> datetime:
    """Current Beijing time, naive."""
    return now_cn_aware().replace(tzinfo=None)


def today_cn() -> date:
    return now_cn().date()


def stamp() -> str:
    """Storage stamp: naive Beijing ISO time to the second."""
    return now_cn().isoformat(timespec="seconds")


def to_cn(dt: datetime) -> datetime:
    """Aware Beijing datetime; a naive value is read as Beijing (how stamps are stored)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=CN_TZ)
    return dt.astimezone(CN_TZ)
