"""House R56 plays every rated round again, so a fit can tell luck from play.

Strong cards win rounds for anyone. For each rated round of a finished game,
``Replayer`` deals the same deck to the same banker at the same levels, lets
House R56 play all four seats and stores the result. A fit then compares
what a team scored with what those cards usually bring
(``ratings._without_luck``). No bot sees a deal twice, and games already
played gain as much as new ones.

**It comes last.** Replays decide in the house bots' own child process, which
is niced below everything else, and only while neither a house seat nor a
human room's bot wants an answer. While people have a room open, the job
rests after each decision as long as the decision took, so it uses at most
half the processor. A round cut short by a restart starts again from its
first card.

A replay repeats exactly: its random choices come from the game's secret
seed. A round the bot cannot finish twice is left alone until the next start,
and a fit does without it. ``SHENGJI_LADDER_REPLAYS`` turns the job on.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import sqlite3
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import astuple, dataclass
from functools import partial

from ..engine.game import Game
from ..engine.legal import IllegalPlay
from ..engine.round import Round
from . import exposure
from .model_worker import REPLAY_ID, HouseUnavailable, Kind, ModelWorker
from .runtime import Runtime
from .store import GameRow, LadderStore, RoundRow
from .table import round_seed
from .view import DEAL_CARDS, LadderSeat, Strikes, seat_view
from .watch import game_before

log = logging.getLogger(__name__)

POLICY = "r56"
# how long to wait when nothing is left to replay, or after a failure
IDLE_S = 60.0
# how often the job looks again while a game or a room wants the bot
YIELD_S = 0.25
TRIES = 2


@dataclass(frozen=True)
class Replay:
    """What came of a round's deal with House R56 in every seat."""
    game_id: str
    round_no: int
    banker: int
    winner_team: int
    level_change: int


def saved(conn: sqlite3.Connection) -> dict[tuple[str, int], Replay]:
    rows = conn.execute("SELECT game_id, round_no, banker, winner_team, level_change FROM ladder_replays")
    return {(r["game_id"], r["round_no"]): Replay(*r) for r in rows}


def save(replay: Replay, conn: sqlite3.Connection) -> None:
    conn.execute("INSERT OR IGNORE INTO ladder_replays(game_id, round_no, banker, winner_team, level_change) "
                 "VALUES (?, ?, ?, ?, ?)", astuple(replay))


def missing(skip: frozenset[tuple[str, int]], conn: sqlite3.Connection) -> tuple[str, list[int]] | None:
    """The first game with rated rounds not replayed yet, and those rounds."""
    done = {(r["game_id"], r["round_no"]) for r in conn.execute("SELECT game_id, round_no FROM ladder_replays")} | skip
    for gid, _seats, stop in exposure.rated_games(conn):
        rows = conn.execute("SELECT round_no FROM ladder_rounds WHERE game_id = ? AND (? IS NULL OR round_no < ?) "
                            "ORDER BY round_no", (gid, stop, stop))
        left = [int(r["round_no"]) for r in rows if (gid, r["round_no"]) not in done]
        if left:
            return gid, left
    return None


class _Replaced(Exception):
    """Another child answers now, with none of this attempt's bots."""


class _Table:
    """The least ``seat_view`` needs of a table: four House R56 seats and no clock."""
    rev = 0
    status = "active"
    engine = ""

    def __init__(self, game_id: str, game: Game) -> None:
        self.game_id = game_id
        self.game = game
        # the worker child that answered this attempt first, by ``spawns``
        self.child: int | None = None
        self.seats: Sequence[LadderSeat] = (LadderSeat(f"h_{POLICY}", "", house=True),) * 4

    def deadline_ms(self, seat: int) -> int | None:  # noqa: ARG002
        return None

    def strikes(self, seat: int) -> Strikes:  # noqa: ARG002
        return Strikes()


class Replayer:
    def __init__(self, runtime: Runtime, worker: ModelWorker) -> None:
        self.runtime = runtime
        self.store: LadderStore = runtime.store
        self.clock = runtime.clock
        self.worker = worker
        # whether people have a room open; the server, which knows, replaces it
        self.occupied: Callable[[], bool] = lambda: True
        self.done = 0
        self._attempts = 0
        self._failed: Counter[tuple[str, int]] = Counter()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._loop(), name="ladder replays")

    def cancel(self) -> None:
        """Before the worker closes, so a decision cut short is no failure."""
        if self._task is not None:
            self._task.cancel()

    async def stopped(self) -> None:
        """After the worker closes: a cancelled decision waits for its reply."""
        if self._task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    def health(self) -> dict[str, int]:
        return {"done": self.done, "failed": self._failed.total()}

    async def _loop(self) -> None:
        while True:
            try:
                if self.worker.offers(POLICY) and await self.next_game():
                    continue
            except Exception:
                log.exception("ladder replays failed")
            await self.clock.sleep(IDLE_S)

    async def next_game(self) -> bool:
        """Replay what is left of one game; False when nothing is, or when a
        round failed. A round whose child was replaced starts again."""
        db = self.runtime.db()
        skip = frozenset(key for key, tries in self._failed.items() if tries >= TRIES)
        found = await db(partial(self.store.using, partial(missing, skip)))
        if found is None:
            return False
        gid, numbers = found
        row, rounds = await db(partial(self.store.game, gid)), await db(partial(self.store.rounds, gid))
        assert row is not None
        for number in numbers:
            try:
                replay = await self.play(row, rounds, number=number)
            except _Replaced:
                log.info("ladder replay starts again after a new worker game=%s round=%d", gid, number)
                return True
            except (HouseUnavailable, IllegalPlay, ValueError) as exc:
                self._failed[gid, number] += 1
                log.warning("ladder replay failed game=%s round=%d error=%s", gid, number, type(exc).__name__)
                return False
            await db(partial(self.store.using, partial(save, replay), write=True))
            self.done += 1
        return True

    async def play(self, row: GameRow, rounds: list[RoundRow], *, number: int) -> Replay:
        """One attempt, with bots of its own: its id names it in the worker."""
        game = game_before(row, rounds, number)
        rnd = game.start_round()
        self._attempts += 1
        table = _Table(f"{REPLAY_ID}{row.id}:{number}:{self._attempts}", game)
        rng = random.Random(round_seed(row.seed_secret, f"{REPLAY_ID}{row.id}", number))
        await self._declare(table, rnd, rng)
        rnd.finalize_declare()
        assert rnd.banker is not None
        rnd.bury(rnd.banker, await self._cards("bury", table, rnd.banker, rng=rng))
        while rnd.phase == "play":
            assert rnd.turn is not None
            rnd.play(rnd.turn, await self._cards("play", table, rnd.turn, rng=rng))
        banker, result = rnd.banker, game.finish_round()
        return Replay(row.id, number, banker, result.winner_team, result.level_change)

    async def _declare(self, table: _Table, rnd: Round, rng: random.Random) -> None:
        """As at a ladder table: after each card but the last, every seat
        holding a declaration is asked, in seat order. Then seats take turns
        from seat 0 until all four have passed."""
        for _ in range(DEAL_CARDS - 1):
            rnd.deal_next()
            for seat in range(4):
                if rnd.declare_options(seat) and (cards := await self._ask("declare", table, seat, rng=rng)):
                    rnd.declare(seat, cards)
        rnd.deal_next()
        rnd.turn = 0
        while rnd.turn is not None:
            seat = rnd.turn
            cards = await self._ask("declare", table, seat, rng=rng)
            if cards:
                rnd.declare(seat, cards)
            else:
                rnd.pass_declare(seat)
            rnd.turn = next((s % 4 for s in range(seat + 1, seat + 5) if s % 4 not in rnd.passed), None)

    async def _cards(self, kind: Kind, table: _Table, seat: int, *, rng: random.Random) -> list[str]:
        cards = await self._ask(kind, table, seat, rng=rng)
        if not cards:
            raise HouseUnavailable("the bot chose no cards")
        return cards

    async def _ask(self, kind: Kind, table: _Table, seat: int, *, rng: random.Random) -> list[str] | None:
        while self.worker.wanted:
            await self.clock.sleep(YIELD_S)
        began = self.clock.now()
        cards = await self.worker.decide(POLICY, kind, seat_view(table, seat, can_act=False), seed=rng.getrandbits(63))
        # read before any other task runs, so it is the child that answered
        child = self.worker.spawns
        if table.child is None:
            table.child = child
        elif table.child != child:
            raise _Replaced
        if self.occupied():
            await self.clock.sleep(self.clock.now() - began)
        return cards
