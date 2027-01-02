"""Matchmaking queue: players queue alone or as a pair and are seated
together at a shared waiting table that becomes an ordinary rated room.

Everyone is keyed by a queue id: a signed-in player's account id, or a
guest's negative id, one per device (the server's ``guest_queue_id``). A
guest counts ``ratings.GUEST_RATING`` for seating and is never rated itself.
One device never holds two places at a table, a pair or an open-table seat
(``same_device``).

The queue lives in memory, one per server process. Every state change is a
synchronous method with no ``await`` between the check and the mutation, so
under the asyncio loop a tick and a burst of messages can never seat one
player twice: a table leaves ``tables`` and its entries leave the queue
before its room is built, and a second ``table_start`` for it then finds
nothing.

Every entry has a mode (``queue_join``'s ``mode``: "ranked", the default, or
"casual"). An entry shares a waiting table and is offered open tables of its
own mode only, and its table or bot game starts a room of that mode: a casual
room is unrated and has no move timer.

Seating (``seat_waiting``, on every join and every ``tick``):

1. waiting entries (not yet at a table) are ordered front-of-line first,
   then longest wait;
2. each takes a free place at an existing waiting table, else opens a new
   table with the next waiting entry; with fewer than ``WINDOW_FROM`` people
   queued anyone sits with anyone, from ``WINDOW_FROM`` on only within the
   entry's rating window (``window_for`` its wait). Tables never merge;
3. seats fill in arrival order, partner first (``SEAT_ORDER``: the second
   person as the first one's partner, the third and fourth on the other
   team); a pair takes two seats of one team (``PAIR_SEATS``), so a pair sits
   across from two singles. Nobody is re-seated while waiting except by
   their own move (``table_move``: a single, before its Ready, to an empty
   seat; the others hear ``table_moved``) or the opener's (``table_move``
   with ``from`` and ``who``, the sitting token it confirmed: anyone else to
   an empty seat, a pair as one to the other team, never into a held seat,
   which takes the moved entry's Ready back; a seat whose sitting changed
   is refused), and a leaver's seat is simply free again.

A table starts (``tick``, and at once after the event that makes it due),
four people or fewer:

* at the table's timer: the earliest ``bots_at`` among its entries. An entry
  whose switch is on ("Only tables with people", ``queue_wait_players``)
  has no ``bots_at`` and rides another entry's timer; with every switch on
  the table has no timer;
* on its owner's Start (``table_start_now``, or ``queue_start_bots`` or an
  older page's ``table_start`` from the owner), bots taking the empty
  seats. A Start held at the room cap is judged again when it is
  dispatched (``Table.forced_by``). The owner is the opener's
  leader and has no Ready of its own; everyone else at the table is a
  joiner, a Duo opener's partner too, and taps Ready (``table_start``;
  each member of a Duo for itself; ``table_unready`` takes it back). A
  Ready is a signal to the others (``_unready``): the owner's Start takes
  everyone seated and connected, Ready or not, and nothing starts because
  every Ready is in. A joiner whose socket is gone leaves at the start.

A full table does not start by itself: it waits for its owner's Start
like any other. The timer and the owner's Start do not wait for a member
who is reconnecting, and start without an entry whose socket is still gone.
There is no ready check: the table is the accept. An entry alone in the queue
starts with bots at its own ``bots_at``, or at once on ``queue_start_bots``.

Away and idle: a closed socket keeps its entry ``AWAY_SECS`` alone,
``WAIT_AWAY_SECS`` alone with its switch on (nothing starts without it), and
``TABLE_AWAY_SECS`` at a waiting table. A seated entry, owner or joiner,
Ready or not, that has sent nothing for ``TABLE_IDLE_SECS`` leaves (any
message resets its clock); at a table with no timer it is asked "still
here?" first (``still_here_until``) and leaves
``STILL_HERE_SECS`` later unless any message (``table_here``) answers.

Every queued entry holds a table code from the room code space
(``entry_codes``): alone it names the entry's own table. A waiting table
takes its opener's code when it forms (``Table.code``) and keeps it for its
whole life: when the opener leaves, the code maps to the table itself, the
one left alone at a table keeps it as its own, and the room takes it when
the table starts, so an invite link stays good. ``queue_join {code}`` seats
the joiner at that table in its mode, opening it when its host is alone,
past the rating window and Allow joiners; every other queue rule
(cooldown, same device, a full table) applies. Allow joiners off
(``table_allow_joiners``, the opener's switch only) keeps the table out of
strangers' seating both ways and out of open-table offers.

A Duo is a table (``queue_join {duo}``): the opener queues alone with the
seat opposite it held (``Entry.hold``), and the table's code is the Duo's
invite. No stranger takes a held seat (seating, open-table offers, a
move or a code join by anyone but the first single by the opener's code),
and a holding entry opens its own table only. That first code joiner takes
the held seat and the two become one paired entry over a table ``Party``
(no code of its own), which is seated, matched and rated as any pair. Its
leader is the owner and its partner a joiner: the partner taps Ready
(``Entry.taps``), and the leader's Start with bots waits for it. A Duo table that starts with
its seat still held tells the room that seat (``friend_seat``), whose
code's next seatless join takes it. A Leave before the game splits it (``_split``): the other member
keeps the table and its code; a partner's leave holds its seat again, an
opener's makes the partner the opener. A Duo opener still alone that
leaves or drops (``_keep``) keeps its table, code, settings and chat for
``KEEP_TABLE_SECS``, held for nobody else (its code finds no table
meanwhile); a partner's leave of a table that holds its seat again is kept
as that code. Each is the leaver's ``back`` in its ``queue_state`` while it
stands, and the leaver's own code join (``table_join``) in that window
takes the table back as it was, partner seat held, or the held seat. A ranked table starts at ``RANKS[0]``;
a casual table's opener sets its level (``table_start_level``) and its
bots' level (``table_bot_level``: Standard, ``server.RELAXED_BOT``, by
default, or Advanced, the served bot; a ranked table has no setting: its
opposing bots' level follows its people's skill, ``ranked_bots``).

Every table has chat from the moment you sit (``table_chat``): validated
as room chat is, rate-limited, held in memory only. A lone entry's lines
are its own table's log (``Table.chat``): they merge into the waiting table
it sits at, in time order, and are the room's first scrollback when it
starts alone. A waiting table's log is the room's first scrollback when
the table starts.

Each entry's ``queue_state`` carries ``panel_seq``, which changes whenever
its panel changes kind or target (alone, an offer of one room, a waiting
table). A Start or Join that sends back an older ``panel_seq`` is refused
(``panel_changed``), so a tap aimed at an offer never lands as an
irrevocable Start at the waiting table that replaced it in the same tick.

Every lobby socket hears ``presence`` (open tables, the connected people at
them, people queued) when the counts change, at most once per
``COUNT_DEBOUNCE``: counts only, never a name, code or id. Queue events
(join, leave, start, start_failed) go to the stderr queue log and to the
telemetry sink (``telemetry.queue_event``, allow-listed fields only), never
to the game logs.

Room creation is the server's job: ``start_room`` is injected, and receives
the table id (``None`` for a game started alone) and the four seats in seat
order (bots as ``Slot`` with ``user_id=None``).

Open tables (``open_tables`` and ``join_table`` are injected by the server):
a game in play, ranked or casual, with a seat a newcomer may take. A single entry alone
in the queue (after ``seat_waiting``, so a waiting table always comes first)
is offered the open table with the most people, for ``OFFER_SECS``: it picks
a seat and joins, or keeps looking. A table it passed on (or let lapse) is
not offered to it again by itself in this search, but stays one tap away on
the bar while it is joinable; a fresh ``queue_join`` forgets those. The
entry's bot timer is paused only while an offer is up, and runs on after
Wait. Leaving a table it joined, before its
first full round there, means that table is never offered to it again
(``barred``, which a fresh ``queue_join`` keeps while that room is live), and
at a ranked table also costs a ``JOIN_COOLDOWN_SECS`` queue cooldown. A game
started alone stays an open table; the server tells its people once when the
first newcomer's Join lands (``first_joiner``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import secrets
import sys
import time
from dataclasses import dataclass, field
from itertools import count
from typing import Any, Awaitable, Callable

from ..engine.cards import RANKS
from . import accounts, blocks, chat_filter, limits, ratings, rings, telemetry

log = logging.getLogger(__name__)
# One JSON line per queue event (join, leave and its reason, start): who is a
# kind ("account" or "guest"), never an account id, email, name or device key.
# Written to stderr, which the host's log collector keeps, and also to the
# file named by SHENGJI_QUEUE_LOG when set.
qlog = logging.getLogger("shengji.queue")
if not qlog.handlers:
    _qh: logging.Handler = logging.StreamHandler(sys.stderr)
    _qh.setFormatter(logging.Formatter("%(message)s"))
    qlog.addHandler(_qh)
    if os.environ.get("SHENGJI_QUEUE_LOG"):
        try:
            _qf = logging.FileHandler(os.environ["SHENGJI_QUEUE_LOG"])
            _qf.setFormatter(logging.Formatter("%(message)s"))
            qlog.addHandler(_qf)
        except OSError:
            log.warning("queue log file unavailable")
    qlog.setLevel(logging.INFO)
    qlog.propagate = False

# Loop granularity: timers, away drops and the count broadcast are checked
# this often; seating and table starts run every TICK_INTERVAL.
PUMP_INTERVAL = 0.5
TICK_INTERVAL = 2.0
# An entry's own wait after which it starts with bots.
BOT_FILL_SECS = 60.0
# (wait below, rating half-width): the window widens with the entry's wait
# and is unlimited once the wait passes the last step.
WINDOW_STEPS: tuple[tuple[float, float], ...] = ((20.0, 100.0), (40.0, 250.0))
# People queued (at tables or not) from which the rating window decides who
# shares a table; below it everyone queued sits at one table.
WINDOW_FROM = 5
# How long a closed socket keeps its entry: alone in the queue, seated at a
# waiting table (where an app sent to the background must not lose its seat),
# and alone with "Wait for people" on, where nothing starts without it and a
# player is expected to switch apps while waiting.
AWAY_SECS = 10.0
TABLE_AWAY_SECS = 60.0
WAIT_AWAY_SECS = 60.0
# A seated entry, owner or joiner, Ready or not, that has sent nothing for
# this long leaves the table and the queue, with no cooldown. At a table with no timer
# it is asked "still here?" instead and leaves only STILL_HERE_SECS later,
# since there nobody is waiting on a clock and patience is the point.
TABLE_IDLE_SECS = 120.0
STILL_HERE_SECS = 30.0
# Seat order for arrivals (team 0 at seats 0+2, team 1 at 1+3): the second
# person sits as the first one's partner, and the two seat pairs a pair can
# take.
SEAT_ORDER = (0, 2, 1, 3)
PAIR_SEATS = ((0, 2), (1, 3))
# How long an open-table offer stays up, and the queue cooldown after
# leaving a ranked table one joined before its first ranked round there.
OFFER_SECS = 20.0
JOIN_COOLDOWN_SECS = 60.0
# An untagged (no ``panel_seq``) table_start or queue_start_bots means Ready
# from a joiner and Start from an owner, and cannot say which panel it was
# tapped on: for this long after its entry's role changes it is refused, and
# the fresh state is sent.
ROLE_GRACE_SECS = 5.0
PARTY_TTL = 300.0
# How long a Duo table its opener left alone is kept for them, and a Duo
# partner is offered its held seat back: the window an empty casual room
# keeps a seat its person left (``server.ROOM_TTL``).
KEEP_TABLE_SECS = 300.0
COUNT_DEBOUNCE = 1.0
JOIN_LIMIT = (10, 60.0)      # queue_join per account per window
PARTY_LIMIT = (20, 60.0)     # party_* per account per window
LOOKUP_LIMIT = (30, 60.0)    # table code peeks per account (a guest: per socket) per window
MOVE_LIMIT = (20, 60.0)      # table_move per account per window
CHAT_LIMIT = (30, 60.0)      # table_chat per account per window
# A waiting table's chat keeps a room chat's limits (server.CHAT_MAX_LEN,
# server.CHAT_KEEP): it becomes the room's scrollback when the table starts.
CHAT_MAX_LEN = 300
CHAT_KEEP = 50
# The chat sheet's quick phrase ids (web/src/quickPhrases.ts). A line keeps
# its ``phrase`` only when it is one of these, so each client can word it in
# its own language; ``text`` is the sender's wording, for any other client.
QUICK_PHRASES = frozenset({"hi", "gg", "nice", "more", "brb", "thanks", "sorry", "luck"})


def quick_phrase(msg: dict) -> dict:
    """``{"phrase": id}`` for a chat message's known quick phrase id, else
    empty: an unknown or malformed one is dropped and its text kept."""
    raw = msg.get("phrase")
    return {"phrase": raw} if isinstance(raw, str) and raw in QUICK_PHRASES else {}

# The queue's two modes: ranked tables rate their rounds, casual ones never;
# an entry is seated and offered tables of its own mode only.
MODES = ("ranked", "casual")
# Room and table codes share one space: no live room and queued table ever
# hold the same code, so one join box takes either. No I, O, 0 or 1, which read
# alike.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LEN = 4

QUEUE_MESSAGES = frozenset({
    "queue_status", "queue_join", "queue_leave", "table_start",
    "queue_start_bots", "queue_wait_players", "queue_allow_bots", "party_leave", "open_table_join", "open_table_wait", "open_table_show",
    "table_move", "table_here", "table_chat", "table_allow_joiners", "table_start_level",
    "table_bot_level", "table_start_now", "table_unready",
})
SAME_DEVICE = "Someone on this device is already at that table."
RANKED_LEVEL = "A ranked table starts at level 2."
RANKED_BOTS = "Ranked bots are chosen automatically."
# A table's Bots, weakest first: Beginner plays ``server.BEGINNER_BOT``,
# Standard ``server.RELAXED_BOT``, Advanced the served bot. A ranked table
# has no setting (``ranked_bots`` picks its level); a new casual table starts
# at CASUAL_BOT_LEVEL.
BOT_LEVELS = ("beginner", "standard", "advanced")
CASUAL_BOT_LEVEL = "standard"
# The only queue messages a seated socket may send: leaving a pair, and
# asking what the queue holds for it.
IN_ROOM_MESSAGES = frozenset({"party_leave", "queue_status"})
# Messages whose news every other lobby socket of the same queue id hears too,
# as that socket's own ``queue_state``.
MIRRORED = frozenset({"queue_state", "queue_removed", "match_cancelled"})


_CODE_RNG = secrets.SystemRandom()


def new_code(taken: Callable[[str], bool], rng: Any = None) -> str:
    """A code from the shared space that ``taken`` says is free. ``taken``
    must cover both live rooms and queued tables."""
    rng = rng if rng is not None else _CODE_RNG
    while True:
        code = "".join(rng.choices(CODE_ALPHABET, k=CODE_LEN))
        if not taken(code):
            return code


def normalize_code(raw: Any) -> str:
    return str(raw if raw is not None else "").strip().upper()


def window_for(wait: float) -> float:
    for below, width in WINDOW_STEPS:
        if wait < below:
            return width
    return math.inf


# ------------------------------------------------------------------ model
@dataclass(frozen=True)
class Slot:
    """One seat of a room to start: a human (``user_id``, its queue id, so
    negative for a guest) or a bot (``None``)."""
    user_id: int | None
    name: str
    rating: float
    group: str | None = None      # entry id; the two seats of a pair share it

    @property
    def is_bot(self) -> bool:
        return self.user_id is None


@dataclass
class Party:
    """A Duo, made at a table (``queue_join {duo}`` and its code's first
    joiner): it has no code of its own, the table's code is its invite,
    and a Leave before the game ends it for the leaver only."""
    id: str
    leader: int
    members: list[int]
    names: dict[int, str]
    idle_since: float             # the 5-minute expiry runs while not queued
    # The room the pair last started together from the queue: the only
    # room its Rejoin Duo offers and takes back.
    room: str = ""


@dataclass
class Kept:
    """A Duo seat its person left, theirs to take back by ``code`` until
    ``until``: a lone opener's whole entry and table (``entry``), whose code
    stays reserved for it; or, with no ``entry``, a partner's seat at the
    opener's table, which still holds it while that ``opener`` waits; its
    reclaim pairs the two again at the partner's ``rating``."""
    code: str
    until: float
    entry: Entry | None = None
    opener: int | None = None
    rating: float = 0.0


@dataclass
class Offer:
    """An open table offered to one entry: the table's seats as the server
    described them (``open`` marks a seat the newcomer may take), the seat
    picked for it, and when the offer lapses."""
    code: str
    seats: list[dict]
    pick: int
    expires_at: float
    round_end: bool = False
    # A pair's offer: the two partner seats, the leader's first. Neither
    # member picks; one confirm takes both.
    pair: tuple[int, int] | None = None

    def open_seats(self) -> list[int]:
        return [i for i, s in enumerate(self.seats) if s.get("open")]


@dataclass
class Entry:
    id: str
    seq: int
    members: list[int]            # leader first
    leader: int
    member_ratings: dict[int, float]
    since: float
    front: bool = False
    party_id: str | None = None
    # When this entry starts with bots; None while its switch ("Only tables
    # with people") is on.
    bots_at: float | None = None
    # The entry's table, never None while it is queued: its own, with only
    # it at it, until it sits at a waiting table (``table_id``).
    table: Table | None = field(default=None, repr=False, compare=False)
    # When a member last sent anything at its waiting table (or it sat
    # down): the idle clock.
    active_at: float = 0.0
    # The open table on offer, the remaining bot wait while the timer is
    # paused for that offer, and the open tables this entry waited on that
    # can still be joined (the bar's chip).
    offer: Offer | None = None
    paused: float | None = None
    open_codes: list[str] = field(default_factory=list)
    # A Join is in flight: the entry is neither seated nor started meanwhile.
    claiming: bool = False
    # Asked "still here?" at a table with no timer (``table_here`` answers).
    prompted: bool = False
    # What the entry's panel shows (its own table, an offer, a waiting
    # table) and the process-wide sequence number of its last change: a
    # Start sent against an older panel is refused, so a tap aimed at Join
    # never becomes an irrevocable Start.
    panel_key: tuple = ()
    panel_seq: int = 0
    # The entry's role at its table, (owns the table, its leader), and when
    # it last changed: a tagged tap from before is refused by ``panel_seq``,
    # an untagged one for ROLE_GRACE_SECS (``_check_role``).
    role: tuple = ()
    role_at: float = 0.0
    # "ranked" or "casual" (``queue_join``'s ``mode``).
    mode: str = "ranked"
    # The entry's code while it is queued: alone it is its own table's, and
    # at a waiting table it still leads there. The table's code
    # (``Table.code``) is its opener's when it formed.
    code: str = ""
    # A Duo table's opener still alone: its partner seat (opposite it) is
    # held for the first single who joins by its code, and no stranger
    # sits there. Such an entry opens its own table and never sits at
    # another's, so its code stays the table's.
    hold: bool = False
    # A table Duo's Ready is each member's own: the members who tapped it.
    # The pair is ready (``Table.ready``) once both have; alone, the taps
    # wait for the table the pair sits at. An owner never taps.
    taps: set[int] = field(default_factory=set)

    @property
    def size(self) -> int:
        return len(self.members)

    @property
    def table_id(self) -> str | None:
        """The waiting table it sits at; None while its table is its own."""
        return self.table.id if self.table is not None and self.table.waiting else None

    @property
    def rating(self) -> float:
        return sum(self.member_ratings.values()) / len(self.member_ratings)


@dataclass
class Table:
    """A table before the game: up to four people in fixed seats. Every
    queued entry has one. Alone it is the entry's own, seated where its game
    with bots would put it (one person at 0, a pair or a Duo opener at 0 and
    2); it is a waiting table (``waiting``, in ``Matchmaker.tables``) from
    the moment a second entry sits at it."""
    id: str
    seq: int
    seats: list[int | None] = field(default_factory=lambda: [None] * 4)
    entries: list[Entry] = field(default_factory=list)   # arrival order
    ready: set[str] = field(default_factory=set)          # entry ids that tapped Ready
    seated_at: dict[int, float] = field(default_factory=dict)
    # An opaque token per sitting, fresh each time someone sits down: an
    # opener's move names it, so a move never lands on whoever sat after.
    sit_ids: dict[int, str] = field(default_factory=dict)
    mode: str = "ranked"
    # ``table_chat`` lines, the last CHAT_KEEP: in memory only, never in a
    # log, and the room's first scrollback when the table starts. Each
    # line's sender by line id: it finds the line's seat when an entry's own
    # lines merge into a waiting table, and leaves a line out of the copy of
    # anyone who blocked its sender. It never leaves the matchmaker.
    chat: list[dict] = field(default_factory=list)
    chat_seq: int = 0
    senders: dict[int, int] = field(default_factory=dict)
    # The owner whose Start landed: the table is due at once while that
    # owner still owns it and every connected joiner's Ready still stands.
    # A start held at the room cap keeps it; a Ready taken back, a setting
    # or seat change that clears Readies, or a new owner drops it.
    forced_by: int | None = None
    # The table's code for its whole life: its opener's entry code when it
    # formed. It stays when the opener leaves (``entry_codes`` then maps it
    # to the table's id) and the room takes it when the table starts.
    code: str = ""
    # Allow joiners (off: Play seats no stranger with it and offers it no
    # stranger's table; its code still works) and the starting level
    # (casual only; a ranked table starts at RANKS[0]): the opener's
    # switches, and they outlast the opener.
    allow_joiners: bool = True
    start_level: str = RANKS[0]
    # Bots (one of BOT_LEVELS; casual only, the opener's choice): Standard
    # plays ``server.RELAXED_BOT`` in place of the served bot. Empty takes
    # the mode's default: CASUAL_BOT_LEVEL, or Advanced at a ranked table.
    bot_level: str = ""
    waiting: bool = False

    def __post_init__(self) -> None:
        if not self.bot_level:
            self.bot_level = CASUAL_BOT_LEVEL if self.mode == "casual" else "advanced"

    @property
    def humans(self) -> int:
        return sum(e.size for e in self.entries)

    @property
    def rating(self) -> float:
        rs = [r for e in self.entries for r in e.member_ratings.values()]
        return sum(rs) / len(rs)

    def held_for(self, e: Entry) -> int | None:
        """The seat ``e`` holds for its friend: opposite its opener."""
        if e.hold and e.leader in self.seats:
            return (self.seats.index(e.leader) + 2) % 4
        return None

    def held_seats(self) -> list[int]:
        """Every held seat: at most one, its opener's, since an entry that
        holds a seat opens its own table and never sits at another's."""
        return sorted(s for e in self.entries if (s := self.held_for(e)) is not None)

    def held_seat(self) -> int | None:
        held = self.held_seats()
        return held[0] if held else None

    def free(self, s: int) -> bool:
        return self.seats[s] is None and s not in self.held_seats()

    def places_for(self, e: Entry) -> tuple[int, ...] | None:
        """The seats ``e`` would take: the first free seat in arrival order,
        or for a pair (and a Duo opener with its held seat) the first free
        seat pair of one team. A held seat is never free."""
        if e.size == 1 and not e.hold:
            for s in SEAT_ORDER:
                if self.free(s):
                    return (s,)
            return None
        for pair in PAIR_SEATS:
            if all(self.free(s) for s in pair):
                return pair
        return None

    def timer(self) -> tuple[float, Entry] | None:
        """The table's bot timer and its owner: the earliest ``bots_at`` of
        an entry whose switch is off; None when every switch is on."""
        timed = [e for e in self.entries if e.bots_at is not None]
        if not timed:
            return None
        owner = min(timed, key=lambda e: (e.bots_at, e.seq))
        return owner.bots_at, owner


# ------------------------------------------------------------ connections
class Conn:
    """One websocket as the queue sees it, with its own outbound writer so
    the matcher can message lobby sockets without awaiting them.

    ``adopted`` is set by the server when it seats this socket in a matched
    room: ``(room, seat, gen)``, picked up by the socket's receive loop.
    """

    def __init__(self, ws: Any, user_id: int | None, name: str = "",
                 queue_id: int | None = None, device: str | None = None) -> None:
        self.ws = ws
        self.user_id = user_id
        # The queue's key for this socket (the account, else the guest's
        # device id) and the device key; both server-only.
        self.queue_id = queue_id if queue_id is not None else user_id
        self.device = device
        self.name = name
        self.closed = False
        self.closed_at: float | None = None
        self.in_room = False
        self.adopted: tuple | None = None
        # ``(room, seat)`` while this socket's Join of an open table waits for
        # its handover; set and cleared by the server.
        self.joining: tuple | None = None
        self._queue: asyncio.Queue | None = None
        self._writer: asyncio.Task | None = None

    def push(self, payload: dict) -> None:
        if self.closed:
            return
        if self._queue is None:
            self._queue = asyncio.Queue(maxsize=64)
            self._writer = asyncio.get_running_loop().create_task(self._drain())
        try:
            self._queue.put_nowait(payload)
        except asyncio.QueueFull:
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(payload)
            except asyncio.QueueEmpty:
                pass

    async def _drain(self) -> None:
        assert self._queue is not None
        try:
            while True:
                await self.ws.send_json(await self._queue.get())
        except asyncio.CancelledError:
            raise
        except Exception as error:   # noqa: BLE001 - a dead socket ends its writer
            log.debug("queue writer stopped: %s", error)
            # A later push starts a fresh writer: a queue nothing drains would
            # swallow every queue message from here on while the socket's own
            # replies still flow.
            self._writer, self._queue = None, None

    def close(self, at: float) -> None:
        self.closed, self.closed_at = True, at
        if self._writer is not None:
            self._writer.cancel()
        self._writer, self._queue = None, None


class QueueError(Exception):
    def __init__(self, code: str, message: str, **fields: Any) -> None:
        super().__init__(message)
        self.code, self.message, self.fields = code, message, fields


async def _store_rating(user_id: int) -> float | None:
    store = accounts.STORE
    return await store.run(ratings.current_rating, store, user_id)


# ------------------------------------------------------------- the queue
# (table id, slots, sockets, *, mode, chat): ``mode`` is the entries' mode
# and ``chat`` the table's chat lines (a lone entry's own for a game started alone).
StartRoom = Callable[..., Awaitable[Any]]
# (room code, seat, account, name, socket) -> None when the seat is the
# newcomer's (pending until the handover), else a refusal code.
JoinTable = Callable[[str, int, int, str, Conn], Awaitable[str | None]]
# (room code, the two partner seats, the two accounts, their names, their
# sockets, the account that confirmed) -> as JoinTable, for both at once.
JoinPair = Callable[[str, list[int], list[int], list[str], list[Conn], int],
                    Awaitable[str | None]]


class Matchmaker:
    def __init__(self, *, clock: Callable[[], float] = time.time,
                 rating_of: Callable[[int], Awaitable[float | None]] | None = None,
                 start_room: StartRoom | None = None,
                 room_capacity: Callable[[], bool] | None = None,
                 user_active: Callable[[int], bool] | None = None,
                 room_live: Callable[[str], bool] | None = None,
                 open_tables: Callable[[], list[dict]] | None = None,
                 join_table: JoinTable | None = None,
                 join_pair: JoinPair | None = None,
                 presence: Callable[[], tuple[int, int, int, int]] | None = None,
                 watch: Callable[[int | None], dict | None] | None = None,
                 watch_key: Callable[[], tuple] | None = None,
                 room_back: Callable[[str, int | None, str | None], int | None] | None = None,
                 autorun: bool = True) -> None:
        self.clock = clock
        self.rating_of = rating_of or _store_rating
        self.start_room = start_room
        # Whether the server's room cap admits one more room. It is asked
        # just before a start takes its entries out of the queue, and the
        # start reaches ``start_room``'s insertion with no await between.
        self.room_capacity = room_capacity or (lambda: True)
        self.user_active = user_active or (lambda uid: not accounts.is_deleted(uid))
        # Whether a code names a live room: table codes avoid them.
        self.room_live = room_live or (lambda code: False)
        # The open tables as the server sees them (``{"code", "seats", "mode",
        # "round_end"}``; a seat is ``{"name", "bot", "open", "queue_id",
        # "device", "team"}``), and the server's join of one seat for one
        # queue id.
        self.open_tables = open_tables or (lambda: [])
        self.join_table = join_table
        self.join_pair = join_pair
        # (open tables, connected humans seated at them, ranked tables,
        # casual tables) for the presence line; by default read off
        # ``open_tables`` (seats neither bot nor open count as people).
        self.presence = presence or self._presence_from_open_tables
        # The watch keys one account may hear (``spectate.presence``: tables
        # that can be watched, whether a rerun exists), or None to send none;
        # and what they are read from, so a change of it is sent again.
        self.watch = watch or (lambda uid: None)
        self.watch_key = watch_key or (lambda: ())
        # The seat an account or device left by choice in room ``code`` and
        # may take back there (``server._left_seat_of``), or None.
        self.room_back = room_back or (lambda code, user_id, device: None)
        self.autorun = autorun
        self._task: asyncio.Task | None = None
        self.reset()

    def reset(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None
        self.lobby: dict[Conn, None] = {}         # ordered set of lobby sockets
        self.conns: dict[int, Conn] = {}          # account -> its queue socket
        # Every open socket of a queue id, the queue socket among them.
        self.socks: dict[int, dict[Conn, None]] = {}
        self.entries: dict[str, Entry] = {}
        self.entry_of: dict[int, str] = {}
        self.tables: dict[str, Table] = {}
        self.parties: dict[str, Party] = {}
        self.party_of: dict[int, str] = {}
        # Every queued entry's table code -> entry id: one space with rooms,
        # so a code names one thing and survives into the room.
        self.entry_codes: dict[str, str] = {}
        # Open tables: per account, the tables it waited on (never offered
        # again by themselves), the tables it may never be offered (it joined
        # and left), its queue cooldown, and a Join waiting for its handover
        # (the entry kept to put back in line if the seat is reclaimed).
        self.declined: dict[int, set[str]] = {}
        self.barred: dict[int, set[str]] = {}
        self.cooldowns: dict[int, float] = {}
        self.joining: dict[int, tuple[str, Entry | None]] = {}
        # Duo seats left in the last KEEP_TABLE_SECS, by the leaver's queue id.
        self.kept: dict[int, Kept] = {}
        # Entries told ``server_busy`` while their due start waits for room;
        # forgotten once a start is admitted.
        self.busy_told: set[str] = set()
        self.join_limiter = accounts.RateLimiter(*JOIN_LIMIT)
        self.party_limiter = accounts.RateLimiter(*PARTY_LIMIT)
        self.lookup_limiter = accounts.RateLimiter(*LOOKUP_LIMIT)
        self.move_limiter = accounts.RateLimiter(*MOVE_LIMIT)
        self.chat_limiter = accounts.RateLimiter(*CHAT_LIMIT)
        self._seq = count(1)
        self._panel = count(1)
        self._presence_sent: tuple = (0, 0, 0, 0, 0)
        self._presence_sent_at = -math.inf
        self._last_tick = -math.inf

    # ---------------------------------------------------------- plumbing
    def ensure_running(self) -> None:
        if not self.autorun or (self._task is not None and not self._task.done()):
            return
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(PUMP_INTERVAL)
            try:
                await self.pump()
            except Exception:      # noqa: BLE001 - the queue outlives one bad tick
                log.exception("matchmaking pump failed")
            if (not self.entries and not self.tables and not self.parties and not self.kept
                    and not self.joining and not any(self._presence_sent) and not self.lobby):
                return

    def _live(self, uid: int) -> Conn | None:
        c = self.conns.get(uid)
        return c if c is not None and not c.closed else None

    def _available(self, uid: int) -> bool:
        c = self._live(uid)
        return c is not None and not c.in_room

    def _entry_available(self, e: Entry) -> bool:
        return all(self._available(u) for u in e.members)

    def _send(self, uid: int, payload: dict) -> None:
        c = self._live(uid)
        if c is not None:
            self._push(c, payload)
        if payload.get("type") in MIRRORED:
            self._mirror(uid)

    def _push(self, conn: Conn, payload: dict) -> None:
        """``payload`` to ``conn``; a ``queue_state`` that holds the entry
        is followed by the ``table`` frame of the entry's table."""
        conn.push(payload)
        if (payload.get("type") == "queue_state" and payload.get("queued")
                and not payload.get("elsewhere") and not conn.in_room
                and conn.queue_id is not None):
            e = self._entry(conn.queue_id)
            if e is not None and e.table is not None:
                conn.push(self.table_frame(e.table, conn.queue_id))

    def _others(self, uid: int) -> list[Conn]:
        """The queue id's open lobby sockets other than its queue socket."""
        holder = self.conns.get(uid)
        return [c for c in self.socks.get(uid, ()) if c is not holder
                and not c.closed and not c.in_room]

    def _mirror(self, uid: int) -> None:
        """Every other lobby socket of ``uid`` gets the queue's state for it
        now, so no tab of an account shows a search the server does not hold
        or misses one it does."""
        for c in self._others(uid):
            c.push(self._elsewhere_state(uid))

    def _elsewhere_state(self, uid: int) -> dict:
        """The state a socket that does not hold ``uid``'s entry is shown:
        not queued, or searching elsewhere (no table, offer or controls of
        its own; any queue action from it takes the entry over)."""
        e = self._entry(uid)
        if e is None:
            return self._idle_state(uid)
        return {"type": "queue_state", "queued": True, "elsewhere": True,
                "since": e.since, "count": self.count(), "front": e.front,
                "party_id": e.party_id, "leader": e.leader == uid,
                "bots_at": None, "wait_players": False, "bots_paused": False,
                "table": None, "offer": None, "open_tables": 0}

    def state_for(self, conn: Conn) -> dict:
        """The authoritative ``queue_state`` for one socket (``queue_status``)."""
        uid = conn.queue_id
        if uid is None or conn.in_room:
            return {"type": "queue_state", "queued": False, "count": self.count()}
        if self.conns.get(uid) is conn and not conn.closed:
            return self.queue_state(uid)
        return self._elsewhere_state(uid)

    def _kind(self, uid: int) -> str:
        return "guest" if uid < 0 else "account"

    def _qlog(self, event: str, e: Entry | None = None, *, table_mode: str | None = None,
              **fields: Any) -> None:
        """One queue event; ``e`` adds the entry's kind, size and wait.
        The telemetry row also carries the queue's mode: the entry's, else
        ``table_mode`` (a start or failed start with no single entry)."""
        rec: dict[str, Any] = {"queue": event, "t": round(self.clock(), 1)}
        if e is not None:
            rec.update(who=self._kind(e.leader), size=e.size,
                       wait=round(self.clock() - e.since, 1))
        rec.update(fields)
        rec["queued"] = self.count()
        try:
            qlog.info(json.dumps(rec, separators=(",", ":"), sort_keys=True))
        except Exception:      # noqa: BLE001 - logging never breaks the queue
            pass
        # The same event to the telemetry sink, under the leader's socket sid;
        # ``queue_event`` keeps only its allow-listed fields, so no id leaves.
        conn = self.conns.get(e.leader) if e is not None else None
        mode = e.mode if e is not None else table_mode
        telemetry.queue_event(conn, event, **{k: v for k, v in rec.items()
                                              if k not in ("queue", "t")},
                              **({"mode": mode} if mode is not None and "mode" not in rec else {}))

    def _error(self, conn: Conn, err: QueueError) -> None:
        conn.push({"type": "error", "code": err.code, "message": err.message,
                   **err.fields})

    def _name(self, uid: int) -> str:
        c = self.conns.get(uid)
        return (c.name if c is not None else "") or "Player"

    def _look(self, uid: int) -> str:
        c = self.conns.get(uid)
        return accounts.account_look(c.user_id if c is not None else None,
                                     c.device if c is not None else None)

    def count(self) -> int:
        return sum(e.size for e in self.entries.values())

    def _presence_from_open_tables(self) -> tuple[int, int, int, int]:
        tables = [t for t in self.open_tables() if t.get("seats")]
        ranked = sum(1 for t in tables if t.get("mode", "ranked") == "ranked")
        return len(tables), sum(1 for t in tables for st in t["seats"]
                                if not st.get("bot") and not st.get("open")), ranked, len(tables) - ranked

    def presence_payload(self, user_id: int | None = None) -> dict:
        """Counts only: no names, codes or ids reach an idle Play tab.
        ``tables`` is every open table; ``ranked`` and ``casual`` split it.
        The watch keys are added only for an account that may watch."""
        try:
            tables, playing, ranked, casual = self.presence()
        except Exception:      # noqa: BLE001 - the line is cosmetic; the queue goes on
            log.exception("presence count failed")
            tables, playing, ranked, casual = 0, 0, 0, 0
        out = {"type": "presence", "tables": tables, "playing": playing,
               "waiting": self.count(), "ranked": ranked, "casual": casual}
        try:
            out.update(self.watch(user_id) or {})
        except Exception:      # noqa: BLE001 - the line is cosmetic
            log.exception("watch count failed")
        return out

    def _flush_presence(self) -> None:
        """Every lobby socket hears the presence counts when they change, at
        most once per ``COUNT_DEBOUNCE``."""
        now = self.clock()
        if now - self._presence_sent_at < COUNT_DEBOUNCE:
            return
        p = self.presence_payload()
        try:
            watched = tuple(self.watch_key())
        except Exception:      # noqa: BLE001 - the line is cosmetic
            log.exception("watch count failed")
            watched = ()
        key = (p["tables"], p["playing"], p["waiting"], p["ranked"], p["casual"], *watched)
        if key == self._presence_sent:
            return
        self._presence_sent, self._presence_sent_at = key, now
        for c in list(self.lobby):
            c.push(self.presence_payload(c.user_id) if watched else p)

    def _entry(self, uid: int) -> Entry | None:
        eid = self.entry_of.get(uid)
        return self.entries.get(eid) if eid is not None else None

    def _party(self, uid: int) -> Party | None:
        pid = self.party_of.get(uid)
        return self.parties.get(pid) if pid is not None else None

    def _table(self, e: Entry | None) -> Table | None:
        """The waiting table ``e`` sits at; None while its table is its own."""
        return e.table if e is not None and e.table_id is not None else None

    def table_payload(self, t: Table, uid: int) -> dict:
        """The waiting table as ``uid`` sees it: the four seats in seat order
        (``null`` for an empty one), whose Ready is in, the timer's owner,
        and the joiners whose Ready is out (``_unready``)."""
        mine = self._entry(uid)
        by_user = {u: e for e in t.entries for u in e.members}
        seats: list[dict | None] = []
        for u in t.seats:
            if u is None:
                seats.append(None)
                continue
            e = by_user[u]
            seats.append({"name": self._name(u), "you": u == uid,
                          "ready": self._tapped(t, e, u), "reconnecting": self._live(u) is None,
                          "since": t.seated_at.get(u), "sit": t.sit_ids.get(u), "pair": e.size == 2,
                          "leader": e.leader == u})
        timer = t.timer()
        opener = t.entries[0]
        return {
            "id": t.id, "seats": seats, "code": t.code,
            "opener": t.seats.index(opener.leader), "held_seat": t.held_seat(),
            "held_seats": t.held_seats(),
            "you": t.seats.index(uid) if uid in t.seats else None,
            "timer": (None if timer is None else
                      {"at": timer[0], "name": self._name(timer[1].leader),
                       "you": uid in timer[1].members}),
            "ready": sum(1 for e in t.entries for u in e.members if self._tapped(t, e, u)),
            "of": t.humans,
            "you_ready": mine is not None and self._tapped(t, mine, uid),
            "waiting_for": [self._name(u) for u in self._unready(t) if u != uid],
        }

    def table_frame(self, t: Table, uid: int) -> dict:
        """The ``table`` frame of ``t`` as ``uid`` sees it, alone or at a
        waiting table: the same shape a room in play sends
        (``server.room_table_frame``). Names only, as ``table_payload``."""
        by_user = {u: e for e in t.entries for u in e.members}
        held = t.held_seats()
        shown = (viewer := self.conns.get(uid)) is not None and rings.seen_by(viewer.user_id)
        seats = []
        for s, u in enumerate(t.seats):
            seat = {"seat": s, "team": s % 2, "state": "held" if s in held else "open",
                    "name": None, "you": False, "ready": False, "reconnecting": False,
                    "since": None, "sit": None, "pair": False, "leader": False, "left": False,
                    "look": None}
            if u is not None:
                e = by_user[u]
                seat.update(state="taken", name=self._name(u), look=self._look(u), you=u == uid,
                            ready=self._tapped(t, e, u), reconnecting=self._live(u) is None,
                            since=t.seated_at.get(u), sit=t.sit_ids.get(u),
                            pair=e.size == 2, leader=e.leader == u, **rings.field(self.conns.get(u), shown=shown))
            seats.append(seat)
        mine = by_user.get(uid)
        timer = t.timer()
        return {
            "type": "table", "code": t.code, "phase": "open", "mode": t.mode,
            "you": t.seats.index(uid) if uid in t.seats else None,
            "opener": t.seats.index(t.entries[0].leader), "seats": seats,
            "settings": {"allow_joiners": t.allow_joiners, "start_level": t.start_level,
                         "bot_level": t.bot_level},
            "timers": {"bots": (None if timer is None else
                                {"at": timer[0], "name": self._name(timer[1].leader),
                                 "you": uid in timer[1].members})},
            "your_ready": mine is not None and self._tapped(t, mine, uid),
            "waiting_for": [self._name(u) for u in self._unready(t) if u != uid],
            "chat_log": self._chat_id(t),
        }

    def _tapped(self, t: Table, e: Entry, u: int) -> bool:
        """Whether ``u``'s Ready is in: its own tap in a Duo, else
        its entry's (never while its table is its own)."""
        if e.size == 2:
            return u in e.taps
        return e.id in t.ready

    def _unready(self, t: Table) -> list[int]:
        """The joiners whose Ready is out, shown to the others as
        ``waiting_for`` (a signal; the owner's Start does not wait for it):
        everyone seated at ``t`` but the owner (its first entry's leader)
        who is connected and has not tapped Ready, in arrival order."""
        owner = t.entries[0].leader if t.entries else None
        return [u for e in t.entries for u in e.members
                if u != owner and self._available(u) and not self._tapped(t, e, u)]

    @staticmethod
    def _owns(e: Entry, uid: int) -> bool:
        """``uid`` is its table's owner: the leader of the table's first entry."""
        return e.table is not None and bool(e.table.entries) and e.table.entries[0] is e and e.leader == uid

    def _idle_state(self, uid: int) -> dict:
        """Not queued: with ``cooldown_until`` while a queue cooldown runs,
        so Play can count it down instead of being refused."""
        out = {"type": "queue_state", "queued": False, "count": self.count()}
        until = self.cooldowns.get(uid, 0.0)
        if until > self.clock():
            out["cooldown_until"] = until
        back = self._back(uid)
        if back is not None:
            out["back"] = back
        return out

    def idle_state(self, uid: int | None) -> dict:
        """What a refused Rejoin Duo answers: ``uid``'s ``queue_state``,
        whose ``back`` is there only if a Duo seat still stands."""
        if uid is None:
            return {"type": "queue_state", "queued": False, "count": self.count()}
        return self.queue_state(uid)

    def _idle_news(self, uid: int) -> bool:
        """Whether an idle socket arriving for ``uid`` has a state to hear:
        a cooldown running or a Duo seat to take back."""
        return self.cooldowns.get(uid, 0.0) > self.clock() or self._back(uid) is not None

    def _back(self, uid: int) -> dict | None:
        """The Duo seat ``uid`` left and may take back now, as its idle
        ``queue_state`` carries it (``back``): a kept table or held seat by
        its code (``until`` when the hold ends), else, while its Duo is
        still paired, the seat it left by choice in a casual room the
        server keeps for it (``room``: true, ``seat``; ``room_back``)."""
        if uid in self.entry_of:
            return None
        k = self._kept_back(uid)
        if k is not None:
            return {"code": k.code, "duo": True, "until": k.until}
        code = self.duo_room(uid)
        if not code:
            return None
        c = self.conns.get(uid)
        try:
            seat = self.room_back(code, c.user_id if c is not None else None,
                                  c.device if c is not None else None)
        except Exception:      # noqa: BLE001 - the way back is an offer; the queue goes on
            log.exception("room back lookup failed")
            seat = None
        if seat is None:
            return None
        return {"code": code, "duo": True, "until": None, "room": True, "seat": seat}

    def duo_room(self, uid: int) -> str:
        """The room ``uid``'s standing Duo last started together, or ""."""
        p = self._party(uid)
        return p.room if p is not None and len(p.members) == 2 else ""

    def _revalidate_kept(self) -> None:
        """A partner's kept seat that no longer stands (the held seat taken,
        the opener gone or its game started) is dropped at once, and its
        leaver's Play tab hears that it is gone."""
        for uid, k in list(self.kept.items()):
            if k.entry is not None or self._kept_back(uid) is not None:
                continue
            self.kept.pop(uid, None)
            c = self._live(uid)
            if c is not None and not c.in_room and uid not in self.entry_of:
                c.push(self._idle_state(uid))

    def _kept_back(self, uid: int) -> Kept | None:
        """``uid``'s kept Duo seat while it still stands: its kept table,
        or a partner's seat its opener's table still holds."""
        k = self.kept.get(uid)
        if k is None or k.until <= self.clock() or uid in self.entry_of:
            return None
        if k.entry is not None:
            return k if self.entry_codes.get(k.code) == k.entry.id else None
        host = self._code_entry(k.code)
        if (host is None or host.leader != k.opener or not host.hold or host.size != 1
                or host.claiming or host.table is None or host.table.held_for(host) is None):
            return None
        return k

    @staticmethod
    def _keepable(e: Entry) -> bool:
        """A Duo opener still alone at its own table: its leave keeps it."""
        return e.size == 1 and e.hold and e.table is not None and not e.table.waiting and not e.claiming

    def _keep(self, e: Entry) -> None:
        """``e``, just removed, is kept for its opener: its code stays
        reserved for it, so no new table or room takes the code and a join
        by it finds nothing until the opener is back or the window ends."""
        self.entry_codes[e.code] = e.id
        self.kept[e.leader] = Kept(e.code, self.clock() + KEEP_TABLE_SECS, e)

    def _forget_kept(self, uid: int) -> None:
        k = self.kept.pop(uid, None)
        if (k is not None and k.entry is not None and self.entry_codes.get(k.code) == k.entry.id
                and k.entry.id not in self.entries):
            del self.entry_codes[k.code]

    def _restore(self, uid: int, k: Kept) -> Entry:
        """The opener back at its kept table: the same entry, code,
        settings and chat, the partner seat held, its bot wait new."""
        e = k.entry
        assert e is not None
        del self.kept[uid]
        now = self.clock()
        e.since = e.active_at = now
        e.prompted, e.claiming, e.front = False, False, False
        e.offer, e.paused, e.open_codes = None, None, []
        e.taps.clear()
        if e.bots_at is not None:
            e.bots_at = now + BOT_FILL_SECS
        self._enlist(e)
        self._qlog("join", e, mode=e.mode, by_code=True, duo=True, back=True)
        return e

    def _rejoin(self, conn: Conn, uid: int, code: str) -> bool:
        """Rejoin Duo by ``code``: the kept Duo table back as it was, or the
        held partner seat at the same opener's table, pairing the two again.
        Anything else (a seat taken since, a window run out, another code)
        joins nothing: the socket hears its idle state, with no offer left
        and no error, and its Play tab is Play again."""
        if conn.closed or conn.in_room:
            return False
        k = self._kept_back(uid)
        if k is None or not code or k.code != code:
            conn.push(self._idle_state(uid))
            return False
        if k.entry is not None:
            e = self._restore(uid, k)
            self.seat_waiting()
            self._offer_open_tables(self.clock(), quiet={e.id})
            if e.table_id is None:
                self._send_state(e)
            self._send_chat_history(e.table, [uid])
            return True
        host = self._code_entry(code)
        assert host is not None
        try:
            self._check_room_for(host, [uid])
        except QueueError:
            conn.push(self._idle_state(uid))
            return False
        self.kept.pop(uid, None)
        self.declined.pop(uid, None)
        self._pair_up(host, uid, k.rating)
        return True

    def _expire_kept(self, now: float) -> None:
        """A kept seat past its window is gone; its leaver's Play tab hears it."""
        for uid, k in list(self.kept.items()):
            if k.until > now:
                continue
            self._forget_kept(uid)
            c = self._live(uid)
            if c is not None and not c.in_room and uid not in self.entry_of:
                c.push(self._idle_state(uid))

    def room_closed(self, code: str) -> None:
        """The server unregistered room ``code``: its bars go now, before
        the code can be drawn again, so the next room with that code is a
        new table to everyone."""
        for uid, codes in list(self.barred.items()):
            codes.discard(code)
            if not codes:
                del self.barred[uid]

    def _prune_bars(self, now: float) -> None:
        """A backstop for ``room_closed``: a bar holds only while its room is
        live (an open table counts, since it is a room). A cooldown past its
        end reads as no cooldown, so it is dropped."""
        if self.barred:
            open_codes: set[str] | None = None
            for uid, codes in list(self.barred.items()):
                for code in list(codes):
                    if self.room_live(code):
                        continue
                    if open_codes is None:
                        open_codes = {t["code"] for t in self.open_tables()}
                    if code not in open_codes:
                        codes.discard(code)
                if not codes:
                    del self.barred[uid]
        for uid, until in list(self.cooldowns.items()):
            if until <= now:
                del self.cooldowns[uid]

    def queue_state(self, uid: int) -> dict:
        e = self._entry(uid)
        if e is None:
            return self._idle_state(uid)
        t = e.table
        return {"type": "queue_state", "queued": True, "since": e.since,
                "panel_seq": self._panel_seq(e),
                **({"start_held": True} if t.forced_by == uid else {}),
                "still_here_until": (e.active_at + TABLE_IDLE_SECS + STILL_HERE_SECS
                                     if e.prompted and t.waiting else None),
                "count": self.count(), "front": e.front,
                "party_id": e.party_id, "leader": e.leader == uid,
                "bots_at": e.bots_at,
                "wait_players": e.bots_at is None and e.paused is None,
                "bots_paused": e.paused is not None,
                "table": self.table_payload(t, uid) if t.waiting else None,
                "offer": self._offer_payload(e.offer, uid, e) if e.offer is not None else None,
                "open_tables": len(e.open_codes), "mode": e.mode,
                "duo": e.hold or e.size == 2,
                "held_seat": t.held_for(e) if e.hold else t.held_seat(),
                "duo_ready": len(e.taps) if e.size == 2 else None,
                "you_ready": self._tapped(t, e, uid),
                # your table's code and settings, alone or at a waiting table
                "code": t.code, "allow_joiners": t.allow_joiners,
                "start_level": t.start_level, "bot_level": t.bot_level,
                "opener": t.entries[0].leader == uid}

    @staticmethod
    def _opener(e: Entry) -> Entry:
        """The first arrival at ``e``'s table: ``e`` itself while alone."""
        return e.table.entries[0]

    def _panel_seq(self, e: Entry) -> int:
        """The entry's panel sequence number, advanced when what its panel
        shows changes kind or target (own table, an offer of one room, a
        waiting table), and on a Duo's own table when the partner taps or
        takes back Ready, since the leader's Start with bots waits for it;
        re-renders of the same panel keep it."""
        t = self._table(e)
        role = (e.table is not None and bool(e.table.entries) and e.table.entries[0] is e, e.leader)
        if role != e.role:
            # gaining the table, or a new leader, turns a Ready into a Start:
            # an untagged tap from before (table_start_now included) must not
            # land as one
            if e.role and ((role[0] and not e.role[0]) or role[1] != e.role[1]):
                e.role_at = self.clock()
            e.role = role
        key: tuple = (("table", t.id, role) if t is not None
                      else ("offer", e.offer.code) if e.offer is not None
                      else ("own", self._partner_ready(e), role))
        if key != e.panel_key:
            e.panel_key, e.panel_seq = key, next(self._panel)
        return e.panel_seq

    @staticmethod
    def _partner_ready(e: Entry) -> bool:
        """A pair whose partner (the member who is not its leader) has
        tapped Ready."""
        return e.size == 2 and set(e.members) - {e.leader} <= e.taps

    def _check_panel(self, e: Entry, msg: dict, role_dependent: bool = False) -> None:
        """Refuse a tap sent against a panel the entry no longer shows. A
        message without ``panel_seq`` (an older client) is not checked,
        except a role-dependent one (Ready from a joiner, Start from an
        owner) that an owner sends within ROLE_GRACE_SECS of gaining the
        table or a new leader."""
        sent = msg.get("panel_seq")
        if sent is None or isinstance(sent, bool) or not isinstance(sent, int):
            self._panel_seq(e)                # refreshes the role
            # only an owner's tap is a Start; a joiner's is a Ready either way
            if (role_dependent and e.role and e.role[0] and e.role_at
                    and self.clock() - e.role_at < ROLE_GRACE_SECS):
                self._send_state(e)
                raise QueueError("panel_changed", "Your table changed. Look again before you tap.")
            return
        if sent != self._panel_seq(e):
            self._send_state(e)
            raise QueueError("panel_changed", "Your table changed. Look again before you tap.")

    def _offer_payload(self, o: Offer, uid: int | None = None, e: Entry | None = None) -> dict:
        """The offer as ``uid`` sees it: for a pair, ``pick`` is its own seat
        and ``partner`` the other member's."""
        out = {"room": o.code, "pick": o.pick, "expires_at": o.expires_at,
               "round_end": o.round_end, "partner": None,
               "seats": [{"name": s.get("name") or "Player", "bot": bool(s.get("bot")),
                          "open": bool(s.get("open"))} for s in o.seats]}
        if o.pair is not None and e is not None and uid in e.members:
            mine = o.pair[e.members.index(uid)]
            other = next(u for u in e.members if u != uid)
            out["pick"] = mine
            out["partner"] = {"seat": o.pair[1 - e.members.index(uid)], "name": self._name(other)}
        return out

    def _send_state(self, e: Entry) -> None:
        for u in e.members:
            self._send(u, self.queue_state(u))

    def _send_table(self, t: Table) -> None:
        for e in t.entries:
            self._send_state(e)

    def _remove(self, e: Entry, reason: str = "left") -> None:
        """Take ``e`` out of the queue, freeing its seats at a waiting table
        (nobody moves). The table's others and the members' other lobby
        sockets are told; ``e``'s own queue sockets are the caller's to tell."""
        held = self.entries.get(e.id) is e
        self._unseat(e)
        self.entries.pop(e.id, None)
        if self.entry_codes.get(e.code) == e.id:
            del self.entry_codes[e.code]
        for u in e.members:
            if self.entry_of.get(u) == e.id:
                del self.entry_of[u]
        if e.party_id in self.parties:
            self.parties[e.party_id].idle_since = self.clock()
        if held:
            self._qlog("leave", e, reason=reason)
        for u in e.members:
            self._mirror(u)

    def _unseat(self, e: Entry) -> None:
        """``e`` leaves its waiting table; its own table needs nothing."""
        t = self._table(e)
        if t is None:
            return
        e.table = None
        owned = bool(t.entries) and t.entries[0] is e
        t.entries = [o for o in t.entries if o is not e]
        t.ready.discard(e.id)
        t.forced_by = None
        if owned and t.entries:
            # the next arrival owns the table now: its leader has no Ready,
            # and a Duo partner's own Ready stays; its idle clock starts at
            # the handover, so a quiet joiner is asked before it is dropped
            heir = t.entries[0]
            t.ready.discard(heir.id)
            heir.taps.discard(heir.leader)
            heir.active_at, heir.prompted = self.clock(), False
        for s, u in enumerate(t.seats):
            if u in e.members:
                t.seats[s] = None
                t.seated_at.pop(u, None)
                t.sit_ids.pop(u, None)
        left = list(t.entries)
        if self.entry_codes.get(t.code) == e.id:
            # the table's code outlives its opener's seat
            self.entry_codes[t.code] = t.id
        if len(left) <= 1:
            # One entry left is alone again: back to its own bar and timer,
            # at a table of its own under the table's code, so a link to the
            # table still finds it. Its own table starts with no chat.
            self._drop_table(t)
            for o in left:
                self._adopt_code(o, t.code)
                self._own_table(o, like=t)
            t.entries, t.ready = [], set()
        for o in left:
            self._send_state(o)

    def _drop_table(self, t: Table) -> None:
        """``t`` is no longer a waiting table; a code it held goes with it."""
        self.tables.pop(t.id, None)
        t.waiting = False
        if self.entry_codes.get(t.code) == t.id:
            del self.entry_codes[t.code]

    def _own_table(self, e: Entry, like: Table | None = None) -> Table:
        """A fresh table of ``e``'s own under its code, with the settings of
        ``like`` (the table it comes from, if any) and no chat."""
        t = Table(id=secrets.token_hex(6), seq=0, mode=e.mode, code=e.code)
        if like is not None:
            t.allow_joiners, t.start_level = like.allow_joiners, like.start_level
            t.bot_level = like.bot_level
        e.table = t
        self._seat_alone(t, e)
        return t

    @staticmethod
    def _seat_alone(t: Table, e: Entry) -> None:
        """``e`` alone at its own table, where its game with bots seats it."""
        t.entries, t.seats = [e], [None] * 4
        t.seated_at.clear()
        t.sit_ids.clear()
        for s, u in zip(t.places_for(e) or (), e.members):
            t.seats[s] = u

    def _adopt_code(self, e: Entry, code: str) -> None:
        """``e``, alone again, keeps its table's ``code`` as its own; the
        code it had before it sat names nothing now."""
        if not code or e.code == code or self.entries.get(e.id) is not e:
            return
        if self.entry_codes.get(e.code) == e.id:
            del self.entry_codes[e.code]
        e.code = code
        self.entry_codes[code] = e.id

    def _push_presence(self, conn: Conn) -> None:
        """A socket arriving in the lobby hears the counts at once, unless
        they are all zero (the line then reads as nobody playing)."""
        p = self.presence_payload(conn.user_id)
        if p["tables"] or p["playing"] or p["waiting"] or p.get("watch") or p.get("rerun"):
            conn.push(p)

    # ------------------------------------------------------- connections
    def connect(self, conn: Conn) -> None:
        """A new socket: it is a lobby socket, and when its account's queue
        socket is gone it becomes the queue socket and gets the state back."""
        self.lobby[conn] = None
        self._push_presence(conn)
        self.ensure_running()
        uid = conn.queue_id
        if uid is None:
            return
        self.socks.setdefault(uid, {})[conn] = None
        holder = self._live(uid)
        if holder is None:
            self._keep_name(conn, uid)
            self.conns[uid] = conn
            self._resync(uid)
        elif (uid in self.entry_of and uid not in self.joining and not holder.in_room
              and conn.device is not None and holder.device == conn.device):
            # The same browser or app on a new socket (its old one may be
            # half-open and never close): the entry follows the new one.
            self._bind(conn, uid)
            self._resync(uid)
        elif uid in self.entry_of:
            conn.push(self._elsewhere_state(uid))
        if uid not in self.entry_of and self._idle_news(uid):
            conn.push(self._idle_state(uid))     # a page opened mid-cooldown counts it down

    def disconnect(self, conn: Conn) -> None:
        conn.close(self.clock())
        self.lobby.pop(conn, None)
        uid = conn.queue_id
        socks = self.socks.get(uid) if uid is not None else None
        if socks is not None:
            socks.pop(conn, None)
            if not socks:
                del self.socks[uid]
        if uid is not None and self.conns.get(uid) is conn:
            t = self._table(self._entry(uid))
            if t is not None:          # the others see the seat reconnecting
                self._send_table(t)

    def signed_in(self, guest: int, account: int) -> None:
        """The guest on a device (queue id ``guest``) signed in there as
        ``account``: the guest's search, waiting-table seat and pair end as
        an ordinary leave of that person, so the table and the partner are
        told and nothing is rated, and the account starts with none of
        them. A cooldown or bar the guest earned carries to the account. A
        guest that reconnects as a guest keeps its place; this is not
        called for it."""
        self._forget_kept(guest)
        p = self._party(guest)
        e = self._entry(guest)
        if e is not None and e.size == 2:
            self._split(e, guest, "signed_in")
            p, e = None, None
        if e is not None:
            self._remove(e, "signed_in")
            self._send_state(e)
        if p is not None:
            self._close_party(p, guest)
        until = self.cooldowns.get(guest, 0.0)
        if until > self.cooldowns.get(account, 0.0):
            self.cooldowns[account] = until
        if self.barred.get(guest):
            self.barred.setdefault(account, set()).update(self.barred[guest])

    def enter_room(self, conn: Conn) -> None:
        """The socket is joining or holds a seat: no longer a lobby socket,
        and never seated by the matcher while it is in a room."""
        conn.in_room = True
        self.lobby.pop(conn, None)

    def leave_for_room(self, conn: Conn) -> None:
        """The socket took a seat in some other room: its queue entry goes,
        and its seat at a waiting table is free."""
        uid = conn.queue_id
        if uid is None or self.conns.get(uid) is not conn:
            return
        e = self._entry(uid)
        if e is None:
            return
        if e.size == 2:
            self._split(e, uid, "in_room")
            return
        self._remove(e, "in_room")
        for u in e.members:
            payload = {"type": "queue_removed", "reason": "in_room",
                       "cooldown_until": None}
            if e.size == 2:
                payload["by"] = self._name(uid)
            self._send(u, payload)

    def return_to_lobby(self, conn: Conn) -> None:
        if conn.closed or not conn.in_room:
            return
        conn.in_room = False
        self.lobby[conn] = None
        self._push_presence(conn)
        self.ensure_running()
        uid = conn.queue_id
        if uid is not None and self._live(uid) is None:
            self._keep_name(conn, uid)
            self.conns[uid] = conn
            self._resync(uid)
        elif uid is not None and self.conns.get(uid) is not conn and uid in self.entry_of:
            conn.push(self._elsewhere_state(uid))
        if uid is not None and uid not in self.entry_of and self._idle_news(uid):
            conn.push(self._idle_state(uid))

    def _bind(self, conn: Conn, uid: int, *, stopping: bool = False) -> None:
        """The socket that last spoke for an account is its queue socket; a
        replaced live socket is told it no longer holds the entry, whether
        the new one is on another device (``by``) and whether it stopped
        the search (``stopped``)."""
        old = self.conns.get(uid)
        if old is conn:
            return
        self._keep_name(conn, uid)
        self.conns[uid] = conn
        if old is not None and not old.closed and uid in self.entry_of:
            same = old.device is not None and old.device == conn.device
            old.push({"type": "queue_state", "queued": False,
                      "count": self.count(), "replaced": True,
                      "by": "window" if same else "device",
                      **({"stopped": True} if stopping else {})})

    def _keep_name(self, conn: Conn, uid: int) -> None:
        """A guest's name lives on its socket and arrives with its next queue
        message; a reloaded page's socket carries none yet, so it keeps the
        name the person's table already shows rather than reading as
        "Player"."""
        old = self.conns.get(uid)
        if not conn.name and old is not None and old.name:
            conn.name = old.name

    def _resync(self, uid: int) -> None:
        p = self._party(uid)
        if p is not None:
            self._send(uid, self._party_payload(p, uid))
        e = self._entry(uid)
        if e is None:
            return
        t = e.table
        if t.waiting:                  # back from reconnecting: everyone sees it
            self._send_table(t)
        else:
            self._send(uid, self.queue_state(uid))
        self._send_chat_history(t, [uid])

    def renamed(self, uid: int, name: str) -> None:
        """The account's name changed (its sockets' ``name`` already is the
        new one): its pair and waiting table show it from now on."""
        p = self._party(uid)
        if p is not None and uid in p.names:
            p.names[uid] = name
            self._send_party(p)
        e = self._entry(uid)
        if e is not None and e.table is not None:
            self._send_table(e.table)

    # ---------------------------------------------------------- messages
    async def handle(self, conn: Conn, msg: dict, queue_id: int | None) -> None:
        """``queue_id`` is the socket's queue id: an account, or a guest's
        negative id; None (no device key, or a deleted account) is refused."""
        t = msg.get("type")
        if t == "queue_status":
            # Read-only: what the queue holds for this socket, never a bind.
            self._push(conn, self.state_for(conn))
            return
        try:
            if queue_id is None:
                raise QueueError("signed_in_only",
                                 "This connection can't queue; reload the page.")
            if conn.in_room and t not in IN_ROOM_MESSAGES:
                raise QueueError("in_room", "Leave the room before queueing.")
            now = self.clock()
            e = self._entry(queue_id)
            answered = False
            if e is not None and e.table_id is not None:
                e.active_at = now          # any message from the table is a tap
                answered, e.prompted = e.prompted, False
            if t == "queue_join":
                if not self.join_limiter.allow(str(queue_id), now):
                    raise QueueError("rate_limited", "Too many requests; wait a minute.")
                self._bind(conn, queue_id)
                await self._join(conn, queue_id, msg)
            elif t == "party_leave":
                if not self.party_limiter.allow(str(queue_id), now):
                    raise QueueError("rate_limited", "Too many requests; wait a minute.")
                self._bind(conn, queue_id)
                self._party_leave(queue_id)
            else:
                self._bind(conn, queue_id, stopping=t == "queue_leave")
                if t == "queue_leave":
                    self._leave(queue_id)
                elif t == "queue_start_bots" and e is not None and self._table(e) is not None \
                        and self._owns(e, queue_id):
                    # the owner's Start with bots at a waiting table
                    self._check_panel(e, msg, role_dependent=True)
                    await self._table_start_now(queue_id)
                elif t == "table_start" or (t == "queue_start_bots" and self._table(e) is not None):
                    # a joiner's Start with bots at a table is its Ready; an
                    # owner's table_start is its Start
                    if e is not None:
                        self._check_panel(e, msg, role_dependent=True)
                    await self._table_start(queue_id)
                elif t == "table_unready":
                    self._table_unready(queue_id)
                elif t == "queue_start_bots":
                    # alone it is the owner's Start; sent a moment ago from a
                    # table, it may have been a joiner's Ready
                    if e is not None:
                        self._check_panel(e, msg, role_dependent=True)
                    await self._start_bots(queue_id)
                elif t == "table_start_now":
                    if e is not None:
                        self._check_panel(e, msg, role_dependent=True)
                    await self._table_start_now(queue_id)
                elif t == "table_move":
                    if not self.move_limiter.allow(str(queue_id), now):
                        raise QueueError("rate_limited", "Too many requests; wait a minute.")
                    self._table_move(queue_id, msg)
                elif t == "table_here":
                    if e is None or e.table_id is None:
                        raise QueueError("not_seated", "You are not at a waiting table.")
                    answered = True
                elif t == "table_chat":
                    if not self.chat_limiter.allow(str(queue_id), now):
                        raise QueueError("rate_limited", "Too many messages; wait a minute.")
                    self._table_chat(queue_id, msg)
                elif t in ("table_allow_joiners", "table_start_level", "table_bot_level"):
                    if not self.move_limiter.allow(str(queue_id), now):
                        raise QueueError("rate_limited", "Too many requests; wait a minute.")
                    await self._table_setting(queue_id, {"table_allow_joiners": "allow",
                                                         "table_start_level": "level",
                                                         "table_bot_level": "bots"}[t], msg)
                elif t in ("queue_wait_players", "queue_allow_bots"):
                    self._set_bot_fill(queue_id, t == "queue_allow_bots")
                elif t == "open_table_join":
                    if e is not None:
                        self._check_panel(e, msg)
                    await self._open_join(conn, queue_id, msg)
                elif t == "open_table_wait":
                    self._open_wait(queue_id)
                elif t == "open_table_show":
                    self._open_show(queue_id, msg)
            if answered and e is not None and self.entries.get(e.id) is e:
                self._send_state(e)        # the "still here?" prompt is gone
        except QueueError as err:
            self._error(conn, err)
        self.ensure_running()

    async def _join(self, conn: Conn, uid: int, msg: dict) -> None:
        # ``code``: a friend's waiting table (its link or typed code). The
        # code decides the mode and the settings; the joiner sits there
        # whatever its Allow joiners, rating window or the table's says.
        code = normalize_code(msg.get("code")) if msg.get("code") is not None else ""
        if uid in self.entry_of:              # already queued: this socket holds it now
            if code and not self._at_code(self._entry(uid), code):
                raise QueueError("in_queue", "Cancel your search before joining a table.")
            self._resync(uid)
            return
        if msg.get("rejoin") is True:
            # Rejoin Duo: only the kept seat it was offered, else nothing
            if self._rejoin(conn, uid, code):
                await self._start_due()
            return
        host = self._code_host(code, uid) if code else None
        # absent is ranked: an older client knows only the ranked queue
        mode = host.mode if host is not None else msg.get("mode", "ranked")
        if mode not in MODES:
            raise QueueError("bad_mode", "Pick Ranked or Casual.")
        allow, level, bots = True, RANKS[0], ""
        if host is None:
            allow = msg.get("allow_joiners", True)
            if not isinstance(allow, bool):
                raise QueueError("bad_setting", "Allow joiners is on or off.")
            level = msg.get("start_level", RANKS[0])
            if level not in RANKS:
                raise QueueError("bad_start_level", "Unknown starting level.")
            if mode == "ranked" and level != RANKS[0]:
                raise QueueError("ranked_level_fixed", RANKED_LEVEL)
            bots = msg.get("bot_level", CASUAL_BOT_LEVEL if mode == "casual" else "advanced")
            if bots not in BOT_LEVELS:
                raise QueueError("bad_setting", "Bots is Beginner, Standard or Advanced.")
            if mode == "ranked" and bots != "advanced":
                raise QueueError("ranked_bots_fixed", RANKED_BOTS)
        # ``duo``: open your own table with the partner seat held. A code
        # join sits at the code's table, so it ignores ``duo``.
        duo = msg.get("duo", False)
        if not isinstance(duo, bool):
            raise QueueError("bad_setting", "Duo is on or off.")
        duo = duo and host is None
        want = msg.get("party_id")
        party = self._party(uid)
        members, pid = [uid], None
        if party is not None and len(party.members) == 2:
            if want is not None and want != party.id:
                raise QueueError("bad_party", "That is not your Duo.")
            if party.leader != uid:
                raise QueueError("not_leader", "Only your Duo's leader can search.")
            members, pid = list(party.members), party.id
        elif want is not None:
            raise QueueError("bad_party", "Your friend has not joined yet.")
        for m in members:
            if m != uid and not self._available(m):
                raise QueueError("partner_unavailable", "Your partner is not in the lobby.")
        until = max((self.cooldowns.get(m, 0.0) for m in members), default=0.0)
        if until > self.clock():
            left = math.ceil(until - self.clock())
            raise QueueError("cooldown", f"You left a table you joined. Play again in "
                             f"{left // 60}:{left % 60:02d}.", cooldown_until=until)
        member_ratings = {}
        for m in members:
            r = await self.rating_of(m) if m > 0 else ratings.GUEST_RATING
            member_ratings[m] = float(r) if r is not None else accounts.START_RATING
        # Re-check everything the awaits could have changed.
        if any(m in self.entry_of for m in members):
            self._resync(uid)
            return
        if conn.closed or conn.in_room:
            return
        if pid is not None and (self.party_of.get(uid) != pid
                                or self.parties[pid].members != members):
            raise QueueError("party_changed", "Your Duo changed; try again.")
        if host is not None:
            host = self._code_host(code, uid)
            self._check_room_for(host, members)
            if host.hold and len(members) == 1:
                self.declined.pop(uid, None)
                self._forget_kept(uid)
                self._pair_up(host, uid, member_ratings[uid])
                await self._start_due()
                return
        # A fresh Play forgets the tables its members waited on: Keep looking
        # holds for one search, not for the life of the process. Tables they
        # joined and left (``barred``) stay barred.
        for m in members:
            self.declined.pop(m, None)
            self._forget_kept(m)
        since = self.clock()
        hold = duo and len(members) == 1
        e = Entry(id=secrets.token_hex(6), seq=next(self._seq), members=members,
                  leader=uid, member_ratings=member_ratings, since=since,
                  party_id=pid, bots_at=since + BOT_FILL_SECS, mode=mode, hold=hold)
        e.table = Table(id=secrets.token_hex(6), seq=0, mode=mode,
                        allow_joiners=allow, start_level=level, bot_level=bots)
        self._enlist(e)
        self._qlog("join", e, mode=mode, by_code=host is not None,
                   **({"duo": True} if hold else {}))
        if host is not None:
            self._sit_with(host, e, since)
        self.seat_waiting()
        self._offer_open_tables(self.clock(), quiet={e.id})
        if e.table_id is None:
            self._send_state(e)
        await self._start_due()

    def _pair_up(self, host: Entry, uid: int, rating: float) -> None:
        """The first single to join a Duo table by its code takes the held
        seat: the two become one paired entry, a table Duo underneath, and
        from here on are seated, matched, started and rated as a pair."""
        now = self.clock()
        own = self._party(uid)
        if own is not None:
            self._close_party(own, None)
        p = Party(id=secrets.token_hex(6), leader=host.leader,
                  members=[host.leader, uid],
                  names={host.leader: self._name(host.leader), uid: self._name(uid)},
                  idle_since=now)
        self.parties[p.id] = p
        for m in p.members:
            self.party_of[m] = p.id
        t = host.table
        held = t.held_for(host)
        assert held is not None
        host.members.append(uid)
        host.member_ratings[uid] = rating
        host.hold, host.party_id = False, p.id
        self.entry_of[uid] = host.id
        t.ready.discard(host.id)       # the owner has no Ready; the partner taps its own
        self._qlog("join", host, mode=host.mode, by_code=True, duo=True)
        t.seats[held] = uid
        t.seated_at[uid] = now
        t.sit_ids[uid] = secrets.token_hex(6)
        self._send_table(t)
        self._send_chat_history(t, [uid])
        self._send_party(p)
        self.seat_waiting()
        self._offer_open_tables(self.clock())
        self._revalidate_kept()

    def _split(self, e: Entry, uid: int, reason: str) -> None:
        """``uid`` leaves its table Duo before the game: the Duo ends and
        the other keeps its seat and its code, and nobody moves. A partner's
        leave holds its seat again for the opener at a table the opener
        opened; at another's table the opener stays on as a single with
        nothing held, since a held seat and its invite code reach the room
        only as its opener's. The opener's leave makes the partner the
        opener, with no seat held."""
        stay = next(u for u in e.members if u != uid)
        t = e.table
        for s, u in enumerate(t.seats):
            if u == uid:
                t.seats[s] = None
        t.seated_at.pop(uid, None)
        t.sit_ids.pop(uid, None)
        t.ready.discard(e.id)
        e.members = [stay]
        e.taps.clear()
        rating = e.member_ratings.pop(uid, ratings.GUEST_RATING)
        if self.entry_of.get(uid) == e.id:
            del self.entry_of[uid]
        e.hold = uid != e.leader and t.entries[0] is e
        if e.hold and reason in ("leave", "party_leave", "away"):
            self._forget_kept(uid)
            self.kept[uid] = Kept(t.code, self.clock() + KEEP_TABLE_SECS,
                                  opener=stay, rating=rating)
        e.leader = stay
        if not t.waiting:
            self._seat_alone(t, e)     # its own table seats the one left at 0
        p = self.parties.get(e.party_id) if e.party_id is not None else None
        e.party_id = None
        self._qlog("leave", None, who=self._kind(uid), size=1, reason=reason, duo=True,
                   table_mode=e.mode)
        if p is not None:
            self._close_party(p, uid)
        self._send(uid, self.queue_state(uid))
        self._send_table(t)
        self.seat_waiting()
        self._offer_open_tables(self.clock())

    def _code_entry(self, code: str) -> Entry | None:
        """The queued entry whose table ``code`` names: the entry itself,
        or for a waiting table that kept a departed opener's code, the
        table's opener now."""
        key = self.entry_codes.get(code, "")
        e = self.entries.get(key)
        if e is not None:
            return e
        t = self.tables.get(key)
        return t.entries[0] if t is not None and t.entries else None

    def _at_code(self, e: Entry | None, code: str) -> bool:
        """Whether ``e`` is already at the table ``code`` names."""
        host = self._code_entry(code)
        return e is not None and host is not None and host.table is e.table

    def _code_host(self, code: str, uid: int) -> Entry:
        """The queued entry whose table ``code`` names."""
        host = self._code_entry(code)
        if host is None:
            raise QueueError("table_not_found", "No table has that code.")
        if uid in host.members:
            raise QueueError("own_table", "That is your own table's code.")
        if host.claiming:
            raise QueueError("table_closed", "That table is no longer open.")
        return host

    def _check_room_for(self, host: Entry, members: list[int]) -> None:
        """The host's table has places for ``members`` and none of their
        devices sits there already."""
        t = host.table
        held = set(t.held_seats())
        free = {s for s in range(4) if t.seats[s] is None and s not in held}
        if host.hold and len(members) == 1:
            fits = True                # the first single by its code takes the held seat
        else:
            fits = (bool(free) if len(members) == 1
                    else any(a in free and b in free for a, b in PAIR_SEATS))
        if not fits:
            raise QueueError("table_full", "That table is full.")
        mine = {c.device for u in members
                if (c := self.conns.get(u)) is not None and c.device is not None}
        if mine & self._table_devices(t):
            raise QueueError("same_device", SAME_DEVICE)

    def _sit_with(self, host: Entry, e: Entry, now: float) -> None:
        """Seat ``e`` at the host's table, opening it when the host is alone."""
        t = host.table
        if not t.waiting:
            self._open(t, now)
        self._sit(t, e, now)
        self._send_table(t)

    async def _table_setting(self, uid: int, kind: str, msg: dict) -> None:
        """Change your table's Allow joiners, or its starting level or
        Bots (casual only): the opener's switches, and only its
        leader's. Every entry at the table takes the change."""
        e = self._entry(uid)
        if e is None:
            raise QueueError("not_queued", "Queue first.")
        if kind == "allow" and (self._opener(e) is not e or e.leader != uid):
            raise QueueError("not_opener", "Only the table's opener sets Allow joiners.")
        if e.leader != uid:
            raise QueueError("not_leader", "Only your Duo's leader can change this.")
        t = e.table
        if kind == "allow":
            on = msg.get("on")
            if not isinstance(on, bool):
                raise QueueError("bad_setting", "Allow joiners is on or off.")
            t.allow_joiners = on
        elif kind == "bots":
            if self._opener(e) is not e:
                raise QueueError("not_opener", "Only the table's opener sets Bots.")
            if e.mode == "ranked":
                raise QueueError("ranked_bots_fixed", RANKED_BOTS)
            bots = msg.get("level")
            if bots not in BOT_LEVELS:
                raise QueueError("bad_setting", "Bots is Beginner, Standard or Advanced.")
            if bots != t.bot_level and t.waiting:
                t.ready.clear()         # a Ready agreed to the other bots
                t.forced_by = None
                for o in t.entries:
                    o.taps.clear()
            t.bot_level = bots
        else:
            o = self._opener(e)
            if o is not e:
                raise QueueError("not_opener", "Only the table's opener sets the starting level.")
            if e.mode == "ranked":
                raise QueueError("ranked_level_fixed", RANKED_LEVEL)
            level = msg.get("start_level")
            if level not in RANKS:
                raise QueueError("bad_start_level", "Unknown starting level.")
            if level != t.start_level and t.waiting:
                t.ready.clear()         # a Ready agreed to the old level
                t.forced_by = None
                for o in t.entries:
                    o.taps.clear()
            t.start_level = level
        self._send_table(t)
        if kind == "allow":
            self.seat_waiting()
            self._offer_open_tables(self.clock())
            await self._start_due()

    def _leave(self, uid: int) -> None:
        e = self._entry(uid)
        if e is None:
            self._forget_kept(uid)     # Leave Duo gives a kept Duo seat up
            self._send(uid, self.queue_state(uid))
            return
        if e.size == 2:
            self._split(e, uid, "leave")
            return
        keep = self._keepable(e)
        self._remove(e, "leave")
        if keep:
            self._keep(e)
        self._send_state(e)

    def _set_bot_fill(self, uid: int, allow: bool) -> None:
        """Turn the entry's bot timer off ("Only tables with people") or back
        on, due ``BOT_FILL_SECS`` from now. The entry keeps its wait, its
        window, its place in line and its seat; at a table the table's timer
        may change owner, so everyone there is told."""
        e = self._entry(uid)
        if e is None:
            raise QueueError("not_queued", "Queue first.")
        if e.leader != uid:
            raise QueueError("not_leader", "Only your Duo's leader can change this.")
        if allow:
            if e.bots_at is None and e.paused is None:
                e.bots_at = self.clock() + BOT_FILL_SECS
        else:
            e.bots_at, e.paused = None, None
        self._send_table(e.table)

    async def _table_start(self, uid: int) -> None:
        """A joiner's Ready at its table. ``table_unready`` takes it back,
        and so do a change of the starting level and an opener's move of
        the entry; a newcomer does not. The owner has no Ready: an older
        page's Start from it is the owner's Start, with the same
        checks (``_table_start_now`` at a waiting table, ``_start_bots`` for
        a Duo at its own table)."""
        e = self._entry(uid)
        t = self._table(e)
        if e is not None and self._owns(e, uid) and t is not None:
            await self._table_start_now(uid)
            return
        if e is not None and self._owns(e, uid) and e.size == 2:
            await self._start_bots(uid)
            return
        if e is not None and e.size == 2:
            # each member's own Ready; alone it waits for the pair's table
            if uid not in e.taps:
                e.taps.add(uid)
                if t is not None and set(e.members) <= e.taps:
                    t.ready.add(e.id)
                self._send_table(e.table)
            await self._start_due()
            return
        if e is None or t is None:
            raise QueueError("not_seated", "You are not at a waiting table.")
        if e.id not in t.ready:
            t.ready.add(e.id)
            self._send_table(t)
        await self._start_due()

    def _table_unready(self, uid: int) -> None:
        """Take back your Ready before the table starts: a Duo's member
        its own tap, alone or at a table; a single its entry's."""
        e = self._entry(uid)
        t = self._table(e)
        if e is not None and e.size == 2:
            if uid in e.taps:
                e.taps.discard(uid)
                e.table.ready.discard(e.id)
                self._send_table(e.table)
            return
        if e is None or t is None:
            raise QueueError("not_seated", "You are not at a waiting table.")
        if e.id in t.ready:
            t.ready.discard(e.id)
            self._send_table(t)

    async def _table_start_now(self, uid: int) -> None:
        """Start with all connected players, Ready or not, and fill empty seats with bots."""
        e = self._entry(uid)
        t = self._table(e)
        if e is None or t is None:
            raise QueueError("not_seated", "You are not at a waiting table.")
        if self._opener(e) is not e or e.leader != uid:
            raise QueueError("not_opener", "Only the table's opener can start now.")
        if not self._entry_available(e):
            raise QueueError("partner_unavailable", "Your partner is not in the lobby.")
        t.forced_by = uid
        await self._start_due()
        if t.forced_by == uid and self._table(self._entry(uid)) is t:
            self._send(uid, self.queue_state(uid))

    def _table_move(self, uid: int, msg: dict) -> None:
        """A single at a waiting table moves itself to an empty seat, until
        it taps Ready; a pair's seats never move by its own hand. With
        ``from`` (another person's seat) the opener's leader moves that
        person instead (``_move_other``). Everyone at the table sees the new
        seats, and the others are told who moved and to which team."""
        e = self._entry(uid)
        t = self._table(e)
        if e is None or t is None:
            raise QueueError("not_seated", "You are not at a waiting table.")
        seat = msg.get("seat")
        if isinstance(seat, bool) or not isinstance(seat, int) or not 0 <= seat < 4:
            raise QueueError("bad_seat", "Pick one of the open seats.")
        src = msg.get("from")
        if src is not None and src != t.seats.index(uid):
            self._move_other(e, uid, t, src, seat, msg.get("who"))
            return
        if e.size != 1 or e.hold:
            raise QueueError("pair_seats_fixed", "A Duo's seats stay together.")
        if e.id in t.ready:
            raise QueueError("already_ready", "You tapped Ready, so your seat is set.")
        old = t.seats.index(uid)
        if seat == old:
            self._send_state(e)
            return
        if not t.free(seat):
            self._send_state(e)
            raise QueueError("seat_taken", "That seat was just taken. Pick another.")
        t.seats[old], t.seats[seat] = None, uid
        self._send_table(t)
        self._tell_moved(t, e, uid, seat)

    def _move_other(self, e: Entry, uid: int, t: Table, src: Any, seat: int, sit: Any) -> None:
        """The opener's leader moves the person at ``src`` to the empty
        ``seat``. A single takes that seat; a pair moves as one to the two
        seats of ``seat``'s team, the person tapped into ``seat``, and is
        never split. A held seat is never free. The moved entry's Ready is
        taken back (it agreed to the old seat), and its members are told who
        moved them. ``sit`` is the sitting token the opener confirmed: a
        seat whose sitting changed since is refused, never moved."""
        if self._opener(e) is not e or e.leader != uid:
            raise QueueError("not_opener", "Only the table's opener moves other people.")
        if (isinstance(src, bool) or not isinstance(src, int) or not 0 <= src < 4
                or t.seats[src] is None or t.seats[src] in e.members):
            raise QueueError("bad_seat", "Pick someone at the table.")
        who = t.seats[src]
        if not isinstance(sit, str) or t.sit_ids.get(who) != sit:
            self._send_state(e)
            raise QueueError("seat_changed", "That seat changed hands. Pick again.")
        o = next(x for x in t.entries if who in x.members)
        if o.size == 1:
            moves = {src: seat}
        else:
            team = PAIR_SEATS[seat % 2]
            mine = [s for s in range(4) if t.seats[s] in o.members]
            if sorted(mine) == list(team):
                self._send_state(e)
                return
            other = next(s for s in mine if s != src)
            moves = {src: seat, other: next(s for s in team if s != seat)}
        if all(a == b for a, b in moves.items()):
            self._send_state(e)
            return
        if not all(t.free(b) for b in moves.values()):
            self._send_state(e)
            raise QueueError("seat_taken", "That seat was just taken. Pick another.")
        people = {a: t.seats[a] for a in moves}
        for a in moves:
            t.seats[a] = None
        for a, b in moves.items():
            t.seats[b] = people[a]
        t.ready.discard(o.id)
        o.taps.clear()
        t.forced_by = None
        self._send_table(t)
        self._tell_moved(t, o, who, seat, by=e.leader, team_changed=src % 2 != seat % 2)

    def _tell_moved(self, t: Table, o: Entry, who: int, seat: int, *, by: int | None = None,
                    team_changed: bool = False) -> None:
        """``table_moved`` to everyone at the table but whoever moved: who
        moved and whether to the hearer's team; with ``by`` (the opener who
        moved someone else), the moved members hear ``you`` and whether
        their team changed."""
        for x in t.entries:
            for u in x.members:
                if u == (who if by is None else by):
                    continue
                msg = {"type": "table_moved", "name": self._name(who), "seat": seat,
                       "your_team": t.seats.index(u) % 2 == seat % 2}
                if by is not None:
                    msg["by"] = self._name(by)
                    if x is o:
                        msg.update(you=True, team_changed=team_changed)
                self._send(u, msg)

    def _table_chat(self, uid: int, msg: dict) -> None:
        """A line from a queued entry to everyone at its table, itself
        included, validated as a room chat line is: its waiting table's, or
        while alone its own table's (``table`` is null). Held in memory
        only: never in the queue log, telemetry or a game log."""
        e = self._entry(uid)
        if e is None:
            raise QueueError("not_seated", "You are not at a table.")
        text = chat_filter.mask(str(msg.get("text", "")).strip()[:CHAT_MAX_LEN])
        if not text:
            return
        t = e.table
        t.chat_seq += 1
        line = {"id": t.chat_seq, "seat": t.seats.index(uid), "name": self._name(uid),
                "text": text, "t": self.clock(), **quick_phrase(msg)}
        t.chat.append(line)
        del t.chat[:-CHAT_KEEP]
        t.senders[t.chat_seq] = uid
        t.senders = {i: u for i, u in t.senders.items() if i >= t.chat[0]["id"]}
        for o in t.entries:
            for u in o.members:
                if not blocks.hides(u, uid):
                    self._send(u, {"type": "table_chat", "table": self._chat_id(t), **line})

    @staticmethod
    def _chat_id(t: Table) -> str | None:
        """The ``table`` a chat frame names: null while the table is its
        entry's own."""
        return t.id if t.waiting else None

    def _merge_chat(self, t: Table, own: Table) -> None:
        """The lines of an entry's own table ``own`` join ``t``'s log in time
        order, each at its sender's seat here, under fresh ids after the
        table's; the last CHAT_KEEP stay. A line whose sender is not here (a
        Duo partner who left while the two waited alone) keeps its name and
        text with ``seat`` null."""
        def seat(u: int | None) -> int | None:
            return t.seats.index(u) if u in t.seats else None
        mine = [(dict(line, seat=seat(own.senders.get(line["id"]))), own.senders.get(line["id"]))
                for line in own.chat]
        here = [(line, t.senders.get(line["id"])) for line in t.chat]
        merged = sorted(here + mine, key=lambda pair: pair[0]["t"])[-CHAT_KEEP:]
        base = t.chat_seq
        t.chat = [dict(line, id=base + i) for i, (line, _) in enumerate(merged, 1)]
        t.senders = {base + i: u for i, (_, u) in enumerate(merged, 1) if u is not None}
        t.chat_seq = base + len(t.chat)

    def _send_chat_history(self, t: Table, members: list[int]) -> None:
        """The table's chat so far, to members who just sat or came back,
        each without the lines of anyone it blocked."""
        if not t.chat:
            return
        for u in members:
            self._send(u, {"type": "table_chat_history", "table": self._chat_id(t),
                           "messages": [line for line in t.chat
                                        if not blocks.hides(u, t.senders.get(line["id"]))]})

    # ----------------------------------------------------------- seating
    def seat_waiting(self) -> None:
        """Seat every waiting entry that can sit: first at an existing waiting
        table with its places free (a newcomer joins the table before anyone
        opens another), then at a new table with the next waiting entry. From
        ``WINDOW_FROM`` people queued, only within the entry's rating window."""
        now = self.clock()
        windowed = self.count() >= WINDOW_FROM

        def near(e: Entry, rating: float) -> bool:
            return not windowed or abs(rating - e.rating) <= window_for(now - e.since)

        def gap(e: Entry, rating: float) -> float:
            return abs(rating - e.rating) if windowed else 0.0

        while True:
            # Allow joiners off keeps an entry out of strangers' seating both
            # ways: it waits for its code.
            pool = sorted((e for e in self.entries.values()
                           if e.table is not None and not e.table.waiting and not e.claiming
                           and e.table.allow_joiners and self._entry_available(e)),
                          key=lambda e: (not e.front, e.since, e.seq))
            seated = False
            for e in pool:
                if e.hold:             # a Duo opener's table is its own
                    continue
                fits = [t for t in self.tables.values()
                        if t.mode == e.mode and t.allow_joiners
                        and t.places_for(e) is not None and near(e, t.rating)
                        and not self._devices(e) & self._table_devices(t)]
                if fits:
                    t = min(fits, key=lambda t: (gap(e, t.rating), t.seq))
                    self._sit(t, e, now)
                    self._send_table(t)
                    seated = True
            if seated:
                continue
            for e in pool:
                others = [o for o in pool if o is not e and o.mode == e.mode
                          and near(e, o.rating) and not (e.hold and o.hold)
                          and not self._devices(e) & self._devices(o)]
                if not others:
                    continue
                o = min(others, key=lambda o: (gap(e, o.rating), not o.front, o.since, o.seq))
                # the opener's own table is the one they share
                first, second = (o, e) if o.hold else (e, o)
                t = first.table
                self._open(t, now)
                self._sit(t, second, now)
                self._send_table(t)
                seated = True
                break
            if not seated:
                return

    def _devices(self, e: Entry) -> set[str]:
        """The device keys of an entry's members' queue sockets."""
        return {c.device for u in e.members
                if (c := self.conns.get(u)) is not None and c.device is not None}

    def _table_devices(self, t: Table) -> set[str]:
        return set().union(*(self._devices(o) for o in t.entries))

    def _open(self, t: Table, now: float) -> None:
        """The opener's own table ``t`` becomes a waiting table: its opener
        sits down afresh, its own lines become the table's log, and its code
        and settings are the table's from now on."""
        opener = t.entries[0]
        own = Table(id=t.id, seq=0, chat=t.chat, senders=t.senders)   # the lines it leaves with
        t.entries, t.seats, t.chat, t.chat_seq, t.senders = [], [None] * 4, [], 0, {}
        t.seated_at.clear()
        t.sit_ids.clear()
        t.seq, t.waiting, t.code = next(self._seq), True, opener.code
        self.tables[t.id] = t
        self._sit(t, opener, now, own=own)

    def _sit(self, t: Table, e: Entry, now: float, own: Table | None = None) -> None:
        """Seat ``e`` at the waiting table ``t``; ``own`` is the entry's own
        table it leaves (its own lines merge into ``t``'s log)."""
        own = own if own is not None else e.table
        assert own is not None
        places = t.places_for(e)
        assert places is not None
        for s, u in zip(places, e.members):
            t.seats[s] = u
            t.seated_at[u] = now
            t.sit_ids[u] = secrets.token_hex(6)
        t.entries.append(e)
        e.table, e.active_at, e.prompted = t, now, False
        if e.size == 2 and set(e.members) <= e.taps:
            t.ready.add(e.id)          # both tapped Ready while alone
        # A waiting table outranks an open table: the offer goes, and a
        # paused bot wait runs again as the table's timer.
        e.offer, e.open_codes = None, []
        if e.paused is not None:
            e.bots_at, e.paused = now + e.paused, None
        if own.chat:
            # new lines for everyone already here, so all of them hear it
            self._merge_chat(t, own)
            self._send_chat_history(t, [u for o in t.entries for u in o.members])
        else:
            self._send_chat_history(t, e.members)

    # ------------------------------------------------------------- starts
    def _due(self, t: Table, now: float) -> bool:
        if t.forced_by is not None:
            owner = t.entries[0] if t.entries else None
            if (owner is not None and owner.leader == t.forced_by
                    and self._entry_available(owner)):
                return True
            t.forced_by = None
            self._send_table(t)  # a partner drop can cancel Start without changing the panel
        timer = t.timer()
        # four people wait for the owner's Start like any other table
        return timer is not None and now >= timer[0]

    async def _start_due(self) -> None:
        """Start every table that is due and every lone entry whose bot timer
        ran out. One at a time: each leaves the queue before its room awaits.
        An entry whose start failed is not tried again in the same pass."""
        tried: set[str] = set()
        while True:
            t, e = self._next_due(tried)
            if t is None and e is None:
                return
            entries = t.entries if t is not None else [e]
            tried.update(x.id for x in entries)
            if not self.room_capacity():
                # At the room cap the start waits where it is, and comes
                # due again on a later pass.
                self._tell_busy(entries)
                continue
            self.busy_told.clear()
            if t is not None:
                await self._launch_table(t)
            else:
                await self._launch_alone(e)

    def _next_due(self, tried: set[str]) -> tuple[Table | None, Entry | None]:
        """The first due table, else the first lone entry whose bot timer ran
        out, skipping entries in ``tried``."""
        now = self.clock()
        t = next((t for t in sorted(self.tables.values(), key=lambda t: t.seq)
                  if self._due(t, now) and not any(e.id in tried for e in t.entries)), None)
        if t is not None:
            return t, None
        e = next((e for e in sorted(self.entries.values(), key=lambda e: e.seq)
                  if e.table_id is None and e.bots_at is not None and e.id not in tried
                  and not e.claiming
                  and now >= e.bots_at and self._entry_available(e)), None)
        return None, e

    def _tell_busy(self, entries: list[Entry]) -> None:
        """``server_busy`` to each person of ``entries`` not yet told while
        the room cap holds."""
        err = QueueError("server_busy", limits.BUSY_MESSAGE)
        for e in entries:
            if e.id in self.busy_told:
                continue
            self.busy_told.add(e.id)
            for u in e.members:
                if (c := self._live(u)) is not None:
                    self._error(c, err)

    async def _launch_table(self, t: Table) -> None:
        """Build the room for a due table. Synchronous up to the ``start_room``
        call, so the table and its entries are gone before anything yields.
        An entry whose socket is gone at the start leaves with no cooldown."""
        self._drop_table(t)
        entries = list(t.entries)
        gone = [e for e in entries if not self._entry_available(e)]
        for e in gone:
            self._remove(e, "away")
            for u in e.members:
                self._send(u, {"type": "queue_removed", "reason": "away",
                               "cooldown_until": None})
        entries = [e for e in entries if e not in gone]
        if not entries:
            return
        slots = self._slots(t, entries, alone=False)
        for e in entries:
            self._remove(e, "matched")
        self._qlog("start", table=True, table_mode=t.mode, humans=sum(not s.is_bot for s in slots),
                   max_wait=round(max(self.clock() - e.since for e in entries), 1))
        # The first arrival still here is the opener (``entries`` keeps
        # arrival order); only it can hold a seat.
        await self._start_room_for(t.id, slots, entries, mode=t.mode, chat=list(t.chat),
                                   chat_senders=dict(t.senders),
                                   **self._room_settings(t, entries[0]))

    async def _launch_alone(self, e: Entry) -> None:
        """An entry alone in the queue whose own timer ran out: it plays the
        bots now, as with ``queue_start_bots``."""
        t = e.table
        self._remove(e, "bots_timer")
        self._qlog("start", table=False, table_mode=e.mode, humans=e.size, max_wait=round(self.clock() - e.since, 1))
        await self._start_room_for(None, self._slots(t, [e], alone=True), [e], mode=e.mode,
                                   chat=list(t.chat), chat_senders=dict(t.senders),
                                   **self._room_settings(t, e))

    @staticmethod
    def _room_settings(t: Table, opener: Entry) -> dict:
        """What the room keeps from the table: its code (so an invite link
        stays good), Allow joiners, the starting level, Bots, and the
        seat still held for a Duo opener's friend (a bot plays it until the
        friend joins by the code)."""
        out = {"code": t.code, "allow_joiners": t.allow_joiners, "start_level": t.start_level,
               "bot_level": t.bot_level}
        friend = t.held_for(opener)
        if friend is not None:
            out["friend_seat"] = friend
        return out

    def _slots(self, t: Table, entries: list[Entry], *, alone: bool) -> list[Slot]:
        """The room's four seats from the table's, a bot in each one nobody
        of ``entries`` holds. A pair's two seats share its entry id
        (``group``); a game started alone groups its every person so."""
        by_user = {u: e for e in entries for u in e.members}
        slots = []
        for u in t.seats:
            e = by_user.get(u) if u is not None else None
            if e is None:
                slots.append(Slot(None, "", ratings.BOT_RATING))
            else:
                slots.append(Slot(u, self._name(u), e.member_ratings[u],
                                  e.id if alone or e.size == 2 else None))
        return slots

    async def _start_room_for(self, table_id: str | None, slots: list[Slot],
                              entries: list[Entry], *, mode: str = "ranked",
                              chat: list[dict] | None = None,
                              chat_senders: dict[int, int] | None = None, **room: Any) -> bool:
        """Start the room; on failure every entry goes back in the queue at
        the front, unseated, and is told. Never strands a player."""
        conns = {s.user_id: self.conns[s.user_id] for s in slots if s.user_id is not None}
        try:
            started = await self._start(table_id, slots, conns, mode=mode, chat=chat or [],
                                        chat_senders=chat_senders, **room)
            self._note_duo_room(entries, started)
            return True
        except Exception:          # noqa: BLE001 - players go back, never stranded
            log.exception("queued room failed to start")
            self._qlog("start_failed", table_mode=mode, humans=sum(e.size for e in entries))
            for e in entries:
                e.front = True
                self._enlist(e)
                for u in e.members:
                    self._send(u, {"type": "match_cancelled", "match_id": table_id,
                                   "reason": "server_error"})
                self._send_state(e)
            return False

    def _note_duo_room(self, entries: list[Entry], code: Any) -> None:
        """Each Duo among ``entries`` plays in room ``code`` now: the one
        room its Rejoin Duo offers."""
        if not isinstance(code, str) or not code:
            return
        for e in entries:
            p = self.parties.get(e.party_id) if e.party_id is not None else None
            if p is not None:
                p.room = code

    async def _start(self, table_id: str | None, slots: list[Slot],
                     conns: dict[int, Conn], *, mode: str = "ranked",
                     chat: list[dict] | None = None,
                     chat_senders: dict[int, int] | None = None, **room: Any) -> Any:
        """``chat`` is the table's lines and ``chat_senders`` each line's
        sender by line id, which the room keeps so a blocker's copy leaves a
        blocked sender out whoever holds that seat now."""
        if self.start_room is None:
            raise RuntimeError("no room factory")
        return await self.start_room(table_id, slots, conns, mode=mode, chat=chat or [],
                                     chat_senders=dict(chat_senders or {}), **room)

    async def _start_bots(self, uid: int) -> None:
        e = self._entry(uid)
        if e is None:
            raise QueueError("not_queued", "Queue first.")
        if e.leader != uid:
            raise QueueError("not_leader", "Only your Duo's leader can start with bots.")
        for m in e.members:
            if not self._available(m):
                raise QueueError("partner_unavailable", "Your partner is not in the lobby.")
        if not self.room_capacity():
            err = QueueError("server_busy", limits.BUSY_MESSAGE)
            for m in e.members:
                if m != uid and (c := self._live(m)) is not None:
                    self._error(c, err)
            raise err
        self.busy_told.clear()
        t = e.table
        self._remove(e, "bots")
        self._qlog("start", table=False, table_mode=e.mode, humans=e.size, max_wait=round(self.clock() - e.since, 1))
        slots = self._slots(t, [e], alone=True)
        conns = {u: self.conns[u] for u in e.members}
        try:
            started = await self._start(None, slots, conns, mode=e.mode, chat=list(t.chat),
                                        chat_senders=dict(t.senders), **self._room_settings(t, e))
            self._note_duo_room([e], started)
        except Exception:          # noqa: BLE001
            log.exception("bot game failed to start")
            err = QueueError("start_failed", "Could not start the game.")
            for m in e.members:
                if m != uid and (c := self._live(m)) is not None:
                    self._error(c, err)
            raise err

    # --------------------------------------------------------- open tables
    def _usable(self, t: dict, uid: int) -> bool:
        """Can ``uid`` be offered this open table: a seat is open, neither it
        nor its device holds a seat there already, and it never left this
        table after joining."""
        if t["code"] in self.barred.get(uid, ()):
            return False
        seats = t["seats"]
        c = self.conns.get(uid)
        device = c.device if c is not None else None
        return (any(s.get("open") for s in seats)
                and not any(s.get("queue_id") == uid for s in seats)
                and (device is None or not any(s.get("device") == device for s in seats)))

    @staticmethod
    def _default_pick(seats: list[dict]) -> int:
        """The lone human's partner seat when it is open, else the first
        open seat."""
        humans = [i for i, s in enumerate(seats) if not s.get("bot") and not s.get("open")]
        if len(humans) == 1 and seats[(humans[0] + 2) % 4].get("open"):
            return (humans[0] + 2) % 4
        return next(i for i, s in enumerate(seats) if s.get("open"))

    @staticmethod
    def _pair_seats(seats: list[dict]) -> tuple[int, int] | None:
        """Two open partner seats (opposite each other), or None."""
        for s in (0, 1):
            if seats[s].get("open") and seats[s + 2].get("open"):
                return (s, s + 2)
        return None

    def _fits(self, t: dict, e: Entry) -> bool:
        """A table of the entry's own mode: a single fits any open seat; a
        pair only two open partner seats."""
        if t.get("mode", "ranked") != e.mode or e.hold:
            return False               # a Duo opener waits at its table for its friend
        if not all(self._usable(t, u) for u in e.members):
            return False
        return e.size == 1 or self._pair_seats(t["seats"]) is not None

    def _declined_by(self, e: Entry, code: str) -> bool:
        return any(code in self.declined.get(u, ()) for u in e.members)

    def _make_offer(self, t: dict, now: float, e: Entry | None = None) -> Offer:
        pair = self._pair_seats(t["seats"]) if e is not None and e.size == 2 else None
        return Offer(code=t["code"], seats=list(t["seats"]),
                     pick=pair[0] if pair else self._default_pick(t["seats"]),
                     expires_at=now + OFFER_SECS, round_end=bool(t.get("round_end")), pair=pair)

    def _offer_open_tables(self, now: float, quiet: set[str] = frozenset()) -> None:
        """Bring every lone single's open-table state up to date: re-render or
        withdraw a standing offer, offer the best table it has not waited on,
        list the waited-on tables still joinable, and pause or resume its bot
        wait. An entry not at a waiting table is offered one: a single any
        open seat, a pair only two open partner seats; entries in ``quiet``
        are told by the caller."""
        tables = [t for t in self.open_tables() if t.get("seats")]
        by_code = {t["code"]: t for t in tables}
        for e in sorted(self.entries.values(), key=lambda e: e.seq):
            if e.table_id is not None or e.claiming:
                continue
            uid = e.leader
            # A table with Allow joiners off waits for its code, not for strangers.
            usable = [t for t in tables if self._fits(t, e)] if e.table.allow_joiners else []
            before = (self._offer_payload(e.offer) if e.offer else None,
                      list(e.open_codes), e.paused is not None)
            if e.offer is not None:
                t = by_code.get(e.offer.code)
                if t is None or t not in usable:
                    e.offer = None
                elif t["seats"] != e.offer.seats:
                    # another newcomer took a seat: re-render, keeping the pick if open
                    e.offer.seats = list(t["seats"])
                    e.offer.round_end = bool(t.get("round_end"))
                    if e.offer.pair is not None:
                        e.offer.pair = self._pair_seats(t["seats"])
                        e.offer.pick = e.offer.pair[0]
                    elif e.offer.pick not in e.offer.open_seats():
                        e.offer.pick = self._default_pick(t["seats"])
            if e.offer is None and self._entry_available(e):
                fresh = [t for t in usable if not self._declined_by(e, t["code"])]
                if fresh:
                    best = max(fresh, key=lambda t: sum(1 for s in t["seats"] if not s.get("bot")))
                    e.offer = self._make_offer(best, now, e)
            e.open_codes = [t["code"] for t in usable
                            if self._declined_by(e, t["code"])
                            and (e.offer is None or t["code"] != e.offer.code)]
            self._sync_pause(e, now)
            after = (self._offer_payload(e.offer) if e.offer else None,
                     list(e.open_codes), e.paused is not None)
            if after != before and e.id not in quiet:
                self._send_state(e)

    @staticmethod
    def _sync_pause(e: Entry, now: float) -> None:
        """The bot wait stands still while an offer is up, and runs on from
        where it stopped once it is answered; a waited-on table stays one tap
        away without holding it."""
        hold = e.offer is not None
        if hold and e.bots_at is not None:
            e.paused, e.bots_at = max(0.0, e.bots_at - now), None
        elif not hold and e.paused is not None:
            e.bots_at, e.paused = now + e.paused, None

    def _decline(self, e: Entry) -> None:
        """Wait (either member of a pair): the table is waited on for both."""
        if e.offer is not None:
            for u in e.members:
                self.declined.setdefault(u, set()).add(e.offer.code)
            e.offer = None

    def _lapse_offers(self, now: float) -> None:
        """An offer nobody answered in ``OFFER_SECS`` counts as Wait."""
        for e in list(self.entries.values()):
            if e.offer is not None and not e.claiming and now >= e.offer.expires_at:
                self._decline(e)
                self._offer_open_tables(now, quiet={e.id})
                self._send_state(e)

    def _open_wait(self, uid: int) -> None:
        e = self._entry(uid)
        if e is None:
            raise QueueError("not_queued", "Queue first.")
        self._decline(e)
        self._offer_open_tables(self.clock(), quiet={e.id})
        self._send_state(e)

    def _open_show(self, uid: int, msg: dict) -> None:
        """The bar's open-table chip: the offer again, with a fresh clock."""
        e = self._entry(uid)
        if e is None:
            raise QueueError("not_queued", "Queue first.")
        now = self.clock()
        self._offer_open_tables(now, quiet={e.id})
        want = normalize_code(msg.get("room")) or None
        code = want if want in e.open_codes else (e.open_codes[0] if e.open_codes else None)
        t = next((t for t in self.open_tables() if t["code"] == code), None)
        if e.offer is None and t is not None and self._fits(t, e):
            e.offer = self._make_offer(t, now, e)
            e.open_codes = [c for c in e.open_codes if c != code]
        elif e.offer is None:
            self._send_state(e)
            raise QueueError("table_closed", "That table is no longer open.")
        self._sync_pause(e, now)
        self._send_state(e)

    async def _open_join(self, conn: Conn, uid: int, msg: dict) -> None:
        """Join on the offer: the server makes the seat this account's,
        pending until the handover, and the entry leaves the queue. A seat
        another newcomer confirmed first is refused and the offer re-renders
        without it."""
        e = self._entry(uid)
        if e is None or e.offer is None or e.claiming:
            raise QueueError("no_offer", "That table is no longer offered to you.")
        code = normalize_code(msg.get("room")) or e.offer.code
        seat = msg.get("seat", e.offer.pick)
        if code != e.offer.code:
            raise QueueError("no_offer", "That table is no longer offered to you.")
        if isinstance(seat, bool) or not isinstance(seat, int) or not 0 <= seat < 4:
            raise QueueError("bad_seat", "Pick one of the open seats.")
        if e.offer.pair is not None:
            await self._open_join_pair(e, uid, code)
            return
        if self.join_table is None:
            raise QueueError("table_closed", "That table is no longer open.")
        e.claiming = True
        # recorded before the await: a seat that owes nothing changes hands
        # inside the server's join, which clears it (``join_seated``)
        self.joining[uid] = (code, e)
        try:
            refused = await self.join_table(code, seat, uid, self._name(uid), conn)
        finally:
            e.claiming = False
        now = self.clock()
        if refused is None:
            if self.entries.get(e.id) is e:
                self._remove(e, "open_table")
            e.offer, e.open_codes, e.front = None, [], True
            if e.paused is not None:
                e.bots_at, e.paused = now + e.paused, None
            return
        self.joining.pop(uid, None)
        self._offer_open_tables(now, quiet={e.id})
        self._send_state(e)
        if refused == "seat_taken":
            raise QueueError("seat_taken", "That seat was just taken. Pick another.")
        if refused == "same_device":
            raise QueueError("same_device", SAME_DEVICE)
        raise QueueError("table_closed", "That table is no longer open.")

    async def _open_join_pair(self, e: Entry, uid: int, code: str) -> None:
        """Either member's Join takes both partner seats at once; ``uid`` is
        the one that confirmed (a leave before the handover costs only it)."""
        assert e.offer is not None and e.offer.pair is not None
        if not self._entry_available(e):
            raise QueueError("partner_unavailable", "Your partner is not in the lobby.")
        if self.join_pair is None:
            raise QueueError("table_closed", "That table is no longer open.")
        e.claiming = True
        for u in e.members:
            self.joining[u] = (code, e)
        try:
            refused = await self.join_pair(
                code, list(e.offer.pair), list(e.members), [self._name(u) for u in e.members],
                [self.conns[u] for u in e.members], uid)
        finally:
            e.claiming = False
        now = self.clock()
        if refused is None:
            if self.entries.get(e.id) is e:
                self._remove(e, "open_table")
            e.offer, e.open_codes, e.front = None, [], True
            if e.paused is not None:
                e.bots_at, e.paused = now + e.paused, None
            return
        for u in e.members:
            self.joining.pop(u, None)
        self._offer_open_tables(now, quiet={e.id})
        self._send_state(e)
        if refused == "same_device":
            raise QueueError("same_device", SAME_DEVICE)
        raise QueueError("table_closed" if refused != "seat_taken" else "seat_taken",
                         "Those seats were just taken." if refused == "seat_taken"
                         else "That table is no longer open.")

    def invite_joining(self, uid: int, code: str) -> None:
        """A Join through a ranked table's invite link: no queue entry to put
        back, but the join-then-leave rules apply as to any newcomer."""
        self.joining[uid] = (code, None)

    def join_seated(self, uid: int) -> None:
        """The server seated a newcomer at its open table."""
        self.joining.pop(uid, None)

    def join_ended(self, uid: int, *, back_in_line: bool, penalty: bool = False,
                   cooldown: bool = True) -> None:
        """A Join that never reached its seat: the owner reclaimed it or the
        table closed (``back_in_line``: the entry returns to the front of the
        queue), the newcomer left (``penalty``; with ``cooldown`` off, at a
        casual table, the table is barred and nothing else), or its socket
        went."""
        code, e = self.joining.pop(uid, (None, None))
        if code is None:
            return
        if penalty:
            self._bar(uid, code, cooldown=cooldown)
        else:
            self.declined.setdefault(uid, set()).add(code)
        if (e is None or not back_in_line or uid in self.entry_of
                or not self._entry_available(e)):
            return
        e.front, e.offer, e.open_codes = True, None, []
        if e.bots_at is not None:
            e.bots_at = self.clock() + BOT_FILL_SECS
        self._enlist(e)
        self.seat_waiting()
        if e.table_id is None:
            self._offer_open_tables(self.clock(), quiet={e.id})
            self._send_state(e)
        self.ensure_running()

    def _bar(self, uid: int, code: str, *, cooldown: bool = True) -> None:
        """This table is never offered again, and with ``cooldown`` a queue
        cooldown starts; the account's lobby sockets are told now (a socket
        still in the room is told as it returns, in ``return_to_lobby``)."""
        self.barred.setdefault(uid, set()).add(code)
        if not cooldown:
            return
        self.cooldowns[uid] = self.clock() + JOIN_COOLDOWN_SECS
        if uid not in self.entry_of:
            for c in list(self.socks.get(uid, ())):
                if not c.closed and not c.in_room:
                    c.push(self._idle_state(uid))

    def left_open_table(self, uid: int, code: str, *, cooldown: bool = True) -> None:
        """A newcomer left the table it joined before its first ranked round
        there: that table is never offered to it again, and at a ranked table
        (``cooldown``) a queue cooldown starts."""
        self.joining.pop(uid, None)
        self._bar(uid, code, cooldown=cooldown)

    # ------------------------------------------------------------- parties
    def has_code(self, code: str) -> bool:
        """A queued table's code: a new room must avoid it."""
        return code in self.entry_codes

    def _new_code(self) -> str:
        return new_code(lambda c: self.has_code(c) or self.room_live(c))

    def _enlist(self, e: Entry) -> None:
        """Put ``e`` in the queue under its table code, keeping the code it
        had unless something else took it while it was out."""
        held = self.entry_codes.get(e.code)
        if (not e.code or (held is not None and held != e.id)
                or self.room_live(e.code)):
            e.code = self._new_code()
        self.entries[e.id] = e
        for u in e.members:
            self.entry_of[u] = e.id
        self.entry_codes[e.code] = e.id
        t = e.table
        if t is not None and not t.waiting and all(o is e for o in t.entries):
            t.code = e.code            # its own table, chat and all, as it left
            self._seat_alone(t, e)
        else:
            # back from a waiting table that failed to start: alone, with its settings
            self._own_table(e, like=t)

    def lookup_allowed(self, conn: Conn, user_id: int | None) -> bool:
        """One more peek of a code that names no live room: one
        ``LOOKUP_LIMIT`` per account (a guest: per socket) bounds a socket's
        reach over the code space."""
        key = str(user_id) if user_id is not None else f"socket:{id(conn)}"
        return self.lookup_limiter.allow(key, self.clock())

    def peek(self, code: str, uid: int | None = None) -> dict | None:
        """Who sits at the queued table ``code`` names, as a ``room_seats``
        frame with ``table: true``; None when no queued table has it.
        Read-only. A seat shows its state and, when taken, the name its
        table shows and whether its Start is in: never an account, a
        rating or a sitting token.

        A lone entry's seats are its own table's, where its game with bots
        would seat it (a Duo opener's partner seat held). ``full`` is
        what a code join by one person meets (``_check_room_for``): the first
        single by a Duo opener's code takes its held seat. ``closed``: a Join
        of the host's is in flight and the code join refuses
        (``table_closed``). ``allow_joiners`` is the opener's switch, which
        keeps strangers' Play away but never a code join. ``you`` marks
        the seat queue id ``uid`` holds there: its own table's link or code
        returns it to that seat, so it is no Join."""
        host = self._code_entry(code)
        if host is None:
            return None
        t = host.table
        held = set(t.held_seats())
        by_user = {u: e for e in t.entries for u in e.members}
        seats = []
        for i, u in enumerate(t.seats):
            state = "taken" if u is not None else "held" if i in held else "open"
            seats.append({"seat": i, "team": i % 2, "state": state,
                          "name": self._name(u) if u is not None else None,
                          "ready": u is not None and self._tapped(t, by_user[u], u),
                          **({"you": True} if uid is not None and u == uid else {})})
        free = any(s["state"] == "open" for s in seats)
        return {"type": "room_seats", "room": code, "table": True, "mode": t.mode,
                "in_game": False, "allow_joiners": t.allow_joiners,
                "full": not (free or host.hold), "closed": host.claiming, "seats": seats}

    def invite_seats(self, code: str) -> tuple[int, list[tuple], str] | None:
        """The queued table ``code`` names, for its link preview: the
        table opener's seat, each seat as ``(kind, name, free)`` and the
        table's id. ``kind`` is ``person`` (with the name its table shows
        and, fourth, its ``accounts.card_look``), ``held`` or ``open``; ``free`` is what one person's join by this
        code may take (``_check_room_for``): the held seat when the code's
        entry holds it, else every open seat. None when no queued table has
        the code or its join is refused (``closed``)."""
        host = self._code_entry(code)
        if host is None or host.table is None or host.claiming:
            return None
        t = host.table
        held = set(t.held_seats())
        mine = t.held_for(host) if host.hold else None
        seats: list[tuple] = []
        for i, u in enumerate(t.seats):
            if u is not None:
                c = self.conns.get(u)
                seats.append(("person", self._name(u), False,
                              accounts.card_look(c.user_id if c is not None else None)))
            elif i in held:
                seats.append(("held", None, i == mine))
            else:
                seats.append(("open", None, not host.hold))
        opener = self._opener(host)
        seat = next((i for i, u in enumerate(t.seats) if u is not None and u in opener.members), 0)
        return seat, seats, t.id

    def _party_payload(self, p: Party, uid: int) -> dict:
        """A Duo's ``code`` is its table's while queued (else empty);
        ``table`` is always true, every Duo being made at a table."""
        e = self._entry(p.leader)
        code = e.table.code if e is not None and e.table is not None else ""
        return {"type": "party", "party_id": p.id, "code": code, "table": True,
                "you_lead": p.leader == uid,
                "members": [{"name": p.names[m], "leader": m == p.leader, "you": m == uid}
                            for m in p.members],
                "expires_at": p.idle_since + PARTY_TTL}

    def _send_party(self, p: Party) -> None:
        for m in p.members:
            self._send(m, self._party_payload(p, m))

    def _party_leave(self, uid: int) -> None:
        p = self._party(uid)
        if p is None:
            raise QueueError("not_in_party", "You are not in a Duo.")
        e = self._entry(uid)
        if e is not None and e.party_id == p.id:
            self._split(e, uid, "party_leave")
            return
        self._close_party(p, uid)

    def _close_party(self, p: Party, by: int | None, reason: str = "left") -> None:
        self.parties.pop(p.id, None)
        for m in p.members:
            self.party_of.pop(m, None)
        for m in p.members:
            payload = {"type": "party_closed", "party_id": p.id, "reason": reason}
            if by is not None:
                payload["by"] = p.names.get(by, "Player")
                payload["you"] = m == by
            self._send(m, payload)

    # ---------------------------------------------------------------- time
    async def pump(self) -> None:
        """One pass of everything clock-driven; the background loop calls it
        every PUMP_INTERVAL and tests call it directly."""
        now = self.clock()
        self._drop_inactive()
        self._drop_away(now)
        self._drop_idle(now)
        self._expire_kept(now)
        self._prune_bars(now)
        self._revalidate_kept()
        self._lapse_offers(now)
        for p in list(self.parties.values()):
            queued = any(u in self.entry_of for u in p.members)
            if not queued and now - p.idle_since > PARTY_TTL:
                self._close_party(p, None, reason="expired")
        if now - self._last_tick >= TICK_INTERVAL:
            self._last_tick = now
            await self.tick()
        self._flush_presence()

    async def tick(self) -> None:
        """Seat everyone who can sit, offer open tables to who is still
        alone, then start what is due."""
        self.seat_waiting()
        self._offer_open_tables(self.clock())
        await self._start_due()

    def _drop_inactive(self) -> None:
        for e in list(self.entries.values()):
            if not all(self.user_active(u) for u in e.members):
                self._remove(e, "inactive")
                for u in e.members:
                    self._send(u, self.queue_state(u))

    def _drop_away(self, now: float) -> None:
        """A member whose socket has been gone over its grace takes the entry
        out of the queue, with no cooldown: ``AWAY_SECS`` alone,
        ``TABLE_AWAY_SECS`` at a waiting table, ``WAIT_AWAY_SECS`` alone with
        "Wait for people" on."""
        for e in list(self.entries.values()):
            if e.table_id is not None:
                grace = TABLE_AWAY_SECS
            elif e.bots_at is None and e.paused is None:
                grace = WAIT_AWAY_SECS
            else:
                grace = AWAY_SECS
            gone = []
            for u in e.members:
                c = self.conns.get(u)
                if c is None or (c.closed and now - (c.closed_at or now) > grace):
                    gone.append(u)
            if not gone:
                continue
            if len(gone) == 1 and e.size == 2:
                self._split(e, gone[0], "away")
                continue
            keep = self._keepable(e)
            self._remove(e, "away")
            if keep:
                self._keep(e)
            for u in e.members:
                payload = {"type": "queue_removed", "reason": "away",
                           "cooldown_until": None}
                if e.size == 2:
                    payload["by"] = self._name(gone[0])
                self._send(u, payload)

    def _drop_idle(self, now: float) -> None:
        """A seated entry, owner or joiner, Ready or not, that has sent
        nothing for ``TABLE_IDLE_SECS`` leaves, with no cooldown; any
        message (a Ready tap, chat, a move) resets its clock. At a table with
        no timer it is asked "still here?" first and leaves
        ``STILL_HERE_SECS`` later unless a member sends anything. A reconnecting one is left to
        ``_drop_away``."""
        for e in list(self.entries.values()):
            t = self._table(e)
            if (t is None or now - e.active_at < TABLE_IDLE_SECS
                    or not self._entry_available(e)):
                continue
            if t.timer() is None and now - e.active_at < TABLE_IDLE_SECS + STILL_HERE_SECS:
                if not e.prompted:
                    e.prompted = True
                    self._send_state(e)
                continue
            self._remove(e, "idle")
            for u in e.members:
                self._send(u, {"type": "queue_removed", "reason": "idle",
                               "cooldown_until": None})
