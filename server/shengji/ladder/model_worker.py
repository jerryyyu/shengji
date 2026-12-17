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
  ``server.make_bot(SHENGJI_BOT)`` for R56 and ``server.make_relaxed_bot``
  over it for Standard. Each seat of each game gets its own bot, built with
  a seed from that seat's first decision, as a room seeds its bot.
- A decision the child cannot make (a bot that raises, a view that cannot
  be rebuilt, a Standard package that is missing) raises
  ``HouseUnavailable`` and the table autoplays it, with no strike. A child
  that dies or runs past ``timeout_s`` is killed; until ``backoff`` has
  passed every decision fails at once, then the next one spawns a new
  child. The backoff doubles with each failure in a row, up to
  ``backoff_max_s``.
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
from multiprocessing.connection import Connection
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import Any, Literal

from ..api import model_serving
from .view import view_to_round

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


class HouseUnavailable(RuntimeError):
    """The house bot gave no answer; the table autoplays the decision."""


class _Dead(Exception):
    """The child died, closed its pipe or ran past its time."""


# ------------------------------------------------------------- the child
def build_house_bot(policy: str, seed: int) -> Any:
    """The bot a room builds for ``policy``: the served bot for ``r56``, its
    relaxed wrap for ``standard``. A Standard whose package is missing would
    be the served bot under Standard's name, so it raises instead."""
    from ..api import server
    served = server.make_bot(os.environ.get("SHENGJI_BOT", "mc"), seed=seed)
    if policy == "r56":
        return served
    if policy == "standard":
        bot = server.make_relaxed_bot(served, seed)
        if bot is served:
            raise RuntimeError("the Standard package is unavailable")
        return bot
    raise ValueError(f"not a model policy: {policy}")


def _resolve(path: str) -> Callable[[str, int], Any]:
    module, _, name = path.partition(":")
    return getattr(importlib.import_module(module), name)


def _decide(bot: Any, kind: Kind, view: Mapping[str, Any], rng: random.Random) -> list[str] | None:
    seat = int(view["you"])
    rnd = view_to_round(view, rng)
    if kind == "declare":
        cards = bot.decide_declare(rnd, seat, final=rnd.phase == "declare")
        return list(cards) if cards else None
    if kind == "bury":
        return list(bot.decide_bury(rnd, seat))
    return list(bot.decide_play(rnd, seat))


def serve(conn: Connection, builder: str) -> None:
    """The child's loop: answer each request ``(seq, policy, game_id, seat,
    kind, view, seed)`` with ``(seq, "ok", cards)`` or ``(seq, "error",
    class name)``, until the pipe closes."""
    with contextlib.suppress(OSError):
        os.nice(NICE)
    build = _resolve(builder)
    bots: OrderedDict[tuple[str, int, str], Any] = OrderedDict()
    while True:
        try:
            seq, policy, game_id, seat, kind, view, seed = pickle.loads(conn.recv_bytes())
        except (EOFError, OSError):
            return
        try:
            key = (game_id, seat, policy)
            bot = bots.get(key)
            if bot is None:
                bot = bots[key] = build(policy, seed & 0x7FFFFFFF)
                while len(bots) > BOT_CACHE:
                    bots.popitem(last=False)
            bots.move_to_end(key)
            reply: tuple[Any, ...] = (seq, "ok", _decide(bot, kind, view, random.Random(seed)))
        except Exception as exc:  # noqa: BLE001 - the parent autoplays; the child serves on
            reply = (seq, "error", type(exc).__name__)
        try:
            conn.send_bytes(pickle.dumps(reply))
        except OSError:
            return


# ------------------------------------------------------------ the parent
def _roundtrip(proc: BaseProcess, conn: Connection, request: tuple[Any, ...], timeout: float) -> tuple[Any, ...]:
    """Send one request and wait for its reply, in a thread. A reply to an
    earlier request (one whose waiter gave up) is skipped. Pickled here,
    so a send that fails leaves no buffer export behind."""
    try:
        conn.send_bytes(pickle.dumps(request))
        deadline = time.monotonic() + timeout
        while True:
            if conn.poll(POLL_S):
                reply = pickle.loads(conn.recv_bytes())
                if reply[0] == request[0]:
                    return reply
                continue
            if not proc.is_alive():
                raise _Dead("exited")
            if time.monotonic() > deadline:
                raise _Dead("timeout")
    except (EOFError, OSError) as exc:
        raise _Dead(type(exc).__name__) from exc


async def _finish[T](work: asyncio.Future[T]) -> T:
    """``work``'s result; a cancellation waits for it to end first, so the
    pipe is never left with a request whose reply nobody reads."""
    cancelled: asyncio.CancelledError | None = None
    while not work.done():
        try:
            await asyncio.shield(work)
        except asyncio.CancelledError as exc:
            cancelled = exc
        except Exception:  # noqa: BLE001, S112 - read from ``work`` below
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

    def __init__(self, *, builder: str = DEFAULT_BUILDER, timeout_s: float = TIMEOUT_S,
                 backoff_s: float = BACKOFF_S, backoff_max_s: float = BACKOFF_MAX_S,
                 brake: Callable[[], bool] = model_serving.search_busy,
                 now: Callable[[], float] = time.monotonic) -> None:
        self.builder = builder
        self.timeout_s = timeout_s
        self.backoff_s = backoff_s
        self.backoff_max_s = backoff_max_s
        self._brake = brake
        self._now = now
        self._ctx = multiprocessing.get_context("spawn")
        self._proc: BaseProcess | None = None
        self._conn: Connection | None = None
        self._lock = asyncio.Lock()
        self._seq = 0
        self._backoff = backoff_s
        self._retry_at = -math.inf
        self.closed = False
        self.spawns = 0
        self.failures = 0

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    def health(self) -> dict[str, object]:
        pid = self.pid
        return {"alive": pid is not None, "spawns": self.spawns, "failures": self.failures,
                "rss_mb": rss_mb(pid) if pid is not None else None}

    async def decide(self, policy: str, kind: Kind, view: Mapping[str, Any], seed: int) -> list[str] | None:
        """The model bot's answer for ``view``'s seat, or ``HouseUnavailable``."""
        async with self._lock:
            while self._brake() and not self.closed:
                await asyncio.sleep(BRAKE_POLL_S)
            if self.closed:
                raise HouseUnavailable("the worker is closed")
            if self._proc is None:
                if self._now() < self._retry_at:
                    raise HouseUnavailable("the worker is restarting")
                self._spawn()
            proc, conn = self._proc, self._conn
            assert proc is not None and conn is not None
            self._seq += 1
            request = (self._seq, policy, view["game_id"], int(view["you"]), kind, dict(view), seed)
            work = asyncio.ensure_future(asyncio.to_thread(_roundtrip, proc, conn, request, self.timeout_s))
            try:
                _, status, payload = await _finish(work)
            except _Dead as exc:
                self._fail(str(exc))
                raise HouseUnavailable("the worker died") from exc
            self._backoff = self.backoff_s
            if status != "ok":
                log.warning("ladder house decision failed policy=%s kind=%s error=%s", policy, kind, payload)
                raise HouseUnavailable(f"the bot raised {payload}")
            return payload

    def _spawn(self) -> None:
        parent, child = self._ctx.Pipe()
        proc = self._ctx.Process(target=serve, args=(child, self.builder), name="ladder-model-worker", daemon=True)
        proc.start()
        child.close()
        self._proc, self._conn = proc, parent
        self.spawns += 1
        log.info("ladder model worker started pid=%d spawns=%d", proc.pid, self.spawns)

    def _fail(self, reason: str) -> None:
        self.failures += 1
        self._retry_at = self._now() + self._backoff
        log.warning("ladder model worker down reason=%s retry_in_s=%.1f", reason, self._backoff)
        self._backoff = min(self._backoff * 2, self.backoff_max_s)
        self._reap()

    def _reap(self) -> None:
        """Kill the child (by its own pid) and drop the handle."""
        proc, conn = self._proc, self._conn
        self._proc = self._conn = None
        if proc is not None:
            if proc.is_alive():
                proc.kill()
            proc.join(5)
        if conn is not None:
            conn.close()

    async def close(self) -> None:
        """Kill the child for good: a decision in flight fails at once, and
        every later one too."""
        self.closed = True
        proc = self._proc
        if proc is None:
            return
        if proc.is_alive():
            proc.kill()
        await asyncio.to_thread(proc.join, 5)
        if not self._lock.locked():
            self._reap()
