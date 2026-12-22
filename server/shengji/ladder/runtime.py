"""What a table and the matchmaker need from their surroundings: the store,
a clock and a way to run store calls off the event loop."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from .store import LadderStore


class Clock(Protocol):
    def now(self) -> float: ...

    async def sleep(self, seconds: float) -> None: ...


class LoopClock:
    """The event loop's monotonic clock."""

    def now(self) -> float:
        return asyncio.get_running_loop().time()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class DbRunner(Protocol):
    def __call__[T](self, fn: Callable[[], T], /) -> Awaitable[T]: ...


@dataclass(frozen=True)
class Runtime:
    """What a table needs from its surroundings. ``run_db`` runs one store
    call; by default on a worker thread (``LadderStore.run``)."""
    store: LadderStore
    clock: Clock
    run_db: DbRunner | None = None

    def db(self) -> DbRunner:
        return self.run_db if self.run_db is not None else self.store.run
