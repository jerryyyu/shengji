"""The Collection's store counts, kept only as a day's totals.

What the Collection listed (``offer``) and each step of its buy button
(``store``) are never written as events: ``telemetry.receive`` adds each word
here once per socket and kind of item, and only a UTC day's totals reach the
disk, in ``ui-store-YYYYMMDD.jsonl``. They are written after the day ends and
when the server stops, never because something was counted, and always every
word, zeros included, so neither a file's write time nor its shape says when a
count was made. A total holds the word, the kind of item and the number: no
``sid``, ``ts``, ``who``, platform or version. What follows a tap on Buy
(``FEW_STEPS``) is ``"few"`` while the day's total for that word and item is
under ``FEW``, zero included, so a day's only buyer cannot be told from none.
A stop forgets the number behind a ``few``, so a day the server was restarted
in may count up to four too few per stop. A completed or waiting purchase
has no word, since the purchases table already holds the sales; which item and
its price are never sent. A server that is killed loses the day's counts.
Each write also runs the sink's retention pass, since a quiet server may write nothing else.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections import Counter
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from pathlib import Path

DAY = 86400.0
# What the Collection listed of what the viewer does not own: for sale to them,
# for sale once signed in with Apple or Google, coming, or (on the website) in the app.
OFFERS = frozenset({"priced", "sign_in", "soon", "get_app"})
# The buy button of an item on the stage: its price drawn, Sign in to buy
# drawn, Buy tapped, and a tap that ended with Apple's sheet dismissed or a refusal.
STORE_STEPS = frozenset({"price_shown", "sign_in_shown", "buy_tap", "cancelled", "failed"})
# Written as "few" below FEW a day.
FEW_STEPS = frozenset({"buy_tap", "cancelled", "failed"})
FEW = 5
STORE_ITEMS = frozenset({"companion", "table"})
# Each event, the field that holds its word, and the words.
WORDS = {"offer": ("what", OFFERS), "store": ("step", STORE_STEPS)}

log = logging.getLogger(__name__)
# UTC day -> how many sockets said each (event, word, item) and are not on disk yet.
_counts: dict[str, Counter[tuple[str, str, str]]] = {}


def _day(now: float) -> str:
    return datetime.fromtimestamp(now, tz=UTC).strftime("%Y%m%d")


def add(event: str, word: str, item: str) -> None:
    """Count one word toward today. Nothing is written here."""
    _counts.setdefault(_day(time.time()), Counter())[event, word, item] += 1


def _shown(word: str, n: int) -> int | str:
    return "few" if word in FEW_STEPS and n < FEW else n


def _write_day(sink: Path, day: str) -> None:
    """Rewrite the day's file whole, dated to the day's start; what an earlier stop wrote is added to."""
    sink.mkdir(parents=True, exist_ok=True)
    path = sink / f"ui-store-{day}.jsonl"
    total = Counter(_counts.get(day))
    if path.exists():
        for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()):
            if row["n"] != "few":
                total[row["e"], row[WORDS[row["e"]][0]], row["item"]] += row["n"]
    rows = [{"e": event, field: word, "item": item, "n": _shown(word, total[event, word, item])}
            for event, (field, words) in WORDS.items()
            for word in sorted(words) for item in sorted(STORE_ITEMS)]
    part = path.with_suffix(".part")
    part.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")
    start = datetime.strptime(day, "%Y%m%d").replace(tzinfo=UTC).timestamp()
    os.utime(part, (start, start))
    part.replace(path)
    _counts.pop(day, None)


def flush(sink: Path | None, retain: Callable[[Path], object], *, closing: bool = False) -> None:
    """Write each finished day, or with ``closing`` (the server stops) today
    too, whether or not anything was counted, then expire old files with
    ``retain``. With no sink, forget the counts."""
    if sink is None:
        _counts.clear()
        return
    now = time.time()
    days = {*_counts, _day(now if closing else now - DAY)}
    if not closing:
        days.discard(_day(now))
    for day in sorted(days):
        try:
            _write_day(sink, day)
        except Exception as exc:          # noqa: BLE001 - kept for the next flush
            log.warning("store totals were not written: %s", type(exc).__name__)
    retain(sink)


async def _daily(sink: Callable[[], Path | None], retain: Callable[[Path], object]) -> None:
    while True:
        await asyncio.sleep(DAY - time.time() % DAY + 1)
        flush(sink(), retain)


@contextlib.asynccontextmanager
async def running(sink: Callable[[], Path | None], retain: Callable[[Path], object]) -> AsyncIterator[None]:
    """While the server runs: a write just after each UTC day ends, and one at the stop."""
    daily = asyncio.create_task(_daily(sink, retain))
    try:
        yield
    finally:
        daily.cancel()
        flush(sink(), retain, closing=True)
