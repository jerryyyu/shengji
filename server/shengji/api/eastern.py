"""US Eastern calendar days, which the server counts every player's days in."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

# A play day (``accounts._PLAY_DAYS_V14``) and the leaderboard's day streak
# (``ratings.day_streak``) count Eastern dates. The offset follows the US rule in force since 2007 (daylight time
# from 02:00 on March's second Sunday to 02:00 on November's first Sunday),
# computed here so the server needs no time zone database.
EST_OFFSET = -5 * 3600
EDT_OFFSET = -4 * 3600


def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def et_offset(t: float) -> int:
    """US Eastern's offset from UTC in seconds at unix time ``t``."""
    utc = datetime.fromtimestamp(int(t), UTC)
    start = datetime(*_nth_sunday(utc.year, 3, 2).timetuple()[:3], 7, tzinfo=UTC)
    end = datetime(*_nth_sunday(utc.year, 11, 1).timetuple()[:3], 6, tzinfo=UTC)
    return EDT_OFFSET if start <= utc < end else EST_OFFSET


def et_day(t: float) -> int:
    """The US Eastern calendar date at unix time ``t``, as days since
    1970-01-01."""
    return (int(t) + et_offset(t)) // 86400
