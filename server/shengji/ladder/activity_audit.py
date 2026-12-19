"""Private activity summaries from existing anonymous ladder metadata.

A shared tag can be a NAT or the common unknown-address bucket. Equality
cannot reveal neighbouring networks. Report groups for review without
exporting the tags, enumerating every pair, or making ownership claims.
"""
from __future__ import annotations

import sqlite3
from collections import deque
from itertools import groupby
from typing import Any

from .store import DAY_SECONDS

LOOKBACK = 7
WINDOW = 60
BURST = 10
LIMIT = 10


def _registrations(conn: sqlite3.Connection, start: int) -> dict[str, Any]:
    # Include the previous minute so a burst straddling midnight survives.
    times = conn.execute(
        "SELECT created_at FROM ladder_bots WHERE kind = 'remote' AND created_at > ? AND created_at < ? "
        "ORDER BY created_at", (start - WINDOW, start + DAY_SECONDS))
    recent: deque[int] = deque()
    total = peak = 0
    end_second = None
    for (at,) in times:
        while recent and recent[0] <= at - WINDOW:
            recent.popleft()
        recent.append(at)
        if at >= start:
            total += 1
            if len(recent) > peak:
                peak = len(recent)
                end_second = at - start
    return {"registrations": total, "window_seconds": WINDOW, "peak": peak, "peak_end_second_utc": end_second,
            "threshold": BURST, "burst_review_only": peak >= BURST}


def _shared(conn: sqlite3.Connection, day: int) -> dict[str, Any]:
    # One row per network and bot, even if registration and requests overlap.
    rows = conn.execute("""
        SELECT tag, bot, MAX(observed) FROM (
          SELECT reg_tag AS tag, id AS bot, created_at / ? AS observed FROM ladder_bots
          WHERE kind = 'remote' AND reg_tag IS NOT NULL AND created_at >= ? AND created_at < ?
          UNION ALL
          SELECT m.ip_tag, m.bot_id, m.day FROM ladder_req_meta m
          JOIN ladder_bots b ON b.id = m.bot_id
          WHERE b.kind = 'remote' AND m.day BETWEEN ? AND ?
        ) GROUP BY tag, bot ORDER BY tag, MAX(observed) DESC, bot
    """, (DAY_SECONDS, (day - LOOKBACK + 1) * DAY_SECONDS, (day + 1) * DAY_SECONDS, day - LOOKBACK + 1, day))
    groups = 0
    largest: list[tuple[int, int, list[str]]] = []
    for _, members in groupby(rows, key=lambda row: row[0]):
        ids = []
        size = today = 0
        for _, bot, last in members:
            size += 1
            today += int(last == day)
            if size <= LIMIT:
                ids.append(bot)
        if size >= 2 and today:
            groups += 1
            largest.append((size, today, ids))
            largest.sort(reverse=True)
            del largest[LIMIT:]
    return {"days": LOOKBACK, "shared_groups": groups, "limit_per_list": LIMIT,
            "network_review_only": [{"bots": n, "seen_today": active, "sample_ids": ids}
                                    for n, active, ids in largest]}


def activity(conn: sqlite3.Connection, start: int) -> dict[str, Any]:
    return {**_registrations(conn, start), **_shared(conn, start // DAY_SECONDS)}
