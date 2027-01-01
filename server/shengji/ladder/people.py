"""Where the best people stand, for the bots' board: one average, on the same scale."""
from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable
from contextlib import closing

from ..api import accounts
from ..api.ratings import PROVISIONAL_ROUNDS

log = logging.getLogger(__name__)

TOP_PLAYERS = 5
# the average moves slowly, so one reading serves every visitor for this long
TTL_S = 3600.0
# and after a failed reading none tries again for this long
RETRY_S = 60.0


def read_average(store: accounts.Store) -> float | None:
    """The mean rating of the ``TOP_PLAYERS`` best players the leaderboard
    shows whose rating has settled (its "new" label is off), or None when
    there are fewer."""
    with closing(store._open()) as conn:
        best = [row["rating"] for row in conn.execute(
            """SELECT rating FROM users u WHERE leaderboard_visible AND online_rounds >= ?
               AND EXISTS (SELECT 1 FROM rating_events e WHERE e.user_id = u.id)
               ORDER BY rating DESC LIMIT ?""", (PROVISIONAL_ROUNDS, TOP_PLAYERS))]
    return round(sum(best) / TOP_PLAYERS, 1) if len(best) == TOP_PLAYERS else None


class TopPlayers:
    """The average, read at most once an hour. The board is whole without it,
    so a failed reading leaves the last one standing and is never raised."""

    def __init__(self, now: Callable[[], float]) -> None:
        self._now = now
        self._average: float | None = None
        self._due = -math.inf
        self._lock = asyncio.Lock()

    async def average(self) -> float | None:
        # only the first request of the hour waits; the rest take what stands
        if self._now() < self._due or self._lock.locked():
            return self._average
        async with self._lock:
            try:
                self._average = await accounts.STORE.run(read_average, accounts.STORE)
            except Exception:
                log.exception("players' average unavailable")
                self._due = self._now() + RETRY_S
            else:
                self._due = self._now() + TTL_S
        return self._average
