"""The bots' level at a ranked table, chosen for about even games.

Every account has a hidden skill beside its rating (``users.skill``, on the
scale of the bots' measured strengths, ``ratings.BOT_SKILL``), and the two
bots that oppose the people are the pair whose strength is nearest the
people's team (``table_level``): two Beginners (the relaxed bot with wider
card-play noise, ``server.make_beginner_bot``), two Standards (the casual
table's relaxed bot, ``server.make_relaxed_bot``), one Standard and one
Advanced (the served bot), or two Advanced. A new account and a guest count
``ratings.START_SKILL``. A person's first ranked round is against two
Beginners whatever their skill (``is_newcomer``: an account with no rated
round, or a guest in a table's first round). A bot that is a person's partner always plays
Advanced, so an easier pair is possible only when every person sits on one
team (one person, or two partners): with people on both teams every bot
partners someone. Beginner and Standard are the relaxed levels
(``RELAXED_LEVELS``); one table plays at most one of them.

When: the level is chosen at the start of every ranked round (``begin_round``),
from scratch. It is read from the round's own ordered snapshot
(``RoomRatings.standing``: queued on the ratings worker behind every earlier
rating write, so a round just settled is in it), awaited off the event loop
once the round's cards are dealt and before its declare window closes
(``settle_round``), so before any card is played; until then the bots are
Advanced. An account seated after that read (a guest who signs in during the
deal) gets an ordered read of its own, and the choice applies only to the
seats' holders it was read for. An unread skill plays Advanced.

During a round a change of the people's own seats changes nothing before the
next one. A person who takes a bot's seat on the opposing team makes it a
person's team, so both its bots play Advanced from there (``seat_changed``).
A search plays the level its snapshot was taken at (``pin``), and a decision
whose level is not the seat's level at commit is searched again. The rated
anchors of a round are those of the level its cards are played at: set when
it starts and rewritten when its level is settled; a change during its play
leaves them.

Invisible: ``room.bot_level`` stays "advanced" at a ranked table, so no frame
carries the choice. The seats that play a relaxed level, and which level, are
server-only (``Room.bot_levels``); the round log names them, a ``bot_levels``
record names the level a round settled at, and each rated round rates every
bot seat at ``ratings.bot_anchor``.
"""
from __future__ import annotations

import asyncio
import copy
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from . import accounts, ratings

if TYPE_CHECKING:
    from .server import Room

log = logging.getLogger(__name__)

# The levels a ``RankedBots`` hands card play to, weakest first.
RELAXED_LEVELS = ("beginner", "standard")
# The pairs of opposing bots, weakest first: the level of the relaxed seats and
# how many of the two play it, the rest Advanced.
OPPONENTS = (("beginner", 2), ("standard", 2), ("standard", 1), ("advanced", 0))


@dataclass
class SeatLevels:
    """The seats whose bots play a relaxed level, and that level. One holder
    per room, shared by every copy of the room's bot, so a change reaches a
    search in flight."""
    # the seats playing ``level`` (Beginner or Standard), the rest Advanced
    standard: set[int] = field(default_factory=set)
    level: str = "standard"
    # the round's level waits for the round's ordered read
    pending: bool = False
    # seat changes recorded while that read is pending: a read made before one
    # is not applied (``settle_round``)
    changes: int = 0

    def plays_standard(self, seat: int) -> bool:
        return seat in self.standard and not self.pending


class CasualLevels:
    """A casual room's ``SeatLevels``: the bots of a team with no person play
    the table's ``level``, and a person's partner (and the bot holding a
    person's own seat) plays Advanced. Read from the seats as they are now: a
    person who takes a bot's seat raises their team at once, one whose
    connection dropped keeps it, and one who left for good lowers it again."""
    pending = False

    def __init__(self, room: Room, level: str) -> None:
        self._room = room
        self.level = level

    @property
    def standard(self) -> set[int]:
        people = {s % 2 for s, seat in enumerate(self._room.seats)
                  if seat is not None and not seat.is_bot and not seat.left_by_choice}
        return {s for s in range(4) if s % 2 not in people}

    def plays_standard(self, seat: int) -> bool:
        return seat in self.standard


def casual(room: Room, relaxed: object, served: object) -> RankedBots:
    """A casual room's bot: ``relaxed`` at its table's level, ``served`` for the people's partners."""
    room.bot_levels = CasualLevels(room, room.bot_level)
    return RankedBots(relaxed, room.bot_levels, room.bot_level, served=served)


def person_skill(seat: Any, skill_of: Callable[[int], float | None]) -> float | None:
    """A person's skill for the level: their account's, or a guest's (also for
    an account deleted while seated)."""
    uid = seat.user_id
    if uid is None or accounts.is_deleted(uid):
        return ratings.START_SKILL
    return skill_of(uid)


def is_newcomer(seat: Any, standing_of: Callable[[int], ratings.Standing | None], round_no: int) -> bool:
    """This is the person's first ranked round: their account has no rated
    round, or they are a guest (nothing is kept about one) in the table's first."""
    uid = seat.user_id
    if uid is None or accounts.is_deleted(uid):
        return round_no <= 1
    standing = standing_of(uid)
    return standing is not None and standing.rated_rounds == 0


def table_level(seats: list, skill_of: Callable[[int], float | None], *,
                first_round: bool = False) -> tuple[str, set[int]]:
    """The opposing bots' level at a ranked table seated ``seats``, and the
    seats that play it: when every person sits on one team, two Beginners in a
    newcomer's ``first_round``, else the pair of ``OPPONENTS`` whose mean
    strength is nearest that team's, a tie going to the weaker pair; otherwise,
    or with a skill unread, ("advanced", no seats)."""
    people = [s for s, seat in enumerate(seats) if seat is not None and not seat.is_bot]
    teams = {s % 2 for s in people}
    if len(teams) != 1 or len(seats) != 4:
        return "advanced", set()
    team = teams.pop()
    opposing = [1 - team, 3 - team]
    if not all(seats[s] is not None and seats[s].is_bot for s in opposing):
        return "advanced", set()
    advanced = ratings.BOT_SKILL["advanced"]
    strength = 0.0
    for s in (team, team + 2):
        skill = person_skill(seats[s], skill_of) if s in people else advanced
        if skill is None:
            return "advanced", set()
        strength += skill
    if first_round:
        return "beginner", set(opposing)

    def gap(pair: tuple[str, int]) -> float:
        level, n = pair
        return abs(n * ratings.BOT_SKILL[level] + (2 - n) * advanced - strength)
    level, n = min(OPPONENTS, key=gap)
    return level, set(opposing[:n])


def standard_seats(seats: list, skill_of: Callable[[int], float | None]) -> set[int]:
    """The bot seats that play a relaxed level (Beginner or Standard) at a
    ranked table seated ``seats`` (``table_level``)."""
    return table_level(seats, skill_of)[1]


class RankedBots:
    """A ranked room's bot, or a casual one's below Advanced, while some seats play a relaxed level: ``relaxed``
    (the relaxed wrap at ``level``, Beginner or Standard) plays for the seats
    in ``levels.standard`` and the bot it wraps buries for them, ``served`` (the
    Advanced bot, by default the one ``relaxed`` wraps) makes every other decision. ``declarer`` names who
    declares."""

    def __init__(self, relaxed: Any, levels: SeatLevels | CasualLevels, level: str = "standard", *, served: Any = None):
        self.relaxed = relaxed
        self.served = relaxed.served if served is None else served
        self.levels = levels
        self.level = level
        self._last_relaxed = False
        # (seat, plays the relaxed level) bound by ``pin`` on a search's copy: that
        # search plays the level its snapshot was taken at
        self._pinned: tuple[int, bool] | None = None

    @property
    def policy_name(self) -> str:
        bot = self.relaxed if any(map(self.levels.plays_standard, range(4))) else self.served
        return getattr(bot, "policy_name", type(bot).__name__)

    @property
    def last_decision_record(self) -> Any:
        bot = self.relaxed if self._last_relaxed else self.served
        return getattr(bot, "last_decision_record", None)

    def __getattr__(self, name: str) -> Any:
        if name in ("relaxed", "served", "levels", "level", "_last_relaxed", "_pinned") or name.startswith("__"):
            raise AttributeError(name)
        return getattr(self.served, name)

    def __deepcopy__(self, memo: dict) -> "RankedBots":
        new = RankedBots.__new__(RankedBots)
        memo[id(self)] = new
        new.relaxed = copy.deepcopy(self.relaxed, memo)
        new.served = copy.deepcopy(self.served, memo)
        new.levels = self.levels
        new.level = self.level
        new._last_relaxed = self._last_relaxed
        new._pinned = self._pinned
        return new

    def observe_public(self, rnd: Any) -> None:
        self.relaxed.observe_public(rnd)
        if self.served is not self.relaxed.served:
            self.served.observe_public(rnd)

    def decide_declare(self, rnd: Any, seat: int, final: bool = False) -> Any:
        self._last_relaxed = False
        return (self.relaxed.served if self._declares_relaxed(seat) else self.served).decide_declare(rnd, seat, final=final)

    def _declares_relaxed(self, seat: int) -> bool:
        """A casual opponent's level is known from the start, so the release's bot declares for it as
        it buries; a ranked table's can still be unsettled, so Advanced declares at every seat."""
        return isinstance(self.levels, CasualLevels) and self.levels.plays_standard(seat)

    def _plays_relaxed(self, seat: int) -> bool:
        if self._pinned is not None and self._pinned[0] == seat:
            return self._pinned[1]
        return self.levels.plays_standard(seat)

    def decide_bury(self, rnd: Any, seat: int) -> Any:
        self._last_relaxed = False
        return (self.relaxed.served if self._plays_relaxed(seat) else self.served).decide_bury(rnd, seat)

    def decide_play(self, rnd: Any, seat: int) -> Any:
        self._last_relaxed = self._plays_relaxed(seat)
        return (self.relaxed if self._last_relaxed else self.served).decide_play(rnd, seat)


def declarer(bot: object, seat: int) -> object:
    """The bot that declares for ``seat``: its search gate and its decision record are the ones to read."""
    if not isinstance(bot, RankedBots):
        return bot
    return bot.relaxed.served if bot._declares_relaxed(seat) else bot.served


def pin(bot: Any, seat: int, level: str) -> None:
    """Bind a search's bot copy to ``level`` for ``seat``: what it plays does
    not follow a level change during the search."""
    if isinstance(bot, RankedBots):
        bot._pinned = (seat, level in RELAXED_LEVELS)


def unpin(bot: Any) -> None:
    if isinstance(bot, RankedBots):
        bot._pinned = None


def played_level(bot: Any) -> str:
    """The level of the card play ``bot`` last decided: the relaxed bot's
    level ("beginner" or "standard") only when a ``RankedBots`` handed it to
    the relaxed bot."""
    return bot.level if isinstance(bot, RankedBots) and bot._last_relaxed else "advanced"


def served_bot(bot: Any) -> Any:
    return bot.served if isinstance(bot, RankedBots) else bot


def choose(room: Any, build_relaxed: Callable[[Any, int], Any],
           skill_of: Callable[[int], float | None],
           build_beginner: Callable[[Any, int], Any] | None = None, *,
           first_round: bool = False) -> None:
    """Set a ranked room's bot level from its seats and ``skill_of`` (the
    caller holds the room's lock, before the round's first play). An
    unranked room is left alone. ``build_relaxed`` builds Standard and
    ``build_beginner`` Beginner (without it a Beginner table plays Standard);
    a builder that returns the served bot (its package missing) plays
    Advanced everywhere."""
    if not ratings.ranked(room):
        return
    if room.bot_levels is None:
        room.bot_levels = SeatLevels()
    served = served_bot(room.bot)
    level, seats = table_level(room.seats, skill_of, first_round=first_round)
    if level == "beginner" and build_beginner is None:
        level = "standard"
    if seats:
        if isinstance(room.bot, RankedBots) and room.bot.level == level:
            relaxed = room.bot.relaxed
        else:
            build = build_beginner if level == "beginner" else build_relaxed
            relaxed = build(served, room.bot_seed)
        if relaxed is served:
            seats = set()
        elif not (isinstance(room.bot, RankedBots) and room.bot.relaxed is relaxed):
            room.bot = RankedBots(relaxed, room.bot_levels, level, served=served)
    if not seats:
        room.bot = served
    room.bot_levels.standard = seats
    room.bot_levels.level = level if seats else "standard"


def begin_round(room: Any) -> None:
    """A ranked round starts (the caller holds the lock): its bots are
    Advanced until ``settle_round`` reads the round's ordered ratings."""
    if not ratings.ranked(room):
        return
    if room.bot_levels is None:
        room.bot_levels = SeatLevels()
    room.bot = served_bot(room.bot)
    room.bot_levels.standard = set()
    room.bot_levels.pending = True


def _identities(room: Any, levels: SeatLevels) -> tuple:
    """Who holds each seat, and how many seat changes were recorded."""
    return (tuple((sd.is_bot, sd.user_id) for sd in room.seats), levels.changes)


def _seated_accounts(room: Any) -> list[int]:
    return sorted({sd.user_id for sd in room.seats
                   if not sd.is_bot and sd.user_id is not None
                   and not accounts.is_deleted(sd.user_id)})


async def settle_round(room: Any, build_relaxed: Callable[[Any, int], Any],
                      build_beginner: Callable[[Any, int], Any] | None = None) -> None:
    """Choose a pending round's level, awaited off the loop: from the round's
    ordered read (``RoomRatings.standing``), and for an account seated since
    that read (a guest who signed in during the deal) from an ordered read of
    its own. The result applies only if the round and every seat's holder are
    still those the reads were made for (one retry, then Advanced); the
    round's rated anchors follow it. Called by the round's deal before its
    declare window closes, so before any card is played; the caller does not
    hold the lock."""
    levels = getattr(room, "bot_levels", None)
    if levels is None or not levels.pending:
        return
    rnd, tracker = room.round, room.ratings

    def current() -> bool:
        return room.round is rnd and room.ratings is tracker and levels.pending

    future = tracker.standing if tracker is not None else None
    standing: dict | None = {}
    if future is not None:
        try:
            standing = dict(await asyncio.wrap_future(future))
        except Exception:       # noqa: BLE001 - an unread skill plays Advanced
            log.warning("ordered skill read failed; the table plays Advanced")
            standing = None
    present = set(tracker.present.values()) if tracker is not None else set()
    for _ in range(2):
        async with room.lock:
            if not current():
                return
            seen = _identities(room, levels)
            missing = [uid for uid in _seated_accounts(room)
                       if standing is not None and (uid not in present or uid not in standing)]
        extra: dict = {}
        if missing:
            try:
                extra = dict(await _ordered_read(missing))
            except Exception:   # noqa: BLE001 - an unread skill plays Advanced
                log.warning("ordered skill read failed; the table plays Advanced")
                standing = None
        async with room.lock:
            if not current():
                return
            if _identities(room, levels) != seen:
                continue        # a seat changed hands during the read
            _apply_round(room, levels, tracker, standing, present, extra, build_relaxed, build_beginner)
            return
    async with room.lock:
        if current():
            _apply_round(room, levels, tracker, None, present, {}, build_relaxed, build_beginner)


def _standing_reader(standing: dict, present: set, extra: dict) -> Callable[[int], ratings.Standing | None]:
    def standing_of(uid: int) -> ratings.Standing | None:
        if uid in present and uid in standing:
            return standing[uid]
        return extra.get(uid)
    return standing_of


def _apply_round(room: Any, levels: SeatLevels, tracker: Any, standing: dict | None,
                present: set, extra: dict, build_relaxed: Callable[[Any, int], Any],
                build_beginner: Callable[[Any, int], Any] | None = None) -> None:
    levels.pending = False
    if standing is not None:
        standing_of = _standing_reader(standing, present, extra)

        def skill_of(uid: int) -> float | None:
            at = standing_of(uid)
            return None if at is None else at.skill
        played = room.game.round_no + (tracker.round_offset if tracker is not None else 0)
        first = any(is_newcomer(seat, standing_of, played)
                    for seat in room.seats if seat is not None and not seat.is_bot)
        choose(room, build_relaxed, skill_of, build_beginner, first_round=first)
    _record_level(room, levels, tracker)


def _record_level(room: Any, levels: SeatLevels, tracker: Any) -> None:
    """The round's level is settled before its first card: its rated
    anchors follow it, and the room log records it."""
    chosen = set(levels.standard)
    if tracker is not None:
        # only the seats that were bots when the round started (``round_started``)
        # take the chosen level's anchor; a person's opening anchor stands,
        # whoever holds the seat now
        for s, kind in enumerate(tracker.kinds):
            if kind == ratings.BOT:
                tracker.anchors[s] = ratings.bot_anchor(s, chosen, levels.level)
                tracker.skills[s] = ratings.bot_skill(s, chosen, levels.level)
    room.log_event("bot_levels", level=levels.level if chosen else "advanced",
                   standard_seats=sorted(chosen))


def level_of(room: Any, seat: int) -> str:
    """The level the bot at ``seat`` plays now: "beginner", "standard" or
    "advanced"."""
    levels = getattr(room, "bot_levels", None)
    return levels.level if levels is not None and levels.plays_standard(seat) else "advanced"


def log_level(room: Any) -> str | None:
    """The relaxed level chosen for the table's opposing seats (server-only),
    or None when none is."""
    levels = getattr(room, "bot_levels", None)
    return levels.level if levels is not None and levels.standard else None


def _ordered_read(user_ids: list[int]) -> "asyncio.Future":
    """The accounts' ``ratings.Standing``, read on the ratings worker behind
    every rating write queued before it."""
    store = accounts.STORE
    return asyncio.wrap_future(ratings._EXECUTOR.submit(ratings.read_standing, store, list(user_ids)))


def seat_changed(room: Any, seat: int) -> None:
    """A new person, or a different account, holds ``seat`` mid-game (the
    caller holds the lock). On the team opposing the people it makes that
    team a person's, so both its bots play Advanced from here; on the
    people's own team it changes nothing before the next round. While the
    round's level is still being read the change is only recorded: the settle
    reads the seat as it is then."""
    levels = getattr(room, "bot_levels", None)
    if levels is None or isinstance(levels, CasualLevels):
        return
    if levels.pending:
        levels.changes += 1
    elif seat % 2 in {s % 2 for s in levels.standard}:
        levels.standard = set()


def standard(room: Any) -> frozenset[int]:
    """The seats chosen for a relaxed level (server-only)."""
    levels = getattr(room, "bot_levels", None)
    return frozenset(levels.standard) if levels is not None else frozenset()
