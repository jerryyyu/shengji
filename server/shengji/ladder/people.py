"""Where the best people stand, for the bots' board: one average, on the same scale."""
from __future__ import annotations

import asyncio
import logging
import math
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing

from ..api import accounts
from ..api.ratings import PROVISIONAL_ROUNDS, WEEK_SECONDS, _player_rows, _shown

log = logging.getLogger(__name__)

TOP_PLAYERS = 5
# the average moves slowly, so one reading serves every visitor for this long
TTL_S = 3600.0
# and after a failed reading none tries again for this long
RETRY_S = 60.0


def read_average(store: accounts.Store) -> float | None:
    """The mean rating of the ``TOP_PLAYERS`` best players on the public
    all-time leaderboard whose "new" label is off, or None when it lists
    fewer. It opens the file read-only, so it never creates or migrates one."""
    with closing(sqlite3.connect(store.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5.0)) as conn:
        conn.row_factory = sqlite3.Row
        listed = _shown(_player_rows(conn, int(time.time()) - WEEK_SECONDS))
    best = [row["rating"] for row in listed if row["online_rounds"] >= PROVISIONAL_ROUNDS][:TOP_PLAYERS]
    return round(sum(best) / TOP_PLAYERS, 1) if len(best) == TOP_PLAYERS else None


class TopPlayers:
    """The average, read at most once an hour behind the requests: the board
    is whole without it, so none waits for a reading or hears that it failed."""

    def __init__(self, now: Callable[[], float]) -> None:
        self._now = now
        self._average: float | None = None
        self._due = -math.inf
        self.reading: asyncio.Task[None] | None = None

    def average(self) -> float | None:
        """The last average read, or None before the first. When it is due,
        this starts the one reading that later requests will see."""
        if self._now() >= self._due and (self.reading is None or self.reading.done()):
            self.reading = asyncio.create_task(self._read())
        return self._average

    async def _read(self) -> None:
        try:
            self._average = await accounts.STORE.run(read_average, accounts.STORE)
        except Exception:
            log.exception("players' average unavailable")
            self._due = self._now() + RETRY_S
        else:
            self._due = self._now() + TTL_S
