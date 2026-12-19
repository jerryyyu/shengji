"""One asyncio task runs a ladder match to A (``games_to_win``). Each deck
is reproducible from ``HMAC(seed_secret, "game_id:round_no")``.

Each card raises ``rev``. Until all remote seats forfeit, cards arrive every
``deal_card_s`` seconds. Any seat may declare during the deal. Afterward,
seats starting at 0 take turns passing or making a stronger declaration.
Each declaration resets the pass count. Four consecutive passes fix trump.

**Decisions** (each final-window turn, the burial, each play) give a remote
seat ``action_deadline_s``. A missed deadline is answered by
``actions.autoplay`` and costs a strike; ``illegal_per_decision`` illegal
attempts do the same. A seat with ``strikes_in_row`` strikes in a row or
``strikes_per_match`` in all is forfeited and autoplayed to the end. House
seats have no clock, and a house bot that gives no answer (its model
worker down or failing) is autoplayed for that decision, with no strike
(``AUTO_HOUSE``), as is an answer the table refused; a mid-deal declaration
it could not answer, or answered with a declaration it was not offered, is
logged as a ``house_fallback`` row. An offered declaration overtaken by
another seat's while the bot thought is a race, not a fallback: the seat
simply has not declared. Either is a substitution for the named house policy,
so a game holding one, live or replayed, ends unrated.

**The log is the truth.** An accepted decision is written to
``ladder_actions`` before it changes the round or is acknowledged. A game
found ``active`` at startup is rebuilt by running this same loop over its
log (no waits, the logged answers in place of asking anyone) and then goes
on live; a deadline open at the crash starts afresh. Cards dealt, trump and
round results follow from the seed and the log, so they are not logged.

A table is never registered in ``server.rooms``.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import os
import random
import secrets
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from functools import partial
from typing import Any, Literal, Protocol, cast

from ..engine import legal
from ..engine.declare_fast import declare_options
from ..engine.game import Game, RoundResult
from ..engine.legal import IllegalPlay
from ..engine.round import KITTY_SIZE, Round, actual_play_after
from .actions import Action, ActionType, BadAction, DecisionType, autoplay, decode
from .house import Bot, house_bot
from .dump import dump_unreconstructable
from .model_worker import HouseUnavailable
from .store import ActionRow, GameRow, LadderStore, RoundRow, StrikeRow
from .view import DEAL_CARDS, LadderSeat, Strikes, Unreconstructable, seat_view

log = logging.getLogger(__name__)

# ``ladder_actions.auto``: who chose the logged action
AUTO_NONE = 0  # the seat itself
AUTO_TIMEOUT = 1  # autoplay after a missed deadline, with a strike
AUTO_ILLEGAL = 2  # autoplay after too many illegal attempts, with a strike
AUTO_FORFEIT = 3  # autoplay for a forfeited seat, no strike
AUTO_HOUSE = 4  # autoplay for a house seat whose bot gave no answer, no strike
# a house seat's mid-deal declaration that its bot could not answer: a log
# row that changes nothing in the round but marks the game unrated
HOUSE_FALLBACK = "house_fallback"
STRIKE_KIND = {AUTO_TIMEOUT: "timeout", AUTO_ILLEGAL: "illegal_cap"}

DEAL_CARD_ENV = "SHENGJI_LADDER_DEAL_CARD_S"
Status = Literal["active", "finished", "paused", "failed"]


@dataclass(frozen=True)
class TableConfig:
    deal_card_s: float = 2.0
    action_deadline_s: float = 30.0
    strikes_in_row: int = 3
    strikes_per_match: int = 8
    illegal_per_decision: int = 5
    games_to_win: int = 1
    start_level: str = "2"
    round_pause_s: float = 2.0

    @classmethod
    def from_env(cls) -> TableConfig:
        raw = os.environ.get(DEAL_CARD_ENV)
        return cls(deal_card_s=float(raw)) if raw else cls()

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> TableConfig:
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})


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


class LadderError(Exception):
    """A refused submission: ``code`` and ``status`` follow the API's
    error table, ``extra`` adds fields such as ``attempts_left``."""

    def __init__(self, code: str, message: str, *, status: int, extra: Mapping[str, object] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.extra = dict(extra or {})


class ReplayError(RuntimeError):
    """The action log does not fit the game its seed rebuilds."""


def round_seed(secret: bytes, game_id: str, round_no: int) -> int:
    return int.from_bytes(hmac.new(secret, f"{game_id}:{round_no}".encode(), hashlib.sha256).digest(), "big")


def _trump(rnd: Round) -> str:
    return "NT" if rnd.trump_is_nt else str(rnd.trump_suit)


@dataclass
class _Open:
    """A decision a remote seat owes."""
    kind: DecisionType
    rev: int
    opened: float
    deadline: float
    illegal: int = 0


@dataclass
class _Answer:
    rev: int
    action: Action
    response: dict[str, Any]


class LadderTable:
    """A match's state and its task. Views read it at any time; every change
    goes through ``lock``, and every accepted decision through the log."""

    def __init__(self, row: GameRow, seats: Sequence[LadderSeat], *, house: Mapping[int, Bot],
                 runtime: Runtime, replay: Iterable[ActionRow] = ()) -> None:
        self.game_id = row.id
        self.engine = row.engine_digest
        self.seats = tuple(seats)
        self.config = TableConfig.from_json(row.config)
        self.status: Status = "active"
        self.rev = 0
        self.lock = asyncio.Lock()
        self.game = Game(rng=random.Random(0), start_level=self.config.start_level,
                         games_to_win=self.config.games_to_win)
        self._secret = row.seed_secret
        self._house = dict(house)
        self._rt = runtime
        self._replay = deque(replay)
        self._seq = 0
        self._changed = asyncio.Event()
        self._open: dict[int, _Open] = {}
        self._declare_rev = 0
        self._in_row = [0] * 4
        self._match = [0] * 4
        self._forfeit: set[int] = set()
        # house decisions not made by the house bot (logged, so replayed)
        self.house_fallbacks = 0
        # offered house declarations another seat's overtook while the bot
        # thought: no fallback, nothing logged
        self.declare_races = 0
        # logged rows that answered a decision (fallback marks answer none)
        self._answered = 0
        self._answers: dict[int, _Answer] = {}
        self._auto_rev: dict[int, int] = {}
        self._inflight: set[asyncio.Task[Any]] = set()
        self._task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------ make
    @classmethod
    def create(cls, runtime: Runtime, *, seats: Sequence[LadderSeat], house: Mapping[int, Bot],
               config: TableConfig, engine: str) -> LadderTable:
        """A new game row and its table (not started). Synchronous I/O."""
        row = runtime.store.create_game(game_id="g_" + secrets.token_hex(8), seed_secret=secrets.token_bytes(32),
                                        config=asdict(config), seats=[s.bot_id for s in seats],
                                        engine_digest=engine)
        return cls(row, seats, house=house, runtime=runtime)

    @classmethod
    def resume(cls, runtime: Runtime, game_id: str,
               make_house: Callable[[str], Bot] = house_bot) -> LadderTable:
        """The table of an ``active`` game, set to replay its whole log when
        started. Synchronous I/O."""
        store = runtime.store
        row = store.game(game_id)
        if row is None or row.status != "active":
            raise ValueError("not an active ladder game")
        if (not isinstance(row.config, dict) or not isinstance(row.seats, list) or len(row.seats) != 4
                or not all(isinstance(bot_id, str) for bot_id in row.seats)):
            raise ValueError("invalid ladder game payload")
        seats: list[LadderSeat] = []
        house: dict[int, Bot] = {}
        for seat, bot_id in enumerate(row.seats):
            bot = store.bot(bot_id)
            if bot is None:
                raise ValueError("a seat's bot is missing")
            seats.append(LadderSeat(bot_id=bot.id, name=bot.name, house=bot.kind == "house"))
            if bot.kind == "house":
                house[seat] = make_house(bot.house_policy or "random")
        return cls(row, seats, house=house, runtime=runtime, replay=store.actions(game_id))

    # ----------------------------------------------------- TableLike
    def deadline_ms(self, seat: int) -> int | None:
        pending = self._open.get(seat)
        if pending is None:
            return None
        return max(0, int((pending.deadline - self._rt.clock.now()) * 1000))

    def strikes(self, seat: int) -> Strikes:
        return Strikes(in_row=self._in_row[seat], match=self._match[seat],
                       limit_in_row=self.config.strikes_in_row)

    def remote_to_act(self, seat: int) -> bool:
        """The active list needs no hand, trick history or legal play list."""
        rnd = self.game.round
        if self.replaying or rnd is None or self.game.game_over or seat in self._forfeit:
            return False
        if rnd.phase == "deal":
            return bool(declare_options(rnd, seat))
        return seat in self._open

    def view(self, seat: int) -> dict[str, Any]:
        remote = not self.seats[seat].house
        timed = self._rnd.phase != "deal"
        can_act = seat not in self._forfeit and (not remote or not timed or seat in self._open)
        return seat_view(self, seat, can_act=can_act)

    async def remote_view(self, seat: int) -> dict[str, Any]:
        """Publish a timed turn only once its answer can be accepted.

        Applying the previous action wakes readers before the driver opens
        the next clock. Both events share a revision, so returning an empty
        decision in between would strand a reader polling past that revision.
        """
        while self.status == "active" and seat not in self._open and seat not in self._forfeit:
            rnd = self._rnd
            owner = rnd.banker if rnd.phase == "bury" else rnd.turn
            if rnd.phase not in ("declare", "bury", "play") or owner != seat or self.seats[seat].house:
                break
            await self._changed.wait()
        return self.view(seat)

    @property
    def forfeited(self) -> frozenset[int]:
        return frozenset(self._forfeit)

    @property
    def replaying(self) -> bool:
        return bool(self._replay)

    # -------------------------------------------------------- lifecycle
    def start(self) -> asyncio.Task[None]:
        assert self._task is None
        self._task = asyncio.get_running_loop().create_task(self.run(), name=f"ladder {self.game_id}")
        return self._task

    async def stop(self) -> None:
        """Pause: cancel the match task, let a commit already under way
        finish, and refuse everything after. The game stays ``active`` in
        the store, to be resumed."""
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        if self._inflight:
            await asyncio.gather(*self._inflight, return_exceptions=True)
        if self.status == "active":
            self.status = "paused"
        self._wake()

    async def run(self) -> None:
        try:
            while not self.game.game_over:
                await self._round()
            await self._finish()
        except asyncio.CancelledError:
            if self.status == "active":
                self.status = "paused"
            self._wake()
            raise
        except Exception as exc:
            self.status = "failed"
            self._wake()
            if isinstance(exc, ReplayError):
                await self._db(partial(self._rt.store.finish_game, self.game_id, status="void", rated=False,
                                       result={"refused": "restore_failed"}))
                log.exception("ladder game voided on replay game=%s", self.game_id)
            else:
                log.exception("ladder game failed game=%s", self.game_id)
            raise

    async def _finish(self) -> None:
        """Publish the result, only once every logged row was replayed: a
        row past the end means the log is not this game's."""
        if self._replay:
            raise ReplayError(f"log entry {self._replay[0].seq} follows the end of the game")
        result = {"games_won": list(self.game.games_won), "levels": list(self.game.levels),
                  "rounds": self.game.round_no,
                  "winner_team": self.game.result.winner_team if self.game.result else None,
                  "forfeited": sorted(self._forfeit), "house_fallbacks": self.house_fallbacks}
        # a substituted house decision leaves the named policy's result unrated
        await self._db(partial(self._rt.store.finish_game, self.game_id, status="finished", result=result,
                               rated=self.house_fallbacks == 0))
        self.status = "finished"
        self._bump()

    # ----------------------------------------------------------- waits
    def _bump(self) -> None:
        self.rev += 1
        self._wake()

    def _wake(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()

    async def _wait_change(self, timeout: float) -> None:
        """Until the table changes or ``timeout`` passes on the clock."""
        changed = asyncio.ensure_future(self._changed.wait())
        sleeper = asyncio.ensure_future(self._rt.clock.sleep(max(0.0, timeout)))
        try:
            await asyncio.wait({changed, sleeper}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            changed.cancel()
            sleeper.cancel()

    async def wait_rev(self, after: int, timeout: float) -> int:
        """The rev once it passes ``after`` or ``timeout`` runs out (the
        long-poll)."""
        if self.rev <= after and self.status == "active":
            await self._wait_change(timeout)
        return self.rev

    def _db[T](self, fn: Callable[[], T]) -> Awaitable[T]:
        return self._rt.db()(fn)

    # ----------------------------------------------------------- round
    @property
    def _rnd(self) -> Round:
        rnd = self.game.round
        assert rnd is not None
        return rnd

    async def _round(self) -> None:
        game = self.game
        async with self.lock:
            game.rng.seed(round_seed(self._secret, self.game_id, game.round_no + 1))
            rnd = game.start_round()
            self._bump()
            self._declare_rev = self.rev
        for _ in range(DEAL_CARDS):
            await self._gap(self.config.deal_card_s)
            async with self.lock:
                rnd.deal_next()
                if rnd.phase == "declare":
                    rnd.turn = 0
                self._bump()
            await self._house_declares()
        await self._final_window()
        async with self.lock:
            rnd.finalize_declare()
            self._bump()
        assert rnd.banker is not None
        await self._decide(rnd.banker, "bury")
        while rnd.phase == "play":
            assert rnd.turn is not None
            await self._decide(rnd.turn, "play")
        async with self.lock:
            result = game.finish_round()
            self._bump()
        await self._record_round(rnd, result)
        if not game.game_over:
            await self._gap(self.config.round_pause_s)

    async def _record_round(self, rnd: Round, result: RoundResult) -> None:
        assert rnd.banker is not None
        row = RoundRow(game_id=self.game_id, round_no=self.game.round_no, banker=rnd.banker,
                       banker_declared=rnd.first_round and rnd.declaration is not None, trump=_trump(rnd),
                       attacker_points=result.attacker_points, kitty_points=result.kitty_points,
                       winner_team=result.winner_team, level_change=result.level_change)
        await self._db(partial(self._rt.store.record_round, row))

    async def _gap(self, seconds: float) -> None:
        """A pause in the deal or between rounds; replay does not wait."""
        self._drain()
        if self._replay:
            return
        # With no remote left to act, yield for cancellation and other tables
        # but keep every card, declaration opportunity and revision in order.
        if self._forfeit and all(info.house or seat in self._forfeit for seat, info in enumerate(self.seats)):
            seconds = 0.0
        await self._rt.clock.sleep(seconds)

    async def _final_window(self) -> None:
        """Seat 0 is asked first; each answer passes the turn on in the
        same step (``_apply``), so no view shows a decision already made."""
        rnd = self._rnd
        while rnd.turn is not None:
            await self._decide(rnd.turn, "declare")

    async def _house_declares(self) -> None:
        """Ask each house seat holding a declaration, after a card. In replay
        the log already holds whatever they declared."""
        self._drain()
        if self._replay:
            return
        rnd = self._rnd
        for seat in sorted(self._house):
            if rnd.phase != "deal" or not rnd.declare_options(seat):
                continue
            view = self.view(seat)
            # the declarations the bot is sent: an answer outside them is the
            # bot's fault, one inside them that no longer stands is a race
            offered = [list(o) for o in (view["decision"] or {}).get("options", [])]
            try:
                cards = await self._house[seat].declare(view, self._house_rng(seat))
            except HouseUnavailable as exc:
                log.warning("ladder house bot unavailable game=%s seat=%d kind=declare", self.game_id, seat)
                self._record_miss(view, exc)
                await self._shield(self._locked_fallback(seat))
                continue
            if not cards:
                continue
            if list(cards) not in offered:
                log.warning("ladder house declaration not offered game=%s seat=%d", self.game_id, seat)
                await self._shield(self._locked_fallback(seat))
                continue
            try:
                await self._shield(self._locked_commit(seat, Action("declare", tuple(cards)), AUTO_NONE))
            except IllegalPlay:
                self.declare_races += 1
                log.info("ladder house declaration overtaken game=%s seat=%d", self.game_id, seat)

    # -------------------------------------------------------- decisions
    async def _decide(self, seat: int, kind: DecisionType) -> None:
        """One decision by ``seat``: from the log while it lasts, then from
        the house bot, autoplay for a forfeited seat, or the remote seat
        within its deadline."""
        before = self._answered
        self._drain()
        if self._answered > before:
            return
        if self._replay:
            raise ReplayError(f"log entry {self._replay[0].seq} does not answer seat {seat}'s {kind}")
        if seat in self._house:
            await self._house_decide(seat, kind)
        elif seat in self._forfeit:
            await self._shield(self._locked_auto(seat, kind, AUTO_FORFEIT))
        else:
            await self._remote(seat, kind)

    async def _house_decide(self, seat: int, kind: DecisionType) -> None:
        bot = self._house[seat]
        view, rng = self.view(seat), self._house_rng(seat)
        try:
            if kind == "declare":
                cards = await bot.declare(view, rng)
                action = Action("declare", tuple(cards)) if cards else Action("pass")
            elif kind == "bury":
                action = Action("bury", tuple(await bot.bury(view, rng)))
            else:
                action = Action("play", tuple(await bot.play(view, rng)))
        except HouseUnavailable as exc:
            log.warning("ladder house bot unavailable game=%s seat=%d kind=%s", self.game_id, seat, kind)
            self._record_miss(view, exc)
            await self._shield(self._locked_auto(seat, kind, AUTO_HOUSE))
            return
        try:
            await self._shield(self._locked_commit(seat, action, AUTO_NONE))
        except IllegalPlay:
            log.warning("ladder house move refused game=%s seat=%d kind=%s", self.game_id, seat, kind)
            # the bot's answer was not played: a substitution like any other
            await self._shield(self._locked_auto(seat, kind, AUTO_HOUSE))

    async def _remote(self, seat: int, kind: DecisionType) -> None:
        now = self._rt.clock.now()
        self._open[seat] = _Open(kind=kind, rev=self.rev, opened=now, deadline=now + self.config.action_deadline_s)
        self._wake()
        try:
            while (pending := self._open.get(seat)) is not None:
                left = pending.deadline - self._rt.clock.now()
                if left <= 0:
                    await self._shield(self._locked_auto(seat, kind, AUTO_TIMEOUT))
                    break
                await self._wait_change(left)
        finally:
            self._open.pop(seat, None)

    def _record_miss(self, view: Mapping[str, Any], exc: HouseUnavailable) -> None:
        """A view the bot could not rebuild a round from, with the truth
        beside it, when ``SHENGJI_LADDER_DUMP_DIR`` is set."""
        if exc.error == Unreconstructable.__name__:
            game = self.game
            dump_unreconstructable(view, self._rnd, round_no=game.round_no,
                                   round_seed=round_seed(self._secret, self.game_id, game.round_no))

    def _house_rng(self, seat: int) -> random.Random:
        digest = hmac.new(self._secret, f"house:{self.game_id}:{self.game.round_no}:{self.rev}:{seat}".encode(),
                          hashlib.sha256).digest()
        return random.Random(int.from_bytes(digest, "big"))

    # ----------------------------------------------------------- commit
    def _shield[T](self, coro: Awaitable[T]) -> Awaitable[T]:
        """Run a commit to its end even if its caller is cancelled, so a
        written log row is always applied; ``stop`` waits for it."""
        task: asyncio.Task[T] = asyncio.ensure_future(coro)
        self._inflight.add(task)
        task.add_done_callback(self._inflight.discard)
        return asyncio.shield(task)

    def _halt(self) -> None:
        if self.status == "active":
            self.status = "paused"
            log.warning("ladder game paused on a log write game=%s", self.game_id)
        if self._task is not None and not self._task.done() and self._task is not asyncio.current_task():
            self._task.cancel()
        self._wake()

    def _require_active(self) -> None:
        if self.status in ("paused", "failed"):
            raise LadderError("paused", "the table is paused", status=503)
        if self.status != "active" or self.game.game_over:
            raise LadderError("game_over", "the game is over", status=410)

    async def _locked_commit(self, seat: int, action: Action, auto: int, *,
                             latency_ms: int | None = None) -> dict[str, Any]:
        async with self.lock:
            self._require_active()
            return await self._commit(seat, action, auto, latency_ms=latency_ms)

    async def _locked_auto(self, seat: int, kind: DecisionType, auto: int) -> None:
        async with self.lock:
            self._require_active()
            if auto == AUTO_TIMEOUT and seat not in self._open:
                return
            await self._autoplay(seat, kind, auto)

    async def _autoplay(self, seat: int, kind: DecisionType, auto: int) -> None:
        await self._commit(seat, autoplay(self._rnd, seat, kind), auto)
        self._auto_rev[seat] = self.rev - 1

    async def _commit(self, seat: int, action: Action, auto: int, *,
                      latency_ms: int | None = None, req_rev: int | None = None) -> dict[str, Any]:
        """Check, write, then apply one decision; the caller holds ``lock``.
        Raises ``IllegalPlay`` with nothing written."""
        played = _check(self._rnd, seat, action)
        row = ActionRow(game_id=self.game_id, seq=self._seq, round_no=self.game.round_no, seat=seat, rev=self.rev,
                        kind=action.type, cards=action.cards,
                        played=played if played != action.cards else None, auto=auto, latency_ms=latency_ms,
                        req_rev=req_rev)
        # house seats are never struck: they have no clock
        kind = None if self.seats[seat].house else STRIKE_KIND.get(auto)
        hit = (StrikeRow(game_id=self.game_id, bot_id=self.seats[seat].bot_id, seat=seat, rev=self.rev, kind=kind)
               if kind is not None else None)
        try:
            await self._db(partial(self._rt.store.append_action, row, hit))
        except BaseException:
            # the row may or may not be written: this table can no longer
            # vouch for the log, so it stops and the game resumes from it
            self._halt()
            raise
        return self._apply(row)

    def _drain(self) -> None:
        """Apply every logged decision taken at the current rev."""
        while self._replay and self._replay[0].rev == self.rev:
            row = self._replay.popleft()
            if row.seq != self._seq or row.round_no != self.game.round_no:
                raise ReplayError(f"log entry {row.seq} is out of place")
            if row.kind == HOUSE_FALLBACK:
                self._apply_fallback(row)
                continue
            action = Action(cast(ActionType, row.kind), row.cards)
            try:
                played = _check(self._rnd, row.seat, action)
            except IllegalPlay as exc:
                raise ReplayError(f"log entry {row.seq} is illegal: {exc}") from exc
            if (row.played or row.cards) != played:
                raise ReplayError(f"log entry {row.seq} played other cards")
            response = self._apply(row)
            if row.auto in STRIKE_KIND:
                self._auto_rev[row.seat] = row.rev
            if row.req_rev is not None:
                self._answers[row.seat] = _Answer(row.req_rev, action, response)
        if self._replay and self._replay[0].rev < self.rev:
            raise ReplayError(f"log entry {self._replay[0].seq} was skipped")

    async def _locked_fallback(self, seat: int) -> None:
        """Log a house declaration its bot could not answer. It changes
        nothing at the table, so the rev stays."""
        async with self.lock:
            self._require_active()
            row = ActionRow(game_id=self.game_id, seq=self._seq, round_no=self.game.round_no, seat=seat,
                            rev=self.rev, kind=HOUSE_FALLBACK, cards=(), played=None, auto=AUTO_HOUSE,
                            latency_ms=None, req_rev=None)
            try:
                await self._db(partial(self._rt.store.append_action, row, None))
            except BaseException:
                self._halt()
                raise
            self._apply_fallback(row)

    def _apply_fallback(self, row: ActionRow) -> None:
        if not self.seats[row.seat].house or row.auto != AUTO_HOUSE:
            raise ReplayError(f"log entry {row.seq} marks a fallback for a seat that is not a house seat")
        self._seq += 1
        self.house_fallbacks += 1

    def _apply(self, row: ActionRow) -> dict[str, Any]:
        """Change the round by one logged decision; it was checked."""
        rnd = self._rnd
        seat = row.seat
        cards = list(row.cards)
        if row.kind in ("declare", "pass"):
            if row.kind == "declare":
                rnd.declare(seat, cards)
            else:
                rnd.pass_declare(seat)
            if rnd.phase == "declare":
                rnd.turn = _next_unpassed(rnd, seat)
        elif row.kind == "bury":
            rnd.bury(seat, cards)
        else:
            before = rnd.last_trick
            rnd.play(seat, cards)
            if sorted(actual_play_after(rnd, seat, before)) != sorted(row.played or row.cards):
                raise RuntimeError("the engine played other cards than were logged")
        self._seq += 1
        self._answered += 1
        # any house decision the table made itself is a substitution, whatever
        # its code says (a house seat is never timed or forfeited)
        self.house_fallbacks += self.seats[seat].house and row.auto != AUTO_NONE
        self._open.pop(seat, None)
        self._score(seat, row.auto)
        self._bump()
        if row.kind == "declare":
            self._declare_rev = self.rev
        played = list(row.played or row.cards)
        return {"ok": True, "rev": self.rev, "played": played, "downgraded": row.played is not None,
                "duplicate": False}

    def _score(self, seat: int, auto: int) -> None:
        if self.seats[seat].house:
            return
        if auto == AUTO_NONE:
            self._in_row[seat] = 0
        elif auto in STRIKE_KIND:
            self._in_row[seat] += 1
            self._match[seat] += 1
            if (self._in_row[seat] >= self.config.strikes_in_row
                    or self._match[seat] >= self.config.strikes_per_match):
                self._forfeit.add(seat)

    # ----------------------------------------------------------- submit
    async def submit(self, seat: int, rev: int, raw: object) -> dict[str, Any]:
        """A remote seat's action at ``rev``. Returns the acknowledgement once
        the action is in the log and applied; raises ``LadderError``.
        Resending an accepted ``(rev, action)`` returns its answer again."""
        try:
            action = decode(raw)
        except BadAction as exc:
            raise LadderError("bad_action", str(exc), status=400) from None
        if not 0 <= seat < 4 or self.seats[seat].house:
            raise LadderError("not_seated", "not a remote seat at this table", status=403)
        return await self._shield(self._submit(seat, rev, action))

    async def _submit(self, seat: int, rev: int, action: Action) -> dict[str, Any]:
        async with self.lock:
            last = self._answers.get(seat)
            if last is not None and last.rev == rev and last.action == action:
                return {**last.response, "duplicate": True}
            self._require_active()
            if self._replay:
                raise LadderError("paused", "the table is resuming", status=503)
            if seat in self._forfeit:
                raise LadderError("forfeited", "this seat was forfeited", status=409)
            rnd = self._rnd
            pending = self._open.get(seat)
            if pending is None and rnd.phase == "deal" and action.type == "pass":
                return {"ok": True, "rev": self.rev, "played": [], "downgraded": False, "duplicate": False}
            if self._auto_rev.get(seat) == rev:
                raise LadderError("stale_rev", "the deadline passed and the seat was autoplayed", status=409,
                                  extra={"rev": self.rev, "reason": "autoplayed"})
            if pending is None and not (rnd.phase == "deal" and action.type == "declare"):
                raise LadderError("not_your_turn", "no decision is pending for this seat", status=409)
            low = pending.rev if pending is not None else self._declare_rev
            if not low <= rev <= self.rev:
                raise LadderError("stale_rev", "the table has moved on", status=409, extra={"rev": self.rev})
            now = self._rt.clock.now()
            if pending is not None and now >= pending.deadline:
                # past the deadline the answer is the timeout's, whichever
                # reaches the lock first; the timer then finds it settled
                await self._autoplay(seat, pending.kind, AUTO_TIMEOUT)
                raise LadderError("stale_rev", "the deadline passed and the seat was autoplayed", status=409,
                                  extra={"rev": self.rev, "reason": "autoplayed"})
            latency = int((now - pending.opened) * 1000) if pending is not None else None
            try:
                response = await self._commit(seat, action, AUTO_NONE, latency_ms=latency, req_rev=rev)
            except IllegalPlay as exc:
                raise await self._illegal(seat, pending, exc) from None
            self._answers[seat] = _Answer(rev, action, response)
            return response

    async def _illegal(self, seat: int, pending: _Open | None, exc: IllegalPlay) -> LadderError:
        """Count an illegal attempt; the last one allowed autoplays with a
        strike. The caller holds ``lock``."""
        if pending is None:
            return LadderError("illegal_action", str(exc), status=422)
        pending.illegal += 1
        left = self.config.illegal_per_decision - pending.illegal
        if left > 0:
            return LadderError("illegal_action", str(exc), status=422, extra={"attempts_left": left})
        await self._autoplay(seat, pending.kind, AUTO_ILLEGAL)
        return LadderError("illegal_action", str(exc), status=422,
                           extra={"attempts_left": 0, "autoplayed": True, "rev": self.rev})


def _next_unpassed(rnd: Round, seat: int) -> int | None:
    """The next seat after ``seat`` still to answer in the final window;
    None once all four have passed."""
    return next(((seat + k) % 4 for k in range(1, 5) if (seat + k) % 4 not in rnd.passed), None)


def _check(rnd: Round, seat: int, action: Action) -> tuple[str, ...]:
    """The cards an action would put on the table, without changing the
    round; raises ``IllegalPlay`` as the engine would. A throw the engine
    downgrades returns the cards it forces."""
    if action.type in ("declare", "pass"):
        return _check_declare(rnd, seat, action)
    return _check_cards(rnd, seat, action)


def _check_declare(rnd: Round, seat: int, action: Action) -> tuple[str, ...]:
    """In the final window only the seat whose turn it is answers."""
    if rnd.phase == "declare" and rnd.turn != seat:
        raise IllegalPlay("Not your turn.")
    if action.type == "pass":
        if rnd.phase != "declare":
            raise IllegalPlay("Nothing to pass on.")
        return ()
    if rnd.phase not in ("deal", "declare"):
        raise IllegalPlay("Declarations are closed.")
    if list(action.cards) not in rnd.declare_options(seat):
        raise IllegalPlay("Not a valid (stronger) declaration.")
    return action.cards


def _check_cards(rnd: Round, seat: int, action: Action) -> tuple[str, ...]:
    cards = list(action.cards)
    if rnd.phase != action.type:
        raise IllegalPlay(f"Not in {action.type} phase.")
    if rnd.turn != seat:
        raise IllegalPlay("Not your turn.")
    hand = rnd.hands[seat]
    if action.type == "bury":
        if len(cards) != KITTY_SIZE:
            raise IllegalPlay(f"Bury exactly {KITTY_SIZE} cards.")
        legal.check_in_hand(hand, cards)
        return action.cards
    assert rnd.trick is not None and rnd.ordering is not None
    if not rnd.trick.plays:
        others = [rnd.hands[s] for s in range(4) if s != seat]
        forced, _ = legal.validate_lead(cards, hand, others, rnd.ordering)
        return tuple(forced)
    legal.validate_follow(cards, hand, rnd.trick.plays[0].cards, rnd.ordering)
    return action.cards
