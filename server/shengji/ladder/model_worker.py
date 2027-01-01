"""The process the model house bots (Standard and R56) decide in.

A model decision takes up to seconds of CPU, and production has one vCPU
that human rooms need first. So these bots never run on the server's event
loop or in its process: they run in one child process, spawned on the first
model decision and niced to ``NICE``, so the kernel serves human rooms
first. Nothing builds a ``ModelWorker`` while the ladder is off, so no child
exists then.

- Decisions go one at a time over a pipe. Before each, the brake waits while
  a human model search holds or waits for the ``model_serving`` permit.
- The child sees what a remote bot sees: the seat view. It rebuilds a round
  from it with ``view_to_round`` (every unseen card dealt at random from the
  decision's seed) and asks a bot built the way a room builds its bots:
  ``server.make_bot(served_bot_name())`` for R56 and ``server.make_relaxed_bot``
  over it for Standard. Each seat of each game gets its own bot, built with
  a seed from that seat's first decision, as a room seeds its bot.
- Each seat is bound to its reference identity (``config.IDENTITIES``): a
  bot built under another name is refused (``refused``), and the matchmaker
  offers a model policy only while the bot this server serves is the
  reference's and the child has not refused it.
- A decision the child cannot make (a bot that raises, a view that cannot
  be rebuilt, a Standard package that is missing) raises
  ``HouseUnavailable`` and the table autoplays it, with no strike. A child
  that dies or runs past ``timeout_s`` is killed; until ``backoff`` has
  passed every decision fails at once, then the next one spawns a new
  child. The backoff doubles with each failure in a row, up to
  ``BACKOFF_MAX_S``.
- ``close`` kills the child (server shutdown). A decision in flight then
  ends at once.
"""
from __future__ import annotations

import asyncio
import contextlib
import importlib
import logging
import math
import multiprocessing
import os
import pickle
import random
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from multiprocessing.connection import Connection
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from ..api import model_serving
from ..engine.round import Round
from ..served_release import served_bot_name
from .config import IDENTITIES
from .view import Unreconstructable, view_to_round

log = logging.getLogger(__name__)

Kind = Literal["declare", "bury", "play"]

NICE = 19
DEFAULT_BUILDER = "shengji.ladder.model_worker:build_house_bot"
# a decision's longest wait for the child, including building its bot
TIMEOUT_S = 60.0
BACKOFF_S = 1.0
BACKOFF_MAX_S = 60.0
BRAKE_POLL_S = 0.05
# how often the waiting thread checks that the child still lives
POLL_S = 0.2
# bots kept in the child, least recently used dropped first
BOT_CACHE = 16
# a game id that starts so names one attempt at replaying a round (``replays``)
REPLAY_ID = "replay:"
# rebuilds tried, each from its own seed, before a decision fails: a late,
# tightly constrained view can miss every draw of one rebuild
REBUILDS = 8


class HouseUnavailable(RuntimeError):
    """The house bot gave no answer; the table autoplays the decision.
    ``error`` names the exception the bot raised, when it raised one."""

    def __init__(self, message: str, *, error: str | None = None) -> None:
        super().__init__(message)
        self.error = error


class _Dead(Exception):
    """The child died, closed its pipe or ran past its time."""


class _NotReference(Exception):
    """The built bot is not the seat's reference policy."""


class SeatBot(Protocol):
    """What a room's bot answers, on an engine round, for one seat."""

    def decide_declare(self, rnd: Round, seat: int, *, final: bool = False) -> list[str] | None: ...

    def decide_bury(self, rnd: Round, seat: int) -> list[str]: ...

    def decide_play(self, rnd: Round, seat: int) -> list[str]: ...


Request = tuple[int, str, str, int, Kind, dict[str, Any], int]
Reply = tuple[int, str, object]


# ------------------------------------------------------------- the child
def build_house_bot(policy: str, seed: int) -> SeatBot:
    """The bot a room builds for ``policy``: the served bot for ``r56``, its
    relaxed wrap for ``standard``. A Standard whose package is missing would
    be the served bot under Standard's name, so it raises instead. The
    server module is imported here, in the child: it imports the ladder."""
    server = importlib.import_module("shengji.api.server")
    served = server.make_bot(served_bot_name(), seed=seed)
    if policy == "r56":
        return served
    if policy == "standard":
        bot = server.make_relaxed_bot(served, seed)
        if bot is served:
            raise RuntimeError("the Standard package is unavailable")
        return bot
    raise ValueError(f"not a model policy: {policy}")


def _resolve(path: str) -> Callable[[str, int], SeatBot]:
    module, _, name = path.partition(":")
    return getattr(importlib.import_module(module), name)


def rebuild(view: Mapping[str, Any], seed: int) -> Round:
    """``view_to_round`` from ``seed``, then from each next seed, up to
    ``REBUILDS`` times."""
    for n in range(REBUILDS):
        try:
            return view_to_round(view, random.Random(seed + n))
        except Unreconstructable:
            if n == REBUILDS - 1:
                raise
    raise AssertionError("unreachable")


def decide_on_view(bot: SeatBot, kind: Kind, view: Mapping[str, Any], *, seed: int) -> list[str] | None:
    """``bot``'s answer for the view's seat on a round rebuilt from the view."""
    seat = int(view["you"])
    rnd = rebuild(view, seed)
    if kind == "declare":
        cards = bot.decide_declare(rnd, seat, final=rnd.phase == "declare")
        return list(cards) if cards else None
    if kind == "bury":
        return list(bot.decide_bury(rnd, seat))
    return list(bot.decide_play(rnd, seat))


class _Bots:
    """The child's bots, one per game, seat and policy, built on first use
    with the seed of that first decision; the least recently used go first.
    A replay's bots are kept apart, all of them until the next replay begins:
    live games cannot push them out, nor they a live game's."""

    def __init__(self, build: Callable[[str, int], SeatBot], identities: Mapping[str, str]) -> None:
        self.build = build
        self.identities = identities
        self.bots: OrderedDict[tuple[str, int, str], SeatBot] = OrderedDict()
        self.replay: OrderedDict[tuple[str, int, str], SeatBot] = OrderedDict()

    def get(self, game_id: str, seat: int, policy: str, *, seed: int) -> SeatBot:
        key = (game_id, seat, policy)
        bots = self.replay if game_id.startswith(REPLAY_ID) else self.bots
        if bots is self.replay and any(k[0] != game_id for k in bots):
            bots.clear()
        bot = bots.get(key)
        if bot is None:
            bot = self.build(policy, seed & 0x7FFFFFFF)
            if getattr(bot, "policy_name", None) != self.identities.get(policy):
                raise _NotReference(policy)
            bots[key] = bot
            while len(bots) > BOT_CACHE:
                bots.popitem(last=False)
        bots.move_to_end(key)
        return bot

    def answer(self, request: Request) -> Reply:
        seq, policy, game_id, seat, kind, view, seed = request
        try:
            bot = self.get(game_id, seat, policy, seed=seed)
            return seq, "ok", decide_on_view(bot, kind, view, seed=seed)
        except _NotReference:
            return seq, "identity", policy
        except Exception as exc:  # noqa: BLE001 - the parent autoplays; the child serves on
            return seq, "error", type(exc).__name__


def serve(conn: Connection, builder: str, identities: Mapping[str, str]) -> None:
    """The child's loop: answer each request ``(seq, policy, game_id, seat,
    kind, view, seed)`` with ``(seq, "ok", cards)`` or ``(seq, "error",
    class name)``, until the pipe closes."""
    with contextlib.suppress(OSError):
        os.nice(NICE)
    bots = _Bots(_resolve(builder), identities)
    while True:
        try:
            request: Request = pickle.loads(conn.recv_bytes())
            conn.send_bytes(pickle.dumps(bots.answer(request)))
        except (EOFError, OSError):
            return


# ------------------------------------------------------------ the parent
@dataclass(frozen=True)
class _Child:
    proc: BaseProcess
    conn: Connection

    def ask(self, request: Request, timeout: float) -> Reply:
        """Send one request and wait for its reply, in a thread. A reply to
        an earlier request (one whose waiter gave up) is skipped. Pickled
        here, so a send that fails leaves no buffer export behind."""
        try:
            self.conn.send_bytes(pickle.dumps(request))
            deadline = time.monotonic() + timeout
            while True:
                reply = self._next(deadline)
                if reply[0] == request[0]:
                    return reply
        except (EOFError, OSError) as exc:
            raise _Dead(type(exc).__name__) from exc

    def _next(self, deadline: float) -> Reply:
        while not self.conn.poll(POLL_S):
            if not self.proc.is_alive():
                raise _Dead("exited")
            if time.monotonic() > deadline:
                raise _Dead("timeout")
        return pickle.loads(self.conn.recv_bytes())

    def kill(self) -> None:
        """Kill the child by its own pid and wait for it."""
        if self.proc.is_alive():
            self.proc.kill()
        self.proc.join(5)


async def _finish[T](work: asyncio.Future[T]) -> T:
    """``work``'s result; a cancellation waits for it to end first, so the
    pipe is never left with a request whose reply nobody reads."""
    cancelled: asyncio.CancelledError | None = None
    while not work.done():
        try:
            await asyncio.shield(work)
        except asyncio.CancelledError as exc:
            cancelled = exc
        except Exception:  # noqa: BLE001 - read from ``work`` below
            break
    if cancelled is not None:
        if not work.cancelled():
            work.exception()
        raise cancelled
    return work.result()


def rss_mb(pid: int) -> float | None:
    """A process's resident memory in MiB, where ``/proc`` tells it."""
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except (OSError, ValueError, IndexError):
        return None
    return None


class ModelWorker:
    """The server's handle on the child. ``decide`` spawns it when needed."""

    def __init__(self, *, builder: str = DEFAULT_BUILDER, identities: Mapping[str, str] = IDENTITIES,
                 timeout_s: float = TIMEOUT_S, backoff_s: float = BACKOFF_S) -> None:
        self.builder = builder
        self.identities = dict(identities)
        # model policies the child built under another identity: never offered again
        self.refused: set[str] = set()
        self.timeout_s = timeout_s
        self.backoff_s = backoff_s
        self._ctx = multiprocessing.get_context("spawn")
        self._child: _Child | None = None
        self._lock = asyncio.Lock()
        self._seq = 0
        self._backoff = backoff_s
        self._retry_at = -math.inf
        self.closed = False
        self._shutdown: asyncio.Task[None] | None = None
        self.spawns = 0
        self.failures = 0
        self.answered = 0
        self.unavailable = 0

    def offers(self, policy: str) -> bool:
        """Whether a model policy may be seated: the server's served bot is
        its reference's and the child has not refused it."""
        return (policy in self.identities and policy not in self.refused
                and served_bot_name() == self.identities["r56"])

    @property
    def wanted(self) -> bool:
        """Whether a decision is running or waiting here, or a human room's
        search is: background work holds off."""
        return self._lock.locked() or model_serving.search_busy()

    @property
    def pid(self) -> int | None:
        return self._child.proc.pid if self._child is not None else None

    def health(self) -> dict[str, object]:
        pid = self.pid
        return {"alive": self._child is not None and self._child.proc.is_alive(), "spawns": self.spawns,
                "failures": self.failures, "refused": sorted(self.refused),
                "answered": self.answered, "unavailable": self.unavailable,
                "rss_mb": rss_mb(pid) if pid is not None else None}

    async def decide(self, policy: str, kind: Kind, view: Mapping[str, Any], *, seed: int) -> list[str] | None:
        """The model bot's answer for ``view``'s seat, or ``HouseUnavailable``.
        Counted apart: decisions the bot answered and ones it did not."""
        try:
            cards = await self._decide(policy, kind, view, seed=seed)
        except HouseUnavailable:
            self.unavailable += 1
            raise
        self.answered += 1
        return cards

    async def _decide(self, policy: str, kind: Kind, view: Mapping[str, Any], *, seed: int) -> list[str] | None:
        async with self._lock:
            while model_serving.search_busy() and not self.closed:
                await asyncio.sleep(BRAKE_POLL_S)
            child = self._ready()
            self._seq += 1
            request: Request = (self._seq, policy, view["game_id"], int(view["you"]), kind, dict(view), seed)
            work = asyncio.ensure_future(asyncio.to_thread(child.ask, request, self.timeout_s))
            try:
                _, status, payload = await _finish(work)
            except _Dead as exc:
                await self._fail(str(exc))
                raise HouseUnavailable("the worker died") from exc
            except asyncio.CancelledError:
                # cancelled, the request still ran to its end: a child that
                # died meanwhile (``close``, a crash) is dropped all the same
                if not work.cancelled() and isinstance(work.exception(), _Dead):
                    await self._fail("died while the decision was cancelled")
                raise
            self._backoff = self.backoff_s
            if status == "identity":
                self.refused.add(policy)
                log.error("ladder house policy refused: not its reference identity policy=%s", policy)
                raise HouseUnavailable(f"{policy} is not its reference identity")
            if status != "ok":
                log.warning("ladder house decision failed policy=%s kind=%s error=%s", policy, kind, payload)
                raise HouseUnavailable(f"the bot raised {payload}", error=str(payload))
            return cast("list[str] | None", payload)

    def _ready(self) -> _Child:
        """The live child, spawned now if there is none and no backoff runs."""
        if self.closed:
            raise HouseUnavailable("the worker is closed")
        if self._child is None:
            if time.monotonic() < self._retry_at:
                raise HouseUnavailable("the worker is restarting")
            self._spawn()
        assert self._child is not None
        return self._child

    def _spawn(self) -> None:
        parent, child = self._ctx.Pipe()
        proc = self._ctx.Process(target=serve, args=(child, self.builder, self.identities), name="ladder-model-worker", daemon=True)
        proc.start()
        child.close()
        self._child = _Child(proc, parent)
        self.spawns += 1
        log.info("ladder model worker started pid=%d spawns=%d", proc.pid, self.spawns)

    async def _fail(self, reason: str) -> None:
        """The decision holds the lock until the failed child is reaped."""
        if self.closed:
            return  # shutdown owns the child and its pipe
        self.failures += 1
        self._retry_at = time.monotonic() + self._backoff
        log.warning("ladder model worker down reason=%s retry_in_s=%.1f", reason, self._backoff)
        self._backoff = min(self._backoff * 2, BACKOFF_MAX_S)
        child, self._child = self._child, None
        if child is not None:
            try:
                await _finish(asyncio.create_task(asyncio.to_thread(child.kill)))
            finally:
                child.conn.close()

    async def close(self) -> None:
        """Interrupt any decision and share cleanup across shutdown callers."""
        if self._shutdown is None:
            self.closed = True
            self._shutdown = asyncio.create_task(self._stop())
        await _finish(self._shutdown)

    async def _stop(self) -> None:
        # Kill before taking the lock to interrupt a blocked read. Wait for
        # the reader (or a previous failure's cleanup) before closing the pipe.
        child, self._child = self._child, None
        if child is not None:
            await asyncio.to_thread(child.kill)
        async with self._lock:
            if child is not None:
                child.conn.close()
