"""Shared drivers for the ladder table tests: a virtual clock that moves
only when every task is idle, a remote driver answering for the remote
seats, and builders for a table on a temporary store."""
from __future__ import annotations

import asyncio
import heapq
import random
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from shengji.ladder.house import Bot, RandomBot, house_bot
from shengji.ladder.store import ActionRow, LadderStore
from shengji.ladder.table import LadderError, LadderTable, Runtime, TableConfig
from shengji.ladder.view import LadderSeat

SECRET = bytes(range(32))
GAME_ID = "g_00112233445566aa"
FAST = TableConfig(start_level="Q")


# ------------------------------------------------------------- the clock
class VirtualClock:
    """Time moves only when every task is idle: ``drive`` jumps it to the
    earliest sleeper."""

    def __init__(self) -> None:
        self.t = 0.0
        self._sleepers: list[tuple[float, int, asyncio.Future[None]]] = []
        self._n = 0

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._n += 1
        heapq.heappush(self._sleepers, (self.t + max(0.0, seconds), self._n, fut))
        await fut

    def advance(self) -> bool:
        while self._sleepers and self._sleepers[0][2].done():
            heapq.heappop(self._sleepers)
        if not self._sleepers:
            return False
        self.t = max(self.t, self._sleepers[0][0])
        while self._sleepers and self._sleepers[0][0] <= self.t:
            fut = heapq.heappop(self._sleepers)[2]
            if not fut.done():
                fut.set_result(None)
        return True


async def settle() -> None:
    """Yield until no other callback is ready to run."""
    loop = asyncio.get_running_loop()
    for _ in range(100_000):
        await asyncio.sleep(0)
        if not loop._ready:
            return
    raise AssertionError("the loop never went idle")


async def drive(clock: VirtualClock, done: Callable[[], bool]) -> None:
    while True:
        await settle()
        if done():
            return
        if not clock.advance():
            raise AssertionError("nothing left to wake and not done")


async def inline_db[T](fn: Callable[[], T]) -> T:
    return fn()


# ------------------------------------------------------------- the seats
Policy = Callable[[int, Mapping[str, Any]], dict[str, Any] | None]


def seeded_policy(seat: int, view: Mapping[str, Any]) -> dict[str, Any] | None:
    """A remote bot whose every answer is a function of its view: it may
    declare its first option, buries and plays at random."""
    rng = random.Random(f"{seat}:{view['rev']}")
    decision = view["decision"]
    if decision["type"] == "declare":
        if decision["options"] and rng.random() < 0.3:
            return {"type": "declare", "cards": decision["options"][0]}
        return {"type": "pass"} if view["round"]["deal"]["final"] else None
    if decision["type"] == "bury":
        return {"type": "bury", "cards": rng.sample(view["round"]["hand"], 8)}
    return {"type": "play", "cards": rng.choice(decision["legal"]["actions"])}


class Remote:
    """One task answering for every remote seat, in seat order, once per
    seat and rev."""

    def __init__(self, table: LadderTable, policy: Policy = seeded_policy) -> None:
        self.table = table
        self.policy = policy
        self.seats = [s for s, info in enumerate(table.seats) if not info.house]
        self.asked: set[tuple[int, int]] = set()
        self.replies: list[tuple[int, dict[str, Any], dict[str, Any] | LadderError]] = []

    async def run(self) -> None:
        while self.table.status == "active":
            rev = self.table.rev
            for seat in self.seats if self.table.game.round is not None else ():
                view = self.table.view(seat)
                if view["decision"] is None or (seat, view["rev"]) in self.asked:
                    continue
                self.asked.add((seat, view["rev"]))
                action = self.policy(seat, view)
                if action is None:
                    continue
                try:
                    reply: dict[str, Any] | LadderError = await self.table.submit(seat, view["rev"], action)
                except LadderError as exc:
                    reply = exc
                self.replies.append((seat, action, reply))
            await self.table.wait_rev(rev, 1e9)


def _seats(remote: tuple[int, ...]) -> list[LadderSeat]:
    return [LadderSeat(bot_id=f"b_r{s}" if s in remote else "h_random", name=f"seat{s}" if s in remote else "Random",
                       house=s not in remote) for s in range(4)]


def _new(tmp: Path, *, remote: tuple[int, ...] = (), config: TableConfig = FAST,
         house: Mapping[int, Bot] | None = None, run_db: Any = inline_db,
         secret: bytes = SECRET) -> tuple[LadderTable, VirtualClock]:
    store = LadderStore(tmp / "ladder.db")
    store.ensure_house_bot(bot_id="h_random", name="Random", policy="random")
    for s in remote:
        store.create_bot(bot_id=f"b_r{s}", name=f"seat{s}", description="", reg_tag=f"{s:016x}",
                         key_hash=f"{s:064x}")
    row = store.create_game(game_id=GAME_ID, seed_secret=secret, config=config.__dict__,
                            seats=[seat.bot_id for seat in _seats(remote)], engine_digest="test")
    clock = VirtualClock()
    bots = house if house is not None else {s: RandomBot() for s in range(4) if s not in remote}
    table = LadderTable(row, _seats(remote), house=bots, runtime=Runtime(store, clock, run_db))
    return table, clock


async def _play_out(table: LadderTable, clock: VirtualClock, policy: Policy = seeded_policy,
                    until: Callable[[], bool] | None = None) -> Remote:
    remote = Remote(table, policy)
    driver = asyncio.ensure_future(remote.run())
    task = table.start()
    try:
        await drive(clock, lambda: task.done() or (until is not None and until()))
        if task.done() and not task.cancelled():
            task.result()
    finally:
        if until is not None:
            await table.stop()
        driver.cancel()
        crashed = await asyncio.gather(driver, return_exceptions=True)
    assert not isinstance(crashed[0], Exception), crashed
    return remote


def _log(table: LadderTable) -> list[ActionRow]:
    return [replace(r, at=0, latency_ms=None) for r in table._rt.store.actions(table.game_id)]


def _state(table: LadderTable) -> tuple[object, ...]:
    game = table.game
    return (table.rev, table.status, game.round_no, game.levels, tuple(game.games_won), game.game_over,
            [table.strikes(s) for s in range(4)], sorted(table.forfeited))


def _final_turn(table: LadderTable, seat: int) -> bool:
    if table.game.round is None or table.replaying:
        return False
    decision = table.view(seat)["decision"]
    return decision is not None and decision["type"] == "declare" and table.view(seat)["round"]["deal"]["final"]




def _resume(table: LadderTable) -> tuple[LadderTable, VirtualClock]:
    clock = VirtualClock()
    return LadderTable.resume(Runtime(table._rt.store, clock, inline_db), table.game_id, house_bot), clock
