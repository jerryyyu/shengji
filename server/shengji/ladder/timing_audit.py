"""Private review of repeated use of nearly the whole play clock.

Latency includes network and server delay. Slow clients and intentional
waiting can look alike. These flags must never impose a penalty.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from typing import Any

from .store import ActionRow
from .table import AUTO_NONE, AUTO_TIMEOUT

MIN_PLAYS = 20
CLOCK_PERCENT = 90
SHARE_PERCENT = 80
LIMIT = 10


@dataclass
class PlayClock:
    plays: int = 0
    late: int = 0
    missing: int = 0

    def record(self, action: ActionRow, deadline_ms: float) -> None:
        if action.kind != "play":
            return
        if action.auto == AUTO_TIMEOUT:
            self.plays += 1
            self.late += 1
            return
        if action.auto != AUTO_NONE:
            return
        elapsed = action.latency_ms
        if (not isinstance(elapsed, int) or not math.isfinite(deadline_ms)
                or not 0 <= elapsed < deadline_ms):
            self.missing += 1
            return
        self.plays += 1
        self.late += int(100 * elapsed >= CLOCK_PERCENT * deadline_ms)


class TimingAudit:
    def __init__(self) -> None:
        self.measured = self.incomplete = self.short = 0
        self.flags: Counter[str] = Counter()
        self.eligible: Counter[str] = Counter()

    def add(self, bot: str, clock: PlayClock) -> None:
        # Dropping just the missing plays could inflate the late share.
        if clock.missing:
            self.incomplete += 1
        elif clock.plays < MIN_PLAYS:
            self.short += 1
        else:
            self.measured += 1
            self.eligible[bot] += 1
            if 100 * clock.late >= SHARE_PERCENT * clock.plays:
                self.flags[bot] += 1

    def report(self) -> dict[str, Any]:
        top = sorted(self.flags, key=lambda bot: (-self.flags[bot], bot))[:LIMIT]
        return {"min_plays": MIN_PLAYS, "clock_percent": CLOCK_PERCENT, "share_percent": SHARE_PERCENT,
                "measured_seats": self.measured, "incomplete_seats": self.incomplete,
                "short_seats": self.short, "flagged_bots": len(self.flags),
                "review_only": [{"bot_id": bot, "flagged_seats": self.flags[bot],
                                 "measured_seats": self.eligible[bot]} for bot in top]}
