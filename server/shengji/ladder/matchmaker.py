"""The ladder's queue and the tables it forms.

The queue lives in memory and is rebuilt at startup from the bots whose
``want_games`` is set. A queued bot stays queued while it plays: when its
match ends it is seated again at the next tick, until it leaves the queue.

Every ``tick`` (``tick_s``) seats the queued remote bots that sent a request
within ``seen_window_s`` and are not already at a table, at most
``max_tables`` matches in all:

- bots are taken in waiting order (``waiting``): those that have not played
  yet first, then by how long they have waited. Each joins the emptiest
  forming table that holds no bot sharing a network with it, and opens a
  table when there is none. While tables are free one holds at most
  ``MEET_SEATS`` remote bots, so a house bot still ties it to the anchors;
- a bot that would sit with house bots only waits up to ``MEET_WAIT_S`` after
  its last game while a bot it could meet is playing (``_waits``). A bot that
  has not played yet never waits;
- bots whose last game was the same one end it together, so they would meet
  for ever: for that same while they look for someone else first, if anyone
  else is there (``_just_met``);
- two bots share a network when any of their owner tags match: the /24 (/48)
  they registered from, or one they sent a request from within the last
  ``REQ_META_DAYS`` days (stored and seen live; both expire on that window,
  and the stored rows are pruned hourly). Registration is anonymous, so
  this is what keeps one owner's bots from partnering or feeding each
  other in a rated game. One declared owner's bots may (``Entry.shares``);
- two bots that share a network may meet in an exhibition: as opponents,
  never partners, in a game stored as never rated. Each must have
  ``EXHIBITION_ROUNDS`` counted rounds, the partners a rank needs and a
  counted round since its last exhibition, so exhibitions take at most
  every second game;
- each table's remote bots take random seats, so partners are random too;
  the empty seats go to house bots;
- a bot sits at one table at a time.

``plan`` is synchronous, with no ``await`` between choosing a bot and
reserving it, so a tick and a burst of requests can never seat one bot
twice. The game row is then written ``pending``, which startup never
resumes (it voids them). Admission holds ``gate``, a ladder-only
``asyncio.Lock``, from its check to its publication: the plan must still
hold (``refusal``: not paused, every bot still queued, no two bots now
sharing a network), the row is made ``active`` (off the loop, like every
store call), and the table is published to ``TABLES`` and started. Pause,
resume, join, leave and every new network tag take the same gate, so each
falls wholly before or after an admission. An activation that raises is
settled by reading the row back: active starts the table once, pending
voids it. When even the read fails, the plan stays reserved
(``_unsettled``) and each later tick reads again before planning, so a bot
is never released while it may hold a durable seat.

Joins and leaves of one bot run one at a time, each in a task a cancelled
request cannot stop, writing the store before the queue; a write that
fails changes neither, after the store is read back in case it committed.

House seats are drawn from ``SHENGJI_LADDER_HOUSE``. Standard and R56
decide in one ``ModelWorker`` child, spawned on their first decision, and at
most ``max_model_tables`` running tables hold such a seat, and all their house
seats are models: beating Heuristic says little. A table past the cap gets
the configured policies without a model, or Random. A bot that still needs
partners may get either kind, since one kind may be a single partner, too few
to rank; the others leave it a model table under the cap (``_model_places``).

The same loop refits the ratings (``ratings.refit``) hourly, or sooner
once ``FIT_AFTER_GAMES`` matches have finished, off the loop like every
store call; with the ladder off no loop runs, so no fit does either.

An operator pause stops all tables. Unless paused, at startup every game the
store holds as ``active`` is resumed from its log (``LadderTable.resume``),
and at shutdown each running table stops without ending, to be resumed by
the next process; the model worker is killed. Tables are held in ``ladder.TABLES``, never in
``server.rooms``.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import itertools
import logging
import math
import random
import secrets
import time
from collections import Counter, OrderedDict
from collections.abc import Callable, Coroutine
from dataclasses import asdict
from functools import partial
from pathlib import Path
from typing import Any

from . import TABLES, ratings
from .config import MODEL_POLICIES, LadderSettings
from .house import HOUSE_POLICIES, NAMES, Bot, house_bot
from .model_worker import ModelWorker
from .seating import Entry, Plan
from .store import DAY_SECONDS, GameRow, GameSpec
from .store import Bot as BotRow
from .table import LadderTable, Runtime, TableConfig
from .view import LadderSeat

log = logging.getLogger(__name__)

# ended tables kept so a bot can still read the final view
RECENT_TABLES = 64
# how often stored request tags past their window are deleted
PRUNE_EVERY_S = 3600.0
# remote bots at one table while other tables are free
MEET_SEATS = 3
# how long after its last game a bot waits for another bot to meet: longer
# than the gap between two games, and short beside a game of many minutes
MEET_WAIT_S = 90.0
# the source files whose bytes decide what a seat sees and may do
_ENGINE_FILES = ("engine/cards.py", "engine/combos.py", "engine/legal.py", "engine/round.py", "engine/game.py",
                 "harvest/legal.py", "api/table_view.py", "ladder/view.py", "ladder/actions.py",
                 "ladder/table.py")


def engine_digest() -> str:
    """SHA-256 (16 hex) over the rule and view sources, in a fixed order:
    two servers with one digest play and show the game identically."""
    root = Path(__file__).resolve().parents[1]
    h = hashlib.sha256()
    for name in _ENGINE_FILES:
        h.update(name.encode() + b"\0" + (root / name).read_bytes() + b"\0")
    return h.hexdigest()[:16]


def table_config(s: LadderSettings) -> TableConfig:
    """The match configuration new tables get."""
    return TableConfig(deal_card_s=s.deal_card_s, action_deadline_s=s.action_deadline_s,
                       strikes_in_row=s.strikes_in_row, strikes_per_match=s.strikes_per_match,
                       illegal_per_decision=s.illegal_per_decision)


def house_id(policy: str) -> str:
    return f"h_{policy}"


class QueuePaused(Exception):
    """Admission closed while the join was waiting for its turn."""


class NetworkFull(Exception):
    """A queue slot is unavailable on one of the bot's networks."""


NETWORK_SLOTS = 3


class Matchmaker:
    def __init__(self, settings: LadderSettings, runtime: Runtime, *, engine: str,
                 now: Callable[[], float] = time.time, rng: random.Random | None = None) -> None:
        self.settings = settings
        self.runtime = runtime
        self.store = runtime.store
        self.clock = runtime.clock
        self.engine = engine
        self.now = now
        self.rng = rng if rng is not None else random.SystemRandom()
        self.queue: dict[str, Entry] = {}
        self.tables = TABLES
        self.recent: OrderedDict[str, LadderTable] = OrderedDict()
        self.paused = False
        self._stopping = False
        self._reserved: set[str] = set()
        self._failed: dict[str, LadderTable] = {}
        self._forming = 0
        self._task: asyncio.Task[None] | None = None
        self._house_names: dict[str, str] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.gate = asyncio.Lock()
        self._unsettled: dict[str, tuple[Plan, GameRow]] = {}
        self._transitions: set[asyncio.Task[Any]] = set()
        self._pruned = -math.inf
        self._fitted = -math.inf
        self._finished_since_fit = 0
        # house fallbacks of the tables this process ran that have ended
        self._ended_fallbacks = 0
        # built here but spawned only by a model seat's first decision
        self.worker = ModelWorker()

    # -------------------------------------------------------- lifecycle
    async def start(self) -> None:
        """House rows, the queue from the store, every active game resumed,
        then the tick loop."""
        db = self.runtime.db()
        for policy in self.settings.house:
            if policy in MODEL_POLICIES and not self.worker.offers(policy):
                log.error("ladder house policy not offered: SHENGJI_BOT is not its reference policy=%s", policy)
        # Tables above the model cap use Random even in a model-only pool.
        # Persist its identity without adding it to the configured draw.
        for policy in self.seated_policies():
            row = await db(partial(self.store.ensure_house_bot, bot_id=house_id(policy), name=NAMES[policy],
                                   policy=policy))
            self._house_names[policy] = row.name
        await self._prune()
        voided = await db(self.store.void_pending)
        if voided:
            log.info("ladder pending games voided at startup n=%d", voided)
        for bot in await db(self.store.queued_bots):
            reg, req = await db(partial(self.store.owner_tag_days, bot.id))
            played, since = await db(partial(self.store.last_played, bot.id))
            entry = Entry(bot.id, bot.name, seen=float(bot.last_seen_at or 0), reg_tag=reg, req_tags=req,
                          played=played, since=since)
            if self._live(entry) and self._full(entry):
                await self._set_want(bot.id, want=False)
            else:
                self.queue[bot.id] = entry
        self.paused = await db(self.store.paused)
        if not self.paused:
            for table in await self._restore():
                self._launch(table)
        self._task = asyncio.get_running_loop().create_task(self._loop(), name="ladder matchmaker")

    async def _restore(self) -> list[LadderTable]:
        """Prepare every replay before publishing any after an operator pause."""
        db = self.runtime.db()
        tables = []
        for game_id in await db(self.store.active_game_ids):
            # An uncertain admission still owns its seats and publishes via _settle.
            if game_id in self._unsettled or game_id in self.tables:
                continue
            try:
                tables.append(await db(partial(LadderTable.resume, self.runtime, game_id, self._house_bot)))
            except (ValueError, KeyError):
                # A storage error must still abort resume before publishing any tables.
                await db(partial(self.store.finish_game, game_id, status="void", rated=False,
                                 result={"refused": "restore_failed"}))
                log.exception("ladder game voided on restore game=%s", game_id)
        return tables

    async def stop(self) -> None:
        """Stop ticking, pause every running table (their games stay
        ``active`` for the next process to resume) and kill the model
        worker."""
        self._stopping = True
        if self._transitions:
            await asyncio.gather(*self._transitions, return_exceptions=True)
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        # each stop cancels its match task before the worker dies, so a
        # model decision in flight ends cancelled, not autoplayed
        stops = [asyncio.ensure_future(t.stop()) for t in self.tables.values()]
        await asyncio.sleep(0)
        await self.worker.close()
        await asyncio.gather(*stops, return_exceptions=True)
        self.tables.clear()

    def _house_bot(self, policy: str) -> Bot:
        return house_bot(policy, self.worker)

    async def _loop(self) -> None:
        while True:
            await self.clock.sleep(self.settings.tick_s)
            try:
                if self.now() - self._pruned >= PRUNE_EVERY_S:
                    await self._prune()
                if (self.now() - self._fitted >= ratings.FIT_EVERY_S
                        or self._finished_since_fit >= ratings.FIT_AFTER_GAMES):
                    await self._refit()
                await self.tick()
            except Exception:
                log.exception("ladder tick failed")

    def _today(self) -> int:
        return int(self.now()) // DAY_SECONDS

    async def _prune(self) -> None:
        """Delete stored request tags past their window and forget the live
        ones on the same policy; registration tags stay."""
        self._pruned = self.now()
        await self.runtime.db()(self.store.prune_req_meta)
        for entry in self.queue.values():
            entry.expire(self._today())

    async def _refit(self) -> None:
        """Refit the ratings on the store's thread; marked done first, so a
        failing fit is retried on the next period, not every tick."""
        self._fitted, self._finished_since_fit = self.now(), 0
        fit_id = await self.runtime.db()(partial(ratings.refit, self.store))
        if fit_id is not None:
            log.info("ladder ratings refit fit=%d", fit_id)

    # ------------------------------------------------------------ queue
    def _lock(self, bot_id: str) -> asyncio.Lock:
        return self._locks.setdefault(bot_id, asyncio.Lock())

    async def _shielded[T](self, coro: Coroutine[Any, Any, T]) -> T:
        """Run a queue transition to its end even if the request awaiting
        it is cancelled."""
        task = asyncio.ensure_future(coro)
        self._transitions.add(task)
        task.add_done_callback(self._transitions.discard)
        return await asyncio.shield(task)

    async def join(self, bot: BotRow) -> None:
        """Queue the bot: the store's ``want_games`` first, then the queue."""
        await self._shielded(self._join(bot))

    async def leave(self, bot_id: str) -> None:
        """Unqueue the bot: the store first, then the queue. A game it is
        playing goes on; a table still forming for it is refused at
        admission."""
        await self._shielded(self._leave(bot_id))

    def _live(self, entry: Entry) -> bool:
        return self.now() - entry.seen <= self.settings.seen_window_s

    def _full(self, candidate: Entry) -> bool:
        """Count a live queue member once per network, including seated bots. Research bots are outside it."""
        today, research = self._today(), self.settings.research
        tags = candidate.tags(today)
        counts: Counter[str] = Counter()
        for other in self.queue.values():
            if other.bot_id == candidate.bot_id or not self._live(other) or research & {other.bot_id, candidate.bot_id}:
                continue
            for tag in tags.intersection(other.tags(today)):
                counts[tag] += 1
                if counts[tag] >= NETWORK_SLOTS:
                    return True
        return False

    async def _join(self, bot: BotRow) -> None:
        async with self._lock(bot.id), self.gate:
            if self.paused:
                raise QueuePaused
            current = await self.runtime.db()(partial(self.store.bot, bot.id))
            if current is None or current.status != "active":
                raise KeyError("inactive bot")
            reg, req = await self.runtime.db()(partial(self.store.owner_tag_days, bot.id))
            entry = self.queue.get(bot.id)
            if entry is None:
                played, _ = await self.runtime.db()(partial(self.store.last_played, bot.id))
                entry = Entry(bot.id, bot.name, seen=self.now(), played=played, since=self.now())
            entry.reg_tag = reg
            for tag, day in req.items():
                entry.req_tags[tag] = max(day, entry.req_tags.get(tag, day))
            if self._full(entry):
                if bot.id in self.queue:
                    await self._unqueue(bot.id)
                raise NetworkFull
            await self._set_want(bot.id, want=True)
            entry.back(self.now())
            self.queue[bot.id] = entry

    async def _leave(self, bot_id: str) -> None:
        async with self._lock(bot_id), self.gate:
            await self._unqueue(bot_id)

    async def _unqueue(self, bot_id: str) -> None:
        await self._set_want(bot_id, want=False)
        self.queue.pop(bot_id, None)

    async def _set_want(self, bot_id: str, *, want: bool) -> None:
        """Write ``want_games``. On a failure the store is read back: a
        write that did commit leaves the queue to follow it (the caller's
        step after this), one that did not leaves the queue as it was."""
        db = self.runtime.db()
        try:
            await db(partial(self.store.set_want_games, bot_id, int(want)))
        except Exception:
            row = await db(partial(self.store.bot, bot_id))
            if row is None or bool(row.want_games) != want:
                raise
            log.warning("ladder want_games write raised after committing bot=%s", bot_id)

    async def seen(self, bot_id: str, tag: str, *, heartbeat: bool = True) -> None:
        """Only a live member renewing an effective tag can skip admission."""
        entry = self.queue.get(bot_id)
        if entry is None:
            return
        today = self._today()
        if self._live(entry) and tag in entry.tags(today) and tag in entry.req_tags:
            if heartbeat:
                entry.back(self.now())
            entry.req_tags[tag] = max(entry.req_tags[tag], today)
            return
        await self._shielded(self._refresh(bot_id, tag, heartbeat=heartbeat))

    async def _refresh(self, bot_id: str, tag: str, *, heartbeat: bool) -> None:
        async with self._lock(bot_id), self.gate:
            entry = self.queue.get(bot_id)
            if entry is None:
                return
            entry.req_tags[tag] = self._today()
            if not heartbeat and not self._live(entry):
                return
            if self._full(entry):
                # Drop only future matchmaking. A seated bot must still answer.
                await self._unqueue(bot_id)
            elif heartbeat:
                entry.back(self.now())

    async def ban(self, bot_id: str, reason: str) -> int:
        return await self._shielded(self._ban(bot_id, reason))

    async def _ban(self, bot_id: str, reason: str) -> int:
        db = self.runtime.db()
        async with self.gate:
            bot = await db(partial(self.store.bot, bot_id))
            if bot is None or bot.kind != "remote":
                raise KeyError("no remote bot")
            running = [table for table, _ in self.seated(bot_id)]
            await asyncio.gather(*(table.stop() for table in running))
            count = await self._commit_ban(bot_id, reason, running=running)
            self.queue.pop(bot_id, None)
            # A void game can remove a peer's decisive forfeit. Admission
            # rechecks the stored strikes before any table starts.
            for entry in self.queue.values():
                entry.cooldown_until, entry.stale = 0, True
            for gid, table in list(self.recent.items()):
                if any(seat.bot_id == bot_id for seat in table.seats):
                    del self.recent[gid]
        log.info("ladder admin ban bot=%s reason=%s voided=%d", bot_id, reason, count)
        await self._refit()
        return count

    async def _commit_ban(self, bot_id: str, reason: str, *, running: list[LadderTable]) -> int:
        db = self.runtime.db()
        try:
            return await db(partial(self.store.ban, bot_id, reason))
        except Exception:
            # Reconcile a lost commit response before restoring any game.
            committed = await db(partial(self.store.ban_count, bot_id))
            if committed is not None:
                return committed
            if running and not self.paused and not self._stopping:
                for table in await self._restore():
                    self._launch(table)
            raise

    async def set_paused(self, *, paused: bool) -> None:
        await self._shielded(self._change_pause(paused=paused))

    async def _change_pause(self, *, paused: bool) -> None:
        async with self.gate:
            if self._stopping:
                raise RuntimeError("ladder stopping")
            if paused:
                self.paused = True
                # Stop clocks before waiting on storage. Drain any committed
                # decision so the next replay starts from a settled log.
                await asyncio.gather(*(t.stop() for t in list(self.tables.values())))
                await self._persist_pause(paused=True)
            elif self.paused:
                tables = await self._restore()
                await self._persist_pause(paused=False)
                self.paused = False
                for table in tables:
                    self._launch(table)
            log.info("ladder admin paused=%s tables=%d", self.paused, len(self.tables))

    async def _persist_pause(self, *, paused: bool) -> None:
        db = self.runtime.db()
        try:
            await db(partial(self.store.set_paused, paused=paused))
        except Exception:
            # The writer can fail after commit. Only a matching readback
            # permits reporting success or starting any replay.
            if await db(self.store.paused) != paused:
                raise
            log.warning("ladder operator setting confirmed by readback paused=%s", paused)

    def seated(self, bot_id: str) -> list[tuple[LadderTable, int]]:
        """The running tables the bot sits at, with its seat."""
        return [(t, s) for t in self.tables.values() for s, info in enumerate(t.seats)
                if info.bot_id == bot_id and not info.house]

    def table(self, game_id: str) -> LadderTable | None:
        return self.tables.get(game_id) or self.recent.get(game_id)

    def awaiting_recovery(self, bot_id: str) -> bool:
        return any(not seat.house and seat.bot_id == bot_id for t in self._failed.values() for seat in t.seats)

    def _busy(self, bot_id: str) -> bool:
        return bot_id in self._reserved or bool(self.seated(bot_id)) or self.awaiting_recovery(bot_id)

    # ------------------------------------------------------------ seats
    def house_policies(self) -> list[str]:
        """The configured house policies that may be seated now: a model
        policy only while it is its reference identity (``ModelWorker.offers``)."""
        allowed = [p for p in self.settings.house
                   if p in HOUSE_POLICIES and (p not in MODEL_POLICIES or self.worker.offers(p))]
        return allowed or ["random"]

    def seated_policies(self) -> list[str]:
        """Every house policy a table may seat now: the configured ones, and
        Random when only model policies are configured, since it then fills
        the tables past the model cap. The board lists these house bots."""
        configured = self.house_policies()
        return configured if any(p not in MODEL_POLICIES for p in configured) else [*configured, "random"]

    def _model_tables(self) -> int:
        """Running or recoverable model tables and planned ones whose row may
        yet start (``_unsettled``)."""
        return (sum(1 for t in itertools.chain(self.tables.values(), self._failed.values()) if _is_model(t))
                + sum(1 for plan, _ in self._unsettled.values() if any(p in MODEL_POLICIES for _, p in plan.house)))

    def waiting(self) -> list[Entry]:
        """The bots that may be seated now, first in line first."""
        now = self.now()
        ready = [e for e in self.queue.values() if e.cooldown_until <= now and self._live(e) and not self._busy(e.bot_id)]
        return sorted(ready, key=lambda e: (e.played, e.since))

    def position(self, bot_id: str) -> int | None:
        """The bot's place in line, from 1; None while it is not waiting."""
        if self.paused:
            return None
        return next((i for i, e in enumerate(self.waiting(), 1) if e.bot_id == bot_id), None)

    def plan(self) -> list[Plan]:
        """Choose this tick's new tables and reserve their bots. Synchronous:
        nothing can seat a bot between the check and the reservation."""
        if self.paused:
            return []
        free = self.settings.max_tables - len(self.tables) - len(self._failed) - self._forming
        ready, today = self.waiting(), self._today()
        groups: list[list[Entry]] = []
        for entry in ready:
            homes = [g for g in groups if len(g) < 4 and not any(
                self._share(entry, o, today) or self._just_met(entry, o, today) for o in g)]
            open_table = len(groups) < free
            if open_table:
                homes = [g for g in homes if len(g) < MEET_SEATS]
            if homes:
                fewest = min(map(len, homes))
                self.rng.choice([g for g in homes if len(g) == fewest]).append(entry)
            elif open_table:
                groups.append([entry])
        groups, shared = self._exhibitions(groups)
        groups = [g for g in groups if len(g) > 1 or not self._waits(g[0], today)]
        groups.sort(key=lambda g: not any(e.needs_partners for e in g))      # stable: the line decides the rest
        models = self._model_tables()
        plans = []
        for group in [*groups, *shared]:
            plan = self._seat(group, model_ok=models < self._model_places(group), exhibition=group in shared)
            models += any(p in MODEL_POLICIES for _, p in plan.house)
            self._reserved.update(plan.remote)
            plans.append(plan)
        self._forming += len(plans)
        return plans

    def _exhibitions(self, groups: list[list[Entry]]) -> tuple[list[list[Entry]], list[list[Entry]]]:
        """The groups for rated tables, and pairs of the bots left alone that
        may meet in an exhibition: two that share a network."""
        today = self._today()
        alone = [g[0] for g in groups if len(g) == 1 and g[0].may_exhibit]
        pairs: list[list[Entry]] = []
        while alone:
            a = alone.pop(0)
            b = next((o for o in alone if self._share(a, o, today)), None)
            if b is not None:
                alone.remove(b)
                pairs.append([a, b])
        paired = {e.bot_id for pair in pairs for e in pair}
        return [g for g in groups if g[0].bot_id not in paired], pairs

    def _share(self, a: Entry, b: Entry, today: int) -> bool:
        return a.shares(b, today, self.settings.research)

    def _just_met(self, a: Entry, b: Entry, today: int) -> bool:
        """Whether two bots should look past each other for now."""
        return bool(a.last) and a.last == b.last and self.now() - a.since < MEET_WAIT_S and any(
            o.last != a.last and self._live(o) and not self._share(a, o, today) for o in self.queue.values())

    def _waits(self, entry: Entry, today: int) -> bool:
        """Whether a bot alone at its table waits a little longer: its last
        game ended within ``MEET_WAIT_S``, and a bot it could meet plays now."""
        if not entry.played or self.now() - entry.since >= MEET_WAIT_S:
            return False
        return any(self._live(o) and self.seated(o.bot_id) and (not self._share(entry, o, today) or (
            entry.may_exhibit and o.may_exhibit)) for o in self.queue.values() if o.bot_id != entry.bot_id)

    def _model_places(self, group: list[Entry]) -> int:
        """The model tables allowed when ``group`` is seated: one under the cap
        while a bot outside it needs partners and sits at no model table."""
        cap = self.settings.max_model_tables
        if any(e.needs_partners for e in group):
            return cap
        kept = any(e.needs_partners and self._live(e) and e.cooldown_until <= self.now()
                   and not any(_is_model(t) for t, _ in self.seated(e.bot_id)) for e in self.queue.values())
        return cap - 1 if kept else cap

    def _seat(self, group: list[Entry], *, model_ok: bool, exhibition: bool = False) -> Plan:
        places = self.rng.sample(range(4), 4)
        if exhibition:
            first = self.rng.randrange(4)
            places = [first, (first + self.rng.choice((1, 3))) % 4]      # opponents, never partners
        policies = [p for p in self.house_policies() if model_ok or p not in MODEL_POLICIES] or ["random"]
        if not any(e.needs_partners for e in group):
            policies = [p for p in policies if p in MODEL_POLICIES] or policies
        seats: list[LadderSeat | None] = [None] * 4
        for entry, seat in zip(group, places, strict=False):
            seats[seat] = LadderSeat(bot_id=entry.bot_id, name=entry.name, house=False)
        house: list[tuple[int, str]] = []
        for seat in range(4):
            if seats[seat] is None:
                policy = self.rng.choice(policies)
                house.append((seat, policy))
                seats[seat] = LadderSeat(bot_id=house_id(policy), name=self._house_names.get(policy, NAMES[policy]),
                                         house=True)
        return Plan(seats=tuple(s for s in seats if s is not None), house=tuple(house), exhibition=exhibition)

    async def _refresh_placement(self) -> None:
        """Read again how far each bot whose games changed has come."""
        for entry in [e for e in self.queue.values() if e.stale]:
            entry.stale = False      # first: a game that ends during the read marks it again
            try:
                read = await self.runtime.db()(partial(self.store.placement, entry.bot_id))
                entry.rounds, entry.partners, entry.exhibited = read
            except Exception:
                entry.stale = True
                log.exception("ladder placement not read bot=%s", entry.bot_id)

    async def _release_ended(self) -> None:
        """A failed write may have committed. Release only the games known to
        be terminal, preserving failures that arrive during the read."""
        async with self.gate:
            pending = set(self._failed)
            active = await self.runtime.db()(self.store.active_game_ids)
            for game_id in pending.difference(active):
                table = self._failed.pop(game_id, None)
                if table is not None:
                    self._line_up(table)

    async def tick(self) -> list[LadderTable]:
        """Settle any activation left unknown, then form and start this
        tick's tables: each row is written ``pending``, then admitted or
        voided under ``gate`` (``_admit``)."""
        if self._failed:
            await self._release_ended()
        started = await self._settle()
        await self._refresh_placement()
        for plan in self.plan():
            table = await self._form(plan)
            if table is not None:
                started.append(table)
        return started

    async def _form(self, plan: Plan) -> LadderTable | None:
        db = self.runtime.db()
        config = asdict(table_config(self.settings)) | ({"exhibition": True} if plan.exhibition else {})
        spec = GameSpec("g_" + secrets.token_hex(8), secrets.token_bytes(32), config,
                        [s.bot_id for s in plan.seats], self.engine)
        try:
            row = await db(partial(self.store.create_pending_game, spec))
        except Exception:
            # a row that did land is pending: inert, and voided at startup
            log.exception("ladder table not created")
            self._release(plan)
            return None
        settled = False
        table = None
        async with self.gate:
            try:
                table, settled = await self._admit(plan, row)
            except Exception:
                log.exception("ladder table not admitted game=%s", row.id)
            finally:
                if settled:
                    self._release(plan)
                else:
                    self._unsettled[row.id] = (plan, row)
        return table

    def _release(self, plan: Plan) -> None:
        self._reserved.difference_update(plan.remote)
        self._forming -= 1

    async def _admit(self, plan: Plan, row: GameRow) -> tuple[LadderTable | None, bool]:
        """Refuse or admit a pending row; the caller holds ``gate``. Returns
        the started table, if any, and whether the row's state is known."""
        db = self.runtime.db()
        reason = self.refusal(plan)
        if reason is None:
            for bot_id in plan.remote:
                _, until = await db(partial(self.store.forfeits, bot_id))
                if until is not None:
                    self.queue[bot_id].cooldown_until = until
                    reason = "forfeit_cooldown"
        if reason is not None:
            log.info("ladder table refused at admission game=%s reason=%s", row.id, reason)
            with contextlib.suppress(Exception):
                await db(partial(self.store.void_pending, row.id, reason))
            return None, True
        try:
            await db(partial(self.store.admit_game, row.id))
        except Exception:
            log.exception("ladder activation raised game=%s", row.id)
            return await self._settle_row(plan, row)
        return self._publish(plan, row), True

    async def _settle_row(self, plan: Plan, row: GameRow) -> tuple[LadderTable | None, bool]:
        """Read a row whose activation outcome is unknown: active starts it
        once, pending voids it, and a failed read leaves it unknown."""
        db = self.runtime.db()
        try:
            back = await db(partial(self.store.game, row.id))
        except Exception:
            log.exception("ladder activation unknown, seats held game=%s", row.id)
            return None, False
        if back is not None and back.status == "active":
            return self._publish(plan, row), True
        with contextlib.suppress(Exception):
            await db(partial(self.store.void_pending, row.id, "activation_failed"))
        return None, True

    async def _settle(self) -> list[LadderTable]:
        """Read again each activation left unknown; the tables that turn out
        active start now, once."""
        started: list[LadderTable] = []
        if not self._unsettled:
            return started
        async with self.gate:
            if self.paused:
                return started
            for game_id, (plan, row) in list(self._unsettled.items()):
                table, settled = await self._settle_row(plan, row)
                if settled:
                    del self._unsettled[game_id]
                    self._release(plan)
                if table is not None:
                    started.append(table)
        return started

    def _publish(self, plan: Plan, row: GameRow) -> LadderTable:
        house: dict[int, Bot] = {seat: self._house_bot(policy) for seat, policy in plan.house}
        table = LadderTable(row, plan.seats, house=house, runtime=self.runtime)
        self._launch(table)
        return table

    def refusal(self, plan: Plan) -> str | None:
        """Why a planned table may no longer start, judged now: the ladder
        paused, a bot left the queue, a ban voided the games that placed an
        exhibition's bot, or two bots of any other table came to share a
        network while the row was written. None when it may start."""
        if self.paused:
            return "paused"
        entries = [self.queue[b] for b in plan.remote if b in self.queue]
        if len(entries) < len(plan.remote):
            return "left"
        if plan.exhibition:
            return None if all(e.may_exhibit for e in entries) else "placement"
        today = self._today()
        if any(self._share(a, b, today) for a, b in itertools.combinations(entries, 2)):
            return "network"
        return None

    def _launch(self, table: LadderTable) -> None:
        self._failed.pop(table.game_id, None)
        self.tables[table.game_id] = table
        table.start().add_done_callback(lambda _t: self._ended(table))
        log.info("ladder game started game=%s", table.game_id)

    def _ended(self, table: LadderTable) -> None:
        """A table whose task ended: finished, failed, or stopped. It keeps
        answering views from ``recent``."""
        if self.tables.get(table.game_id) is table:
            del self.tables[table.game_id]
            # moved from the running sum in the same step: the total never falls
            self._ended_fallbacks += table.house_fallbacks
            if table.status == "failed":
                self._failed[table.game_id] = table
            if table.status == "finished":
                self._finished_since_fit += 1
                self._line_up(table)
        self.recent[table.game_id] = table
        while len(self.recent) > RECENT_TABLES:
            self.recent.popitem(last=False)

    def _line_up(self, table: LadderTable) -> None:
        """Send a finished game's bots to the end of the line. A bot whose
        game another seat's forfeit ended in the first round keeps its place."""
        for seat, info in enumerate(table.seats):
            entry = None if info.house else self.queue.get(info.bot_id)
            if entry is not None and (table.rounds_done or seat in table.forfeited):
                entry.played, entry.since, entry.last = True, self.now(), table.game_id
            if entry is not None:
                entry.stale = True

    # ----------------------------------------------------------- health
    def health(self) -> dict[str, object]:
        """Counts only, never an id."""
        now = self.now()
        return {"paused": self.paused, "tables": len(self.tables), "awaiting_recovery": len(self._failed),
                "model_tables": self._model_tables(),
                "queued": len(self.queue),
                "ready": sum(1 for e in self.queue.values() if now - e.seen <= self.settings.seen_window_s),
                "max_tables": self.settings.max_tables,
                # house decisions the tables substituted since this process
                # started: never falls
                "house_fallbacks": self._ended_fallbacks + sum(t.house_fallbacks for t in self.tables.values()),
                "worker": self.worker.health()}


def _is_model(table: LadderTable) -> bool:
    return any(info.house and info.bot_id.removeprefix("h_") in MODEL_POLICIES for info in table.seats)
