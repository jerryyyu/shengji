"""FastAPI WebSocket server: rooms, seats, humans + bots, per-seat state."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import errno
import json
import logging
import math
import re
import time
import weakref
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import pairwise
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.websockets import WebSocketState

import os
import secrets

from ..ai.heuristic import HeuristicBot
from ..ai.registry import REGISTRY, make_bot
from ..engine.cards import RANKS
from ..engine.game import Game
from ..engine.legal import IllegalPlay
from ..engine.round import HAND_SIZE, Round, actual_play_after
from ..ladder import routes as ladder_routes
from ..ladder.house import HOUSE_POLICIES
from ..ladder.pages import ladder_page
from ..served_release import release_health, served_bot_name, served_release
from ..train.bot_recipe_build import register
from . import accounts, advanced_bot, blocks, boards, chat_filter, invite_preview, limits, matchmaking, nearby_logs, ranked_bots, ratings, reports, rings, saved_games, spectate, store_totals, support, tables, telemetry
from .web_assets import accepted_encodings
from .model_serving import run_model_search
from .table_view import CardForm, round_core, trick_json as trick_json


def _fast_active() -> bool:
    """True only if the compiled decompose is the one in use."""
    try:
        from ..engine import combos, fast
        return bool(fast.HAVE_FAST and combos.decompose is fast.decompose)
    except Exception:
        return False


# A server whose release or Advanced bot cannot be built does not start.
register(REGISTRY)
advanced_bot.configured()

_FILE_SHA256: dict[tuple, str] = {}


def _served_file_sha256(path: str) -> str:
    """The SHA256 of a served model file, hashed once per file version.

    /healthz runs every few seconds on the event loop, and hashing a model
    package there costs tens of milliseconds each time. A stat is cheap, so
    the cache is keyed on the file's identity and version: a file replaced
    at the same path is hashed again.
    """
    st = os.stat(path)
    key = (os.path.realpath(path), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    digest = _FILE_SHA256.get(key)
    if digest is None:
        from ..ai.cwv_policy import file_sha256
        digest = _FILE_SHA256[key] = file_sha256(path)
    return digest


def _pv_search_health() -> dict | None:
    """The served policy/value-search package, by the SHA256 of the file on disk: the release's,
    else the one ``SHENGJI_PV_CKPT`` configures; ``None`` without either."""
    if served_release() is not None:
        return release_health(_served_file_sha256)
    path = os.environ.get("SHENGJI_PV_CKPT")
    if not path:
        return None
    try:
        from ..train.pv_search_policy import DEFAULTS, latency_switches
        return {"sha256": _served_file_sha256(path),
                "worlds": int(os.environ.get("SHENGJI_PV_WORLDS", DEFAULTS["worlds"])),
                "candidates": int(os.environ.get("SHENGJI_PV_CANDIDATES", DEFAULTS["candidates"])),
                "budget_seconds": os.environ.get("SHENGJI_PV_SERVING_BUDGET_SECONDS"),
                "bury_arm": os.environ.get("SHENGJI_PV_BURY_ARM") or "heuristic",
                "bury_budget_seconds": os.environ.get("SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS"),
                # read from the same process environment the bot factory reads them from;
                # they enter no name, so this is where a deploy shows them
                "latency_switches": latency_switches()}
    except Exception as exc:                # noqa: BLE001 - health must answer
        return {"error": f"{type(exc).__name__}: {exc}"}


def _prior_health() -> dict | None:
    """The served policy prior, by the SHA256 of the file actually on disk.

    ``None`` when no prior is bound. The hash is what a rollback is checked
    against (DEPLOY.md), so it is read from the file, not echoed from env.
    """
    path = os.environ.get("SHENGJI_CWV_PRIOR_CKPT")
    if not path:
        return None
    try:
        from ..train.cwv_shortlist import (SHORTLIST_PRIOR_THRESHOLD,
                                           SHORTLIST_PRIOR_TOP)
        return {"sha256": _served_file_sha256(path),
                "threshold": int(os.environ.get("SHENGJI_CWV_PRIOR_THRESHOLD",
                                                SHORTLIST_PRIOR_THRESHOLD)),
                "top": int(os.environ.get("SHENGJI_CWV_PRIOR_TOP", SHORTLIST_PRIOR_TOP))}
    except Exception as exc:                # noqa: BLE001 - health must answer
        return {"error": f"{type(exc).__name__}: {exc}"}


BOT_DELAY = 0.7
# What a casual room's bots play at the Standard level: the served bot's
# declare and bury, and card play by the S136 search-free scorer with
# near-best softmax noise (``relaxed_play.build_casual``). The room bot's
# policy name is the served name plus this token. Ranked rooms never play
# it; an Advanced room builds the served bot.
RELAXED_BOT = "relax-sf516617b8-t1-d4"
# The Beginner level (ranked opponents of players at 800 or less,
# ``ranked_bots``): the same scorer package at wider near-best noise
# (``relaxed_play.build_beginner``).
BEGINNER_BOT = "relax-sf516617b8-t3-d8"
RELAXED_SF_PACKAGE = os.environ.get("SHENGJI_RELAXED_SF_CKPT", "/data/models/sf-s136-516617b8.npz")
RELAXED_SF_SHA256 = "516617b893689a931977068a1a536735afdb1edff0979f6f2360588291a8d184"
CHAT_KEEP = 50        # scrollback kept per room (in memory, like game state)
CHAT_MAX_LEN = 300    # per-message cap
DEAL_DELAY = 0.2           # seconds between dealt cards (~20s full deal)
DECLARE_GRACE = 5.0        # window after the deal; extended on new declarations
DECLARE_EXTEND = 3.0
# When enabled, mid-deal gated bot declare searches run in per-seat background tasks
# so slow value-declare evaluations never delay the DEAL_DELAY card cadence.
ASYNC_DEAL_DECLARES = os.environ.get("SHENGJI_ASYNC_DEAL_DECLARES", "").strip() == "1"
ROOM_TTL = 300.0           # grace before deleting a room with no humans connected
EMPTY_ROOM_BOT_DELAY = 10.0  # least seconds per bot move while no human is connected
EMPTY_ROOM_POLL = 0.25     # how often a long empty-room wait re-checks for a human
# Move timer (rooms with ``move_timer`` on, which today means ranked rooms):
# while at least two humans hold seats (``_timer_live``), a connected human
# has MOVE_TIMER seconds for each bury, play and round-end Next; at zero the
# bot makes that one decision. AWAY_IN_A_ROW consecutive
# timeouts, or AWAY_PER_ROUND in one round, mark the seat away: the bot then
# plays every decision for it until the player is back.
MOVE_TIMER = 60.0
# A seat back from a drop mid-decision has at least this long left for it:
# its clock stood still while it was gone, and one that had nearly run out
# before the drop gets enough for a decision but no more, so dropping and
# coming back never buys a whole new clock (web/src/offline/server RETURN_MIN).
RETURN_MIN = 15.0
# A disconnected human keeps their seat this long before the bot plays for
# them, in every room, timed or casual. A Leave press does not wait for it;
# the bot covers at once.
TAKEOVER_AFTER = 30.0
# A dropped seat's move clock stands still for at most this long away from
# the decision it owes; after that it runs on from where it stood, so the
# decision ends by the move clock or by TAKEOVER_AFTER, whichever is first.
# Back within it, the seat finds its clock as it left it (RETURN_MIN applies).
# Both are budgets per decision, not per drop: the pauses of every drop add
# up to at most AWAY_PAUSE_MAX and the RETURN_MIN floor lifts a clock once,
# so cycling the connection cannot hold one decision open.
AWAY_PAUSE_MAX = 20.0
# A seat that confirmed the round end keeps its confirmation through an
# absence up to this long, so a brief network drop does not undo it.
READY_KEEP_SECONDS = 15.0
# The server pings every socket this often and closes one whose pong does not
# arrive within the timeout, so a dead connection is found in about 20 s.
WS_PING_INTERVAL = 10.0
WS_PING_TIMEOUT = 10.0
AWAY_IN_A_ROW = 2
AWAY_PER_ROUND = 3
MOVE_TIMER_POLL = 1.0      # watchdog period in a room with the move timer
# Game logs (full hands!). Prod sets SHENGJI_LOG_DIR=/data/logs and those
# files are fetched into logs/ as the HUMAN CORPUS, so a dev server must not
# write there: local multiplayer testing would otherwise be mined as real
# human play (Jerry's VKHW/DPMV test games, 2026-08-03).
LOG_DIR = Path(os.environ.get(
    "SHENGJI_LOG_DIR",
    Path(__file__).resolve().parents[3] / "logs" / "local"))
# The schema and its explorer pages describe every route to anyone; they
# are served only to a developer who asks for them.
_API_DOCS = os.environ.get("SHENGJI_API_DOCS", "") == "1"
# Each queued-write flush at shutdown waits at most this long; both together
# stay inside fly.toml's kill_timeout (15 s), after which the machine is killed.
SHUTDOWN_FLUSH_SECONDS = 6.0


async def flush_queued_writes() -> None:
    """Wait for the rating and saved-game writes already queued, so a
    deploy's stop does not drop them. A flush that fails or runs out of time
    is logged; the other still runs."""
    for name, module in (("ratings", ratings), ("saved games", saved_games)):
        try:
            await asyncio.to_thread(module.flush, SHUTDOWN_FLUSH_SECONDS)
        except Exception as exc:        # noqa: BLE001 - shutdown goes on
            logging.getLogger(__name__).warning(
                "shutdown flush of %s failed: %s", name, type(exc).__name__)


@contextlib.asynccontextmanager
async def _lifespan(_app):
    # the ladder never stops the server starting, so human play always starts:
    # on any failure it stays off and its routes answer ladder_disabled
    try:
        ladder_routes.heed_rooms(await ladder_routes.startup(), lambda: bool(rooms))
    except Exception:
        logging.getLogger(__name__).exception("ladder did not start")
    async with store_totals.running(telemetry.telemetry_dir, telemetry.prune):
        yield
    try:
        await ladder_routes.shutdown()
    except Exception:
        logging.getLogger(__name__).exception("ladder did not stop cleanly")
    await flush_queued_writes()


app = FastAPI(title="shengji",
              lifespan=_lifespan,
              docs_url="/docs" if _API_DOCS else None,
              redoc_url="/redoc" if _API_DOCS else None,
              openapi_url="/openapi.json" if _API_DOCS else None)


# Sent on every HTTP response. The policy restricts framing, plugins and the
# base URL only; scripts and styles stay unrestricted so the sign-in widgets
# and inline styles keep working.
SECURITY_HEADERS = (
    (b"strict-transport-security", b"max-age=31536000"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"content-security-policy",
     b"frame-ancestors 'none'; base-uri 'self'; object-src 'none'"),
)


class SecurityHeaders:
    """Pure ASGI, so WebSocket traffic passes through untouched."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send_):
        if scope["type"] != "http":
            await self.inner(scope, receive, send_)
            return

        async def with_headers(message):
            if message["type"] == "http.response.start":
                have = {k.lower() for k, _ in message.get("headers", [])}
                extra = [(k, v) for k, v in SECURITY_HEADERS if k not in have]
                message = {**message,
                           "headers": [*message.get("headers", []), *extra]}
            await send_(message)

        await self.inner(scope, receive, with_headers)


# An invite link carries the host it was shared from, and the app's
# associated domains name only the apex and shengji.fly.dev, so a page opened
# on www moves to the apex. Only a top-level page load moves: a 301 turns a
# POST into a GET, and a moved sound or script fetch lands cross-origin with
# no CORS header, so an already-open www tab keeps its API calls and files on
# www. Apple's CDN fetches the association file and Fly checks /healthz on
# whatever host they use; those answer in place too.
WWW_HOST = "www.playshengji.com"
WWW_EXEMPT_PATHS = frozenset((*support.AASA_PATHS, "/healthz"))
WWW_REDIRECT_METHODS = frozenset(("GET", "HEAD"))
# These prefixes and any final segment with a file extension are files: never
# moved, however they are asked for, so no cached 301 can catch a later fetch.
WWW_FILE_PREFIXES = ("/api/", "/assets/", "/sounds/")


def _www_is_file(path: str) -> bool:
    return (path == "/api" or path.startswith(WWW_FILE_PREFIXES)
            or "." in path.rsplit("/", 1)[-1])


def _www_moves(scope) -> bool:
    """Whether this request is a top-level page load on ``WWW_HOST`` of a
    path that is not a file: with Fetch Metadata, ``Sec-Fetch-Mode:
    navigate`` (and ``Sec-Fetch-Dest: document`` when sent); without it, an
    ``Accept`` naming ``text/html``."""
    if scope["type"] != "http" or scope.get("method") not in WWW_REDIRECT_METHODS:
        return False
    path = scope["path"]
    if path in WWW_EXEMPT_PATHS or _www_is_file(path):
        return False
    headers = {}
    for k, v in scope.get("headers", []):
        headers.setdefault(k, v.decode("latin-1"))
    if headers.get(b"host", "").split(":", 1)[0].lower().rstrip(".") != WWW_HOST:
        return False
    mode = headers.get(b"sec-fetch-mode")
    if mode is not None:
        dest = headers.get(b"sec-fetch-dest")
        return mode.strip().lower() == "navigate" and (
            dest is None or dest.strip().lower() == "document")
    accept = headers.get(b"accept", "").lower()
    return "text/html" in accept


class WwwRedirect:
    """Pure ASGI: a top-level page load on ``WWW_HOST`` (``_www_moves``) gets
    a 301 to the same path and query on ``support.SITE_ORIGIN``. The API,
    files, WebSockets and every other host pass through."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send_):
        if not _www_moves(scope):
            await self.inner(scope, receive, send_)
            return
        target = support.SITE_ORIGIN.encode() + (scope.get("raw_path") or scope["path"].encode())
        if scope.get("query_string"):
            target += b"?" + scope["query_string"]
        await send_({"type": "http.response.start", "status": 301,
                     "headers": [(b"location", target), (b"content-length", b"0")]})
        await send_({"type": "http.response.body", "body": b""})


# Added first so it sits inside SecurityHeaders: a refusal carries the headers too.
app.add_middleware(limits.BodyLimit, exempt=frozenset((nearby_logs.PATH,)))
# Added before SecurityHeaders so it sits inside it: a redirect carries the headers too.
app.add_middleware(WwwRedirect)
app.add_middleware(SecurityHeaders)

rooms: dict[str, "Room"] = {}


def _iso_utc(t: float) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _errno_name(exc: OSError) -> str | None:
    """``ENOSPC``/``EROFS``/``EACCES`` for an errno the platform names, else None."""
    if exc.errno is None:
        return None
    return errno.errorcode.get(exc.errno)


@dataclass
class Activity:
    """Process-lifetime counters reported by ``/healthz``.

    From outside, a server whose room log silently stopped reaching disk looks
    exactly like a server nobody is playing on: both leave no new file.  These
    counters tell the two apart without opening a log.  ``games_started``
    moves on the game path when a table starts; ``rounds_recorded`` moves only
    when that round's ``round_start`` record reached disk; a gap between them
    is a write failure, and ``last_record_failure`` names its class and errno.

    Plain integers, mutated only on the event loop (every ``log_event`` call
    runs there).  They observe the room path and never gate it: a counter
    cannot raise into a game.  Nothing here carries a room code, a path or a
    record payload, so the unauthenticated health endpoint may show it.
    """
    rooms_created: int = 0
    games_started: int = 0
    rounds_recorded: int = 0
    records_written: int = 0
    record_write_failures: int = 0
    # saved-game link writes that failed; the game went on without them
    account_link_failures: int = 0
    last_record_write_t: float | None = None
    last_record_failure: dict | None = None
    # uses of each old message name a client sent (``tables.LEGACY``): how
    # many stale pages still speak them, counted where a frame arrives
    legacy_messages: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(sorted(tables.LEGACY), 0))

    def record_written(self, kind: str) -> None:
        self.records_written += 1
        self.last_record_write_t = time.time()
        if kind == "round_start":
            self.rounds_recorded += 1

    def record_failed(self, exc: OSError) -> None:
        self.record_write_failures += 1
        self.last_record_failure = {
            "at": _iso_utc(time.time()),
            "class": type(exc).__name__,
            "errno": exc.errno,
            "errno_name": _errno_name(exc),
        }

    def account_link_failed(self) -> None:
        self.account_link_failures += 1

    def legacy_used(self, name: str) -> None:
        self.legacy_messages[name] += 1

    def health(self) -> dict:
        return {
            "rooms_created": self.rooms_created,
            "games_started": self.games_started,
            "rounds_recorded": self.rounds_recorded,
            "records_written": self.records_written,
            "record_write_failures": self.record_write_failures,
            "account_link_failures": self.account_link_failures,
            "last_record_write": (None if self.last_record_write_t is None
                                  else _iso_utc(self.last_record_write_t)),
            "last_record_failure": (None if self.last_record_failure is None
                                    else dict(self.last_record_failure)),
        }


ACTIVITY = Activity()


@dataclass
class Seat:
    name: str
    is_bot: bool = False
    bot_announced: bool = False
    # Monotonic stamp of the disconnect, independent of the event loop, so the
    # takeover countdown can be computed anywhere (loop.time() is only
    # meaningful inside a running loop).
    left_at: float | None = None  # bot-takeover announced for this absence
    ws: WebSocket | None = None
    connected: bool = False
    queue: asyncio.Queue | None = None   # outbound messages; writer task drains
    writer: asyncio.Task | None = None
    # Why this seat's writer stopped, if it stopped on an exception. A dead
    # writer is otherwise INVISIBLE: the seat stays connected, enqueue keeps
    # accepting, and the client simply never receives another frame (#628).
    writer_error: str | None = None
    # How the writer exited, if it exited at all: None means it is STILL
    # RUNNING, "cancelled" means a routine displacement or detach, "error"
    # means see writer_error. Without this, a None writer_error was ambiguous
    # between "never died" and "died by cancellation", so it ruled nothing out
    # (Codex, reviewing #640).
    writer_exit: str | None = None
    last_seen: float = 0.0               # loop time of last disconnect
    # Connection GENERATION. A dropped socket's `finally` can run long after a
    # newer socket has resumed the seat; without this the old cleanup detaches
    # the LIVE connection and strands the player (Codex ship gate P0-1).
    # Every attach bumps it; a detach only applies to the generation it owns.
    gen: int = 0
    # Opaque resume token: names are not identity. Two people called "jerry",
    # or one person on two devices, must not be able to seize each other's
    # seat, and a returning player must be able to resume even while their
    # stale socket is still open.
    token: str = field(default_factory=lambda: secrets.token_urlsafe(12))
    # The signed-in account (accounts.users.id) whose cookie the socket that
    # took this seat carried; None for a guest. Server-only: it enters no
    # state frame, no log record and no game decision.
    user_id: int | None = None
    # Who holds this seat as the queue knows them: the account id, or a
    # guest's negative device id (``guest_queue_id``). Set in matched rooms
    # only, and never stored as ``user_id``. Server-only.
    queue_id: int | None = None
    # The socket's device key (``device_key``): one device holds one human
    # seat at a matched or ranked table. Server-only; never logged or sent.
    device: str | None = None
    # Set when this occupant no longer belongs to the room (a seat taken
    # over by an open-table Join, or a created room discarded at a refused
    # start): the socket that held it returns to the lobby on its next frame.
    removed: bool = False
    # The connection generation whose socket this seat's account left from
    # another of its sockets: that socket returns to the lobby on its next
    # frame, as a removed one does.
    left_gen: int | None = None
    # Move timer state; untouched in a room without the move timer.
    # ``turn_started`` is the ``now()`` at which this seat began owing the
    # current decision (None when it owes none). A disconnect does not reset
    # it, so a reconnect cannot buy a fresh minute.
    turn_started: float | None = None
    timeouts_in_row: int = 0
    timeouts_in_round: int = 0
    # The bot plays every decision for this seat until the player is back.
    away: bool = False
    # The round in which this seat went away (None while it is not away): a
    # seat away for a whole round may be offered to newcomers.
    away_since: int | None = None
    # Open tables: the round a newcomer took this seat mid-way (unranked
    # for them; None once a round starts with them seated), and the bot
    # name the seat goes back to if they leave during it.
    joined_round: int | None = None
    bot_name: str | None = None
    # A seat taken mid-round by anyone (an open-table newcomer or a by-code
    # claim of a bot's or a dropped player's seat): who held it before, as
    # (name, is_bot, round_no). Presentation only: the holder's state names
    # it while that round is in play. Rating and leave rules read
    # ``joined_round``, never this.
    took_from: tuple[str, bool, int] | None = None
    # The owner pressed Leave mid-game: the bot covers the seat at once
    # instead of after TAKEOVER_AFTER, and the table names it as left. The
    # reservation window and every rating and penalty rule stay as for a
    # disconnect. Cleared when any socket takes the seat again.
    left_by_choice: bool = False
    # The decision (``_decision_key``) whose move clock ran out while this
    # seat was away. The bot's move for it is no strike, even when the seat
    # is back before that move commits. Cleared by the player's own move and
    # when a new decision starts.
    expired_away: tuple | None = None
    # The current decision's grace already spent across drops: seconds its
    # move clock stood still while away, and whether a return was already
    # lifted to RETURN_MIN. Reset whenever the seat's move clock (re)starts.
    pause_used: float = 0.0
    floor_used: bool = False
    # The last ``table`` frame this seat's socket was sent: a broadcast
    # sends it again only when it changed. Cleared on every attach.
    table_sent: dict | None = field(default=None, repr=False, compare=False)


def _relaxed_play_module():
    from ..train import relaxed_play
    return relaxed_play


def make_relaxed_bot(served, seed: int):
    """``served`` wrapped as the relaxed level (RELAXED_BOT), or ``served``
    itself when the scorer package is missing or fails its sha256."""
    relaxed_play = _relaxed_play_module()
    try:
        return relaxed_play.build_casual(advanced_bot.release_bot(served, seed), RELAXED_SF_PACKAGE, seed=seed,
                                         sha256=RELAXED_SF_SHA256)
    except Exception as exc:                # noqa: BLE001 - a room must open
        logging.getLogger(__name__).warning(
            "standard bots unavailable (%s: %s); the room plays the served bot",
            type(exc).__name__, exc)
        return served


def make_beginner_bot(served, seed: int):
    """``served`` wrapped as the Beginner level (BEGINNER_BOT), or ``served``
    itself when the scorer package is missing or fails its sha256."""
    relaxed_play = _relaxed_play_module()
    try:
        return relaxed_play.build_beginner(advanced_bot.release_bot(served, seed), RELAXED_SF_PACKAGE, seed=seed,
                                           sha256=RELAXED_SF_SHA256)
    except Exception as exc:                # noqa: BLE001 - a room must open
        logging.getLogger(__name__).warning(
            "beginner bots unavailable (%s: %s); the room plays the served bot",
            type(exc).__name__, exc)
        return served


@dataclass
class Room:
    code: str
    # Index = seat position. Before the game starts a position may be None
    # (empty: a person left, was removed or moved away), never as the last
    # entry; start_game seats a bot in every empty position, so once a game
    # exists the list is four Seats and nothing past the lobby sees a None.
    seats: list[Seat | None] = field(default_factory=list)
    # The opener: the creator, then the next person round the table when the
    # opener leaves the lobby. Only the opener sets the starting level and
    # Ranked and may start before everyone tapped Ready.
    host: int = 0
    game: Game | None = None
    # The levels the finished round was played at, with its round number:
    # the result holds only the new ones, and a won game restarts both.
    round_levels: tuple[int, tuple[str, str]] | None = None
    # Rank both teams start at. Chosen by the creator; applied when the game
    # starts, so it is visible in the lobby before anyone commits to a seat.
    start_level: str = RANKS[0]
    ready: set[int] = field(default_factory=set)  # seats confirming round end
    chat_seq: int = 0            # monotonic per-room chat id
    chat: list[dict] = field(default_factory=list)  # last CHAT_KEEP messages
    # Each player line's sender (``blocks.Key``) by chat id, so a blocker's
    # copy leaves it out. Server-only: it enters no frame and no log.
    chat_senders: dict[int, Any] = field(default_factory=dict)
    ids: list[dict[int, str]] = field(default_factory=lambda: [{} for _ in range(4)])
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Bots (``matchmaking.BOT_LEVELS``): the casual opener's choice, set
    # before the game and fixed for it; below "advanced" the bots opposing the
    # people play it and their partners play Advanced. A matched (ranked) room refuses it
    # and stays "advanced" in every frame: its opposing bots' level follows
    # its people's ratings, server-only, in ``bot_levels``.
    bot_level: str = "advanced"
    # The seats whose bots play a relaxed level (``ranked_bots``): a ranked room's,
    # set when its game starts and at each new game, or a casual room's
    # (``CasualLevels``); None in a casual room at Advanced.
    bot_levels: Any = field(default=None, repr=False)
    # None builds the served policy (``served_bot_name``), or its relaxed wrap, in
    # `__post_init__` with this room's own seed, so rooms do not share one
    # sampler stream
    bot: HeuristicBot | None = None
    # the seed that bot was built with (None for a bot passed in); every
    # round_start record carries it, so a room's decisions can be replayed
    bot_seed: int | None = None
    bot_task: asyncio.Task | None = None
    deal_task: asyncio.Task | None = None
    watchdog_task: asyncio.Task | None = None
    cleanup_task: asyncio.Task | None = None
    # How the room's deal/bot tasks ENDED, keyed by attribute name (#628).
    # ``run_deal`` and ``pump_bots`` are the only producers of state frames
    # between start_game and the first human turn; a task that died on an
    # exception was otherwise silent (no handler, no done callback; asyncio
    # reports an unretrieved exception only at garbage collection, which the
    # test fixture's cancel-on-teardown never reaches). Absent key: the task
    # was never spawned or is still running -- read the task for which.
    task_exits: dict[str, str] = field(default_factory=dict)
    # The directory the room's event log goes to; None means LOG_DIR.
    log_dir: Path | None = None
    # Bound warnings during a persistent disk failure without stopping retries.
    _log_error_reported: bool = field(default=False, init=False, repr=False)
    # The saved-game link of the running game (``saved_games.GameLink``), or
    # None. Server-only: it enters no state frame and no log record.
    saved_game: Any = field(default=None, init=False, repr=False)
    # The running game's rating state (``ratings.RoomRatings``), or None.
    # Server-only: a state frame carries only the receiving seat's own line.
    ratings: Any = field(default=None, init=False, repr=False)
    # Built by the matchmaking queue, or by Continue on a saved game that was
    # ranked: the only rated room (``ratings.ranked``).
    matched: bool = False
    # The waiting table this matched room was formed from (its id; None for
    # a game one entry started alone with bots) and how many people sat at
    # it. Server-only: what an open-table offer reads to find bot seats.
    waiting_table: str | None = field(default=None, repr=False)
    table_humans: int = field(default=0, repr=False)
    # Per-decision clock for connected humans (MOVE_TIMER). On for ranked
    # rooms; a casual room keeps it off.
    move_timer: bool = False
    # Which decision the seats' ``turn_started`` clocks belong to.
    timer_key: tuple | None = field(default=None, init=False, repr=False)
    # Loop time at which the post-deal declare window closes; None outside
    # that window. Frames send the seconds left as ``declare_deadline``.
    declare_until: float | None = field(default=None, init=False, repr=False)
    # A matched room whose start failed and was unwound: no socket may act
    # in it, and a receive loop still holding it drops it.
    aborted: bool = field(default=False, init=False, repr=False)
    # Open tables (matched rooms): whether a newcomer may be offered a seat
    # (any human at the table can switch it off), the Joins waiting for their
    # handover by seat, and who was seated at this round's end (they play
    # from the next round). Server-only apart from the notices in a frame.
    allow_joiners: bool = True
    pending_joins: dict = field(default_factory=dict, repr=False)
    # Where each seat's person parked its companion (``companion_message``),
    # as a point of the felt's safe area from 0 to 1, sent in every frame so a
    # rejoin sees it; a new holder of the seat starts with none. And when
    # each seat last shared a move, for the rate limits. Server-only.
    companion_homes: dict = field(default_factory=dict, repr=False)
    companion_sent: dict = field(default_factory=dict, repr=False)
    # The seat a Duo table still held for its opener's friend when it
    # started (a bot plays it): a join by the room's code that names no
    # seat takes it first. Server-only.
    friend_seat: int | None = field(default=None, repr=False)
    # The address that opened the room with ``create_room``, counted by the
    # per-address room limit. Server-only and never logged.
    origin_ip: str | None = field(default=None, repr=False)
    # Whether the people at a game started alone were told of its first
    # joiner (``first_joiner``): once per room, so the toast never repeats.
    first_joiner_told: bool = field(default=False, repr=False)
    round_end_joins: dict = field(default_factory=dict, repr=False)
    # Every human is gone and a round in play still owes a rating: the bots
    # finish that round without pacing and the room closes at its end.
    closing: bool = field(default=False, init=False, repr=False)
    # The cheap bot that plays a closing room's round: nobody is watching, so
    # no model search runs for it. Built on first use.
    closing_bot: Any = field(default=None, init=False, repr=False)
    # Which room holds the code, for the link preview's image URL: a code
    # reused by a later room never matches an earlier room's URL.
    preview_id: str = field(default_factory=lambda: secrets.token_hex(4), init=False, repr=False)
    # A table continuing a saved game: the ``saved_games.resume_point`` its
    # creator's account was given, applied once at ``start_game`` (both
    # teams' levels, games won and the first banker); its game id keeps the
    # table on the same saved game. Server-only.
    resume: dict | None = field(default=None, repr=False)
    # Built by the matchmaking queue, ranked (``matched``) or casual: a game
    # one entry started alone tells its people of its first newcomer.
    queued: bool = field(default=False, repr=False)
    # Watchers' bookkeeping (``spectate.WatchState``): where the round in
    # play and the latest finished round are logged, and who reads it.
    # Server-only: it enters no frame and no log record.
    watch: Any = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.bot_level not in matchmaking.BOT_LEVELS:
            raise ValueError(f"unknown bot level {self.bot_level!r}")
        if self.bot_level != "advanced" and self.matched:
            raise ValueError("a ranked room plays the served bot")
        if self.bot is None:
            if self.bot_seed is None:
                self.bot_seed = secrets.randbits(31)
            served = advanced_bot.build(self.bot_seed) or make_bot(served_bot_name(), seed=self.bot_seed)
            build = {"beginner": make_beginner_bot, "standard": make_relaxed_bot}.get(self.bot_level)
            relaxed = build(served, self.bot_seed) if build is not None else served
            # a missing or wrong package plays the served bot, and the room's
            # rounds are then logged as Advanced
            if relaxed is served:
                self.bot, self.bot_level = served, "advanced"
            else:
                self.bot = ranked_bots.casual(self, relaxed, served)
        if self.log_dir is None:
            self.log_dir = LOG_DIR
        else:
            self.log_dir = Path(self.log_dir)

    @property
    def round(self) -> Round | None:
        return self.game.round if self.game else None

    def log_event(self, kind: str, **data) -> int | None:
        """Append one JSONL record; returns the byte offset it starts at, or
        None when it did not reach disk.

        Game logging is best-effort: a failed write never stops play.
        """
        offset: int | None = None
        try:
            assert self.log_dir is not None
            self.log_dir.mkdir(parents=True, exist_ok=True)
            rec = {"t": round(time.time(), 3), "room": self.code,
                   "round": self.game.round_no if self.game else 0,
                   "e": kind, **data}
            # Binary append: the offset is an exact byte position, and the
            # dashboard scans for a space after the colon in event tags.
            with open(self.log_dir / f"{self.code}.jsonl", "ab") as f:
                start = f.seek(0, os.SEEK_END)
                f.write((json.dumps(rec, separators=(",", ": ")) + "\n").encode("utf-8"))
            offset = start
        except OSError as exc:
            ACTIVITY.record_failed(exc)
            if self.saved_game is not None:
                saved_games.log_failed(self)
            if not self._log_error_reported:
                self._log_error_reported = True
                # Do not send event payloads, chat, or exception paths to
                # stderr.  The class alone cannot separate a full disk from a
                # read-only mount or an I/O error; the errno can.
                logging.warning("room %s event logging failed (%s errno=%s); "
                                "gameplay continues, records may be missing",
                                self.code, type(exc).__name__,
                                _errno_name(exc) or exc.errno)
        else:
            ACTIVITY.record_written(kind)
        return offset

    # ------------------------------------------------------------- id mapping
    def index_round(self) -> None:
        rnd = self.round
        assert rnd is not None
        self.ids = [{} for _ in range(4)]  # filled card-by-card as the deal runs
        self._kitty_ids = {100 + i: rnd.deck[100 + i] for i in range(8)}
        self._kitty_given = False

    def mint_card_id(self, seat: int, code: str) -> int:
        """Fresh id for a card the id map is missing (desync recovery)."""
        nid = max([*self.ids[seat], 199]) + 1
        self.ids[seat][nid] = code
        return nid

    def sync_kitty(self) -> None:
        rnd = self.round
        if rnd and rnd.phase in ("bury", "play", "round_end") and not self._kitty_given:
            assert rnd.banker is not None
            self.ids[rnd.banker].update(self._kitty_ids)
            self._kitty_given = True

    def codes_for(self, seat: int, card_ids: list[int]) -> list[str]:
        try:
            return [self.ids[seat][i] for i in card_ids]
        except KeyError:
            raise IllegalPlay("Unknown card id.")

    def remove_ids(self, seat: int, card_ids: list[int]) -> None:
        for i in card_ids:
            self.ids[seat].pop(i, None)

    def remove_codes(self, seat: int, codes: list[str]) -> None:
        pool = dict(self.ids[seat])
        for code in codes:
            cid = next(i for i, c in pool.items() if c == code)
            del pool[cid]
            del self.ids[seat][cid]

    def ids_for_codes(self, seat: int, codes: list[str]) -> list[int]:
        pool = dict(self.ids[seat])
        out = []
        for code in codes:
            cid = next(i for i, c in pool.items() if c == code)
            out.append(cid)
            del pool[cid]
        return out


# --------------------------------------------------------------------- state
def now() -> float:
    """The single clock for takeover timing.

    One seam, so tests can advance time instead of sleeping through the
    takeover window, and
    so the countdown the UI shows and the deadline the watchdog enforces can
    never disagree (they were on different clocks: loop.time() vs monotonic).
    """
    return time.monotonic()


def _reserved(room: Room, seat: int) -> bool:
    """Is this dropped seat still exclusively its owner's?

    HOUSE RULE: ONE window, TAKEOVER_AFTER long, serves both purposes: the
    bot does not act and nobody else may claim the seat until it expires. A
    single deadline means the countdown a player sees is the same number the
    server enforces, and a seat is never claimable the instant its player
    blips.
    """
    sd = room.seats[seat]
    if sd.is_bot or sd.connected or sd.left_at is None:
        return False
    return (now() - sd.left_at) < TAKEOVER_AFTER


def _controller(room: Room, seat: int) -> str:
    sd = room.seats[seat]
    if sd.is_bot:
        return "bot"
    return "human" if sd.connected else "bot_cover"


def _takeover_in(room: Room, seat: int) -> float | None:
    """Seconds before the bot plays for a disconnected human (None if N/A)."""
    sd = room.seats[seat]
    if sd.is_bot or sd.connected or sd.bot_announced:
        return None
    if sd.left_at is None:
        return None
    return round(max(0.0, TAKEOVER_AFTER - (now() - sd.left_at)), 1)


def _declare_deadline(room: Room, phase: str) -> float | None:
    """Seconds left in the declare window, to a tenth, on the loop clock the
    window runs on. Rounded half up by floor so the offline server, which
    mirrors this, rounds the same double the same way; a whole number is
    sent as an int, as JavaScript writes it."""
    if phase != "declare" or room.declare_until is None:
        return None
    try:
        t = asyncio.get_running_loop().time()
    except RuntimeError:
        return None
    tenths = max(0, math.floor((room.declare_until - t) * 10 + 0.5))
    return tenths // 10 if tenths % 10 == 0 else tenths / 10


def _decision_key(room: Room) -> tuple | None:
    """Identity of the decision the table is waiting on: a new key restarts
    every owing seat's move clock."""
    game, rnd = room.game, room.round
    if game is None or rnd is None or game.game_over:
        return None
    if rnd.phase == "round_end":
        return (game.round_no, "round_end")
    if rnd.phase == "bury":
        return (game.round_no, "bury", rnd.turn)
    if rnd.phase == "play":
        return (game.round_no, "play", rnd.turn, len(rnd.history),
                len(rnd.trick.plays) if rnd.trick else 0)
    return None


def _owing_seats(room: Room) -> set[int]:
    """Human seats that owe the current decision, connected or not."""
    key = _decision_key(room)
    if key is None:
        return set()
    if key[1] == "round_end":
        return {i for i, sd in enumerate(room.seats)
                if not sd.is_bot and i not in room.ready}
    seat = room.round.turn
    if seat is None or room.seats[seat].is_bot:
        return set()
    return {seat}


def _timer_live(room: Room) -> bool:
    """Whether the move clock runs: the room has the move timer and at least
    two human seats (accounts or guests). Nobody waits on a lone player, so
    alone at a table they take as long as they like."""
    return room.move_timer and sum(
        1 for sd in room.seats if sd is not None and not sd.is_bot) >= 2


def _sync_move_timer(room: Room) -> None:
    """Start the clock of every seat that newly owes a decision (caller holds
    the lock). A no-op in a room without the move timer; with one human the
    clocks stand cleared, so a second human's arrival starts them fresh."""
    if not room.move_timer:
        return
    if not _timer_live(room):
        room.timer_key = None
        for sd in room.seats:
            if sd is not None:
                _clear_move_clock(sd)
        return
    key = _decision_key(room)
    owing = _owing_seats(room)
    fresh = key != room.timer_key
    room.timer_key = key
    for i, sd in enumerate(room.seats):
        if sd is None:
            continue
        if fresh:
            sd.expired_away = None
        if i not in owing:
            _clear_move_clock(sd)
        elif fresh or sd.turn_started is None:
            _clear_move_clock(sd)
            sd.turn_started = now()


def _clear_move_clock(seat: Seat) -> None:
    """No clock for this seat, and a full grace budget for its next one."""
    seat.turn_started = None
    seat.pause_used = 0.0
    seat.floor_used = False


def _away_clock(seat: Seat) -> tuple[float, float, float]:
    """For a dropped seat that owes a decision: the clock it had used when it
    paused (the drop, or the decision's start if that came later), how far
    its time away runs past the pause this decision still has (0 within
    it), and the seconds of that time away the pause covers."""
    paused_at = max(seat.left_at, seat.turn_started)
    away = max(0.0, now() - paused_at)
    pause_left = max(0.0, AWAY_PAUSE_MAX - seat.pause_used)
    over = max(0.0, away - pause_left)
    return paused_at - seat.turn_started, over, away - over


def _resume_move_clock(room: Room, seat: Seat) -> None:
    """A seat back from a drop while it owes a decision (caller holds the
    lock). Back within the pause the decision has left (AWAY_PAUSE_MAX in
    all), its clock takes up where it stood at the drop, with at least
    RETURN_MIN left the first time that floor is needed for this decision
    and no floor after; later, the time away past the pause has run on that
    clock, with no floor. A decision that changed while it was away starts
    a fresh clock in ``_sync_move_timer``."""
    if (not room.move_timer or seat.connected or seat.left_at is None
            or seat.turn_started is None):
        return
    used, over, paused = _away_clock(seat)
    seat.pause_used += paused
    if over <= 0.0:
        left = MOVE_TIMER - used
        if left < RETURN_MIN and not seat.floor_used:
            seat.floor_used = True
            left = RETURN_MIN
        left = min(MOVE_TIMER, left)
    else:
        left = max(0.0, MOVE_TIMER - used - over)
        if left <= 0.0:
            seat.expired_away = _decision_key(room)
    seat.turn_started = now() - (MOVE_TIMER - left)


def _away_timed_out(room: Room, seat: int) -> bool:
    """Has a dropped seat's move clock run out inside the hold? Its clock
    stood still for AWAY_PAUSE_MAX and then ran on; once the hold is over
    (``bot_announced``) or after a Leave, the takeover path covers it."""
    _sync_move_timer(room)
    sd = room.seats[seat]
    if (not _timer_live(room) or sd.is_bot or sd.connected or sd.away
            or sd.left_at is None or sd.turn_started is None
            or sd.bot_announced or sd.left_by_choice):
        return False
    used, over, _ = _away_clock(sd)
    if MOVE_TIMER - used - over > 0.0:
        return False
    sd.expired_away = room.timer_key
    return True


def _expired_away(room: Room, seat: int) -> bool:
    """Did the current decision's clock run out while this seat was away?"""
    key = room.seats[seat].expired_away
    return key is not None and key == _decision_key(room)


def _timed(room: Room, seat: int) -> bool:
    """Is this seat's move clock running? Connected humans only: a
    disconnected seat's clock is read by ``_away_timed_out``."""
    sd = room.seats[seat]
    return (_timer_live(room) and not sd.is_bot and sd.connected
            and sd.turn_started is not None)


def _turn_deadline(room: Room, seat: int) -> float | None:
    """Seconds this seat has left for the current decision (None if no clock
    runs for it, or the bot already plays for it)."""
    if not _timed(room, seat) or room.seats[seat].away:
        return None
    return round(max(0.0, MOVE_TIMER - (now() - room.seats[seat].turn_started)), 1)


def _timed_out(room: Room, seat: int) -> bool:
    _sync_move_timer(room)
    return (_timed(room, seat)
            and now() - room.seats[seat].turn_started >= MOVE_TIMER)


def _count_timeout(room: Room, seat: int) -> None:
    """The bot made a decision a present player let run out."""
    sd = room.seats[seat]
    if sd.away:
        return
    sd.timeouts_in_row += 1
    sd.timeouts_in_round += 1
    if (sd.timeouts_in_row >= AWAY_IN_A_ROW
            or sd.timeouts_in_round >= AWAY_PER_ROUND):
        sd.away = True
        sd.away_since = room.game.round_no if room.game is not None else 0


def _player_moved(room: Room, seat: int) -> None:
    """A real decision (or ``im_back``) from the seat's player: the seat is
    no longer away and its run of timeouts is broken."""
    sd = room.seats[seat]
    sd.away = False
    sd.away_since = None
    sd.timeouts_in_row = 0
    sd.expired_away = None


def _round_timeouts_reset(room: Room) -> None:
    for sd in room.seats:
        if sd is not None:
            sd.timeouts_in_round = 0


def _auto_mode(room: Room, seat: int) -> str | None:
    """How the bot may act for this seat without waiting: ``"bot"`` for a bot
    seat, ``"timeout"`` for a present player who is away, ``"takeover"`` for
    an absent player the bot already covers. The first cover of an absence
    stays with the watchdog, after TAKEOVER_AFTER, which also announces it."""
    sd = room.seats[seat]
    if sd.is_bot:
        return "bot"
    if room.move_timer and sd.connected and sd.away:
        return "timeout"
    if room.closing and not sd.connected:
        return "close"
    if ((sd.bot_announced or sd.left_by_choice)
            and _turn_eligible(room, seat, "takeover")):
        return "takeover"
    return None


def _move_timer_fields(room: Room, seat: int) -> dict[str, Any]:
    """Per-seat move-timer fields, in every room: a room without the move
    timer sends ``turn_deadline: None`` and ``away: False``."""
    return {
        # Seconds this seat has left on the move timer; null when no clock
        # runs for it. Ticked down locally, like takeover_in.
        "turn_deadline": _turn_deadline(room, seat),
        # The bot is playing every decision for this present player.
        "away": room.seats[seat].away,
    }


class _RoomCards:
    """A room seat's cards as its client refers to them: per-round card ids."""

    def __init__(self, room: Room, seat: int) -> None:
        self.room, self.seat = room, seat

    def hand(self, codes: list[str]) -> list[Any]:
        room, seat = self.room, self.seat
        id_pool = dict(room.ids[seat])
        hand = []
        for code in codes:
            # Total by construction: a bare next() here raises StopIteration
            # INSIDE a coroutine, which Python turns into RuntimeError and which
            # killed every subsequent broadcast to the room, not just this seat.
            # If the id map ever disagrees with the hand, mint a fresh handle and
            # carry on — ids are per-round client handles, and an unknown id sent
            # back is already rejected by codes_for().
            cid = next((i for i, c in id_pool.items() if c == code), None)
            if cid is None:
                cid = room.mint_card_id(seat, code)
            else:
                del id_pool[cid]
            hand.append({"id": cid, "code": code})
        return hand

    def option(self, codes: list[str]) -> list[Any]:
        return self.room.ids_for_codes(self.seat, codes)


def _room_round_result(room: Room, seat: int, core: dict[str, Any] | None, *,
                       guest: bool) -> dict[str, Any] | None:
    """The engine's round result with the room's entries: the levels the
    round was played at, this seat's rating line and why it is unranked."""
    if core is None:
        return None
    game = room.game
    assert game is not None
    out: dict[str, Any] = {}
    for key, value in core.items():
        out[key] = value
        # the levels the round was played at, so a reconnect onto the
        # result still shows the climb; older clients ignore it
        if key == "new_levels" and room.round_levels and room.round_levels[0] == game.round_no:
            out["old_levels"] = list(room.round_levels[1])
    out.update(ratings.round_payload(room, seat))
    # took this seat mid-round from an open table: not ranked for it;
    # a guest is not ranked at all; a casual round ranks nobody
    me = room.seats[seat]
    if me.joined_round == game.round_no and ratings.ranked(room):
        out["unranked"] = "joined"
    elif guest:
        out["unranked"] = "guest"
    return out


def state_for(room: Room, seat: int, *, to: rings.Holder | None = None) -> dict[str, Any]:
    """``seat``'s frame; ``to`` names who is sent it where that is not the seat's holder."""
    game = room.game
    rnd = room.round
    assert game is not None and rnd is not None
    room.sync_kitty()
    cards: CardForm = _RoomCards(room, seat)
    core = round_core(game, rnd, seat, card=cards)
    phase = core["phase"]
    banker = rnd.banker
    me = room.seats[seat]
    # a person with no account at a rated table: plays, is never rated
    guest = ratings.ranked(room) and not me.is_bot and me.user_id is None
    # the frame's guest flag also marks every person with no account at a
    # queue-matched table, rated or not
    guest_seat = guest or (room.matched and not me.is_bot and me.user_id is None)
    viewer = block_key(me)
    shown = rings.seen_by((to or me).user_id)
    return {
        "type": "state",
        "room": room.code,
        "you": seat,
        # The round-end tally lives here too: in-game broadcasts send ONLY
        # state_for, so without this the client's ready count was always
        # 0/N and "Next round" never disabled (2026-08-03).
        "ready": sorted(room.ready),
        "phase": phase,
        "players": [{
            "seat": s, "name": room.seats[s].name, "is_bot": room.seats[s].is_bot,
            "look": seat_look(room.seats[s]), **rings.field(room.seats[s], shown=shown),
            **({"home": list(room.companion_homes[s])} if s in room.companion_homes
               and seat_look(room.seats[s]) is not None else {}),
            "connected": room.seats[s].connected or room.seats[s].is_bot,
            "team": s % 2, "cards_left": len(rnd.hands[s]),
            "is_banker": banker == s,
            # Seconds until the bot covers this seat, so the table can show a
            # countdown instead of a bare "offline" (Jerry, 2026-08-03).
            # Clients tick it down locally: broadcasts are event-driven, not
            # per-second, and an absolute time would need clock agreement.
            # None once the owner pressed Leave: the bot already plays it
            "takeover_in": (None if room.seats[s].left_by_choice
                            else _takeover_in(room, s)),
            # Explicit three-way state instead of inferring it from is_bot:
            #   "human"     — a connected person is playing
            #   "bot"       — a permanent bot seat
            #   "bot_cover" — a bot covering a human who dropped
            "controller": _controller(room, s),
            # Seconds the absent owner keeps the right to reclaim. After it
            # expires anyone may claim the seat.
            "reserved_for": (room.seats[s].name
                             if _controller(room, s) == "bot_cover" else None),
            # Seconds the seat stays exclusively its owner's — the SAME
            # deadline the takeover countdown shows, so they cannot disagree.
            "reserved_secs": (_takeover_in(room, s)
                              if _reserved(room, s) else None),
            **_move_timer_fields(room, s),
            # the owner pressed Leave: "Bot (Alice left)", not a countdown
            "left": (room.seats[s].left_by_choice
                     and _controller(room, s) == "bot_cover"),
            # this viewer blocked the seat's occupant: their chat is not sent
            **({"blocked": True} if blocks.hides(viewer, block_key(room.seats[s])) else {}),
        } for s in range(4)],
        "hand": core["hand"],
        "levels": core["levels"],
        "games_won": core["games_won"],
        "banker": core["banker"],
        "trump": core["trump"],
        "turn": core["turn"],
        "declare_options": core["declare_options"],
        "passed": core["passed"],
        # Seconds left in the post-deal declare window (null outside it).
        # Ticked down locally, like turn_deadline.
        "declare_deadline": _declare_deadline(room, phase),
        "current_declaration": core["current_declaration"],
        "trick": core["trick"],
        "last_trick": core["last_trick"],
        "tricks_done": core["tricks_done"],
        "attacker_points": core["attacker_points"],
        "kitty_count": core["kitty_count"],
        "round_result": _room_round_result(room, seat, core["round_result"], guest=guest),
        "message": core["message"],
        "notice": core["notice"],
        "matched": room.matched,
        # the seat holding the opener's controls (Allow joiners)
        "opener": room.host,
        "allow_joiners": room.allow_joiners, "joining": _join_notices(room),
        "guest": guest_seat,
        # took this seat from an open table during this round: the round is
        # not ranked for them, and leaving it costs a queue wait (a casual
        # table's leave is free, so it is never set there). Always sent, so a
        # client that missed the round end (reconnect) clears its warning.
        "joined_round": (me.joined_round == game.round_no and rnd.phase != "round_end"
                         and ratings.ranked(room)),
        # the seat's holder before this player took it mid-round, at any
        # table, sent only during that round: the table names whose hand
        # they took; an older client ignores it
        **({"took_seat": {"name": me.took_from[0], "is_bot": me.took_from[1]}}
           if (me.took_from is not None and me.took_from[2] == game.round_no
               and rnd.phase != "round_end") else {}),
        # how many watch this table, and the latest "is watching" toast
        "watchers": spectate.players_field(room),
    }


class NotOpener(IllegalPlay):
    """A setting only the table's opener may change."""
    code = "not_opener"


def _pass_opener_mid_game(room: Room, gone: int) -> None:
    """The opener's controls pass to the next person round the table when
    the opener leaves a game in progress, whether the seat stays theirs for a
    bot to cover or goes back to a bot; with nobody left they stay."""
    if gone != room.host:
        return
    for k in range(1, 4):
        sd = room.seats[(gone + k) % 4]
        if sd is not None and not sd.is_bot and not sd.left_by_choice:
            room.host = (gone + k) % 4
            return


def room_json(room: Room, seat: int) -> dict:
    """The one frame a created room sends before its game starts, from which
    the client saves the room."""
    return {
        "type": "room", "room": room.code, "you": seat, "host": room.host,
        # the same seat as ``host``, named for what it is in the room panel
        "opener": room.host,
        "start_level": room.start_level,
        "matched": room.matched,
        "allow_joiners": room.allow_joiners,
        "bot_level": room.bot_level,
        "players": [{"seat": i, "name": s.name, "is_bot": s.is_bot,
                     "connected": s.connected or s.is_bot, "look": seat_look(s)}
                    for i, s in enumerate(room.seats) if s is not None],
    }


def seat_look(sd: Seat) -> str | None:
    """The companion look a person's seat shows (``accounts.account_look``);
    None for a bot seat, which shows an initial, and for a seat its person
    left by choice, which the bot plays now."""
    return None if sd.is_bot or sd.left_by_choice else accounts.account_look(sd.user_id, sd.device)


def listed_seat(sd: Seat, index: int) -> tuple[str, bool]:
    """A seat's name and bot flag wherever who sits where is listed: a seat
    left by choice is the bot's, under the name a bot seat has there."""
    if not sd.is_bot and sd.left_by_choice and not sd.connected:
        return sd.bot_name or f"Bot {index}", True
    return sd.name, sd.is_bot


def room_seats_json(room: Room, device: str | None = None,
                    user_id: int | None = None) -> dict:
    """Who sits where in ``room``, for a peek: each seat's name, whether a
    joiner may claim it and what plays it now. Never a token or an account.

    A seat left by choice lists as the bot's (``listed_seat``). At a
    casual table the peeking ``device`` or account that left it takes it back
    (``_join_room``'s left-seat rule): for them it is claimable and marked
    ``yours``, the seat their Join takes. A ranked table offers no leaver its
    seat. For anyone else its claim follows the reservation as for a drop."""
    # A ranked table's invite: its open seats only, and whether there is none.
    ranked_open = _open_seats(room, invite=True) if room.matched else None
    own_left = _left_seat_of(room, device, user_id) if not room.matched else None

    def seat_json(i: int, sd: Seat) -> dict:
        claimable = (i in ranked_open if ranked_open is not None
                     else i not in room.pending_joins
                     and (sd is own_left or sd.is_bot or (
                         not sd.connected and not _reserved(room, i))))
        name, is_bot = listed_seat(sd, i)
        gone = is_bot and not sd.is_bot
        return {"seat": i, "name": name, "is_bot": is_bot, "connected": sd.connected, "team": i % 2,
                # What the lobby actually needs to know:
                # a dropped human's seat can be taken too.
                "claimable": claimable,
                "reserved_secs": (_takeover_in(room, i)
                                  if _reserved(room, i) and not gone
                                  else None),
                "controller": ("bot" if sd.is_bot or gone else
                               "human" if sd.connected
                               else "bot_cover"),
                **({"yours": True} if sd is own_left and claimable else {})}

    return {
        "type": "room_seats",
        "room": room.code,
        "in_game": room.game is not None,
        **({"ranked": True, "full": not ranked_open}
           if room.matched else {}),
        "seats": [seat_json(i, sd) for i, sd in enumerate(room.seats)
                  if sd is not None],
    }


def room_table_frame(room: Room, seat: int) -> dict:
    """The ``table`` frame of a room as ``seat`` sees it: the same shape a
    queue table sends (``Matchmaker.table_frame``). Names only; the seat's
    resume token stays in ``resume``. Nothing in it ticks with the clock, so
    a broadcast resends it only on a real change."""
    seats = []
    for i in range(4):
        sd = room.seats[i] if i < len(room.seats) else None
        seat_out = {"seat": i, "team": i % 2, "state": "open", "name": None,
                    "you": i == seat, "ready": None, "reconnecting": False, "since": None,
                    "sit": None, "pair": False, "leader": False, "left": False,
                    "look": None}
        if sd is not None:
            gone = not sd.is_bot and sd.left_by_choice
            seat_out.update(state="bot" if sd.is_bot or gone else "taken", name=sd.name,
                            look=None if gone else seat_look(sd),
                            reconnecting=not sd.is_bot and not gone and not sd.connected,
                            left=gone)
        seats.append(seat_out)
    return {
        "type": "table", "code": room.code, "phase": "playing",
        "mode": "ranked" if ratings.ranked(room) else "casual",
        "you": seat, "opener": room.host, "seats": seats,
        "settings": {"allow_joiners": room.allow_joiners,
                     "start_level": room.start_level,
                     "bot_level": room.bot_level},
        "timers": {"bots": None},
        "your_ready": None, "waiting_for": None, "chat_log": room.code,
    }


def _send_table_frame(room: Room, i: int, seat: Seat) -> None:
    frame = room_table_frame(room, i)
    if frame != seat.table_sent:
        seat.table_sent = frame
        enqueue(seat, frame)


async def send(ws: WebSocket, payload: dict) -> None:
    """Direct send; only for sockets not yet bound to a seat."""
    try:
        await ws.send_json(payload)
    except Exception:
        pass


def block_key(seat: Seat) -> blocks.Key | None:
    """Who ``seat``'s occupant is to a block list: the account, else the
    guest's device id, else (no device key) the seat itself; None for a bot."""
    if seat.is_bot:
        return None
    if seat.user_id is not None:
        return seat.user_id
    if seat.queue_id is not None:
        return seat.queue_id
    if seat.device is not None:
        return guest_queue_id(seat.device)
    return f"seat:{seat.token}"


def _hidden(room: Room, viewer: Seat, line: dict) -> bool:
    return blocks.hides(block_key(viewer), room.chat_senders.get(line.get("id")))


def chat_post(room: Room, entry: dict, sender: blocks.Key | None = None) -> None:
    """Append with a room-scoped monotonic id and fan out.

    Ids let a client deduplicate: on attach it gets ONE chat_history snapshot
    for the room, then live events it can drop if already present. The old
    scheme replayed bare messages with no room and no id, so a reconnect
    doubled the log and a room switch leaked the previous room's lines
    (Codex ship gate P0-5).
    """
    room.chat_seq += 1
    entry = {**entry, "id": room.chat_seq, "room": room.code}
    room.chat.append(entry)
    del room.chat[:-CHAT_KEEP]
    if sender is not None:
        room.chat_senders[room.chat_seq] = sender
    first = room.chat[0]["id"]
    room.chat_senders = {i: k for i, k in room.chat_senders.items() if i >= first}
    for sd in room.seats:
        if sd is not None and not blocks.hides(block_key(sd), sender):
            enqueue(sd, {"type": "chat", **entry})


def chat_snapshot(room: Room, viewer: Seat) -> dict:
    """The room's scrollback as ``viewer`` sees it: without the lines of
    anyone it blocked."""
    return {"type": "chat_history", "room": room.code, "through_id": room.chat_seq,
            "messages": [line for line in room.chat if not _hidden(room, viewer, line)]}


def chat_system(room: Room, text: str, event: dict) -> None:
    """Post a system line into the room chat (joins, leaves, seat claims).

    Uses seat -1 so clients can style it apart from player messages; kept
    in the same scrollback so late joiners see who arrived before them.
    ``event`` (``system_event``) names the line's kind and participants, so
    a client words the line from those fields and never reads names out of
    ``text``, which stays the English line for clients that predate them.
    """
    chat_post(room, {"seat": -1, "name": "", "text": text, "t": time.time(), **event})


def system_event(kind: str, actor: str, target: str | None = None,
                 target_is_bot: bool = False) -> dict:
    """A system line's kind and participants. ``actor`` is always a person:
    "joined", "left", "disconnected", "reconnected", "reconnected_from_bot"
    (back from the bot covering them) and "bot_playing_for" (a bot covers
    them). A seat claim also names ``target``, the seat's previous holder:
    "took_seat" (``actor`` took ``target``'s seat) or "took_over" (``actor``
    took over for a dropped ``target``), with whether ``target`` was a bot."""
    event: dict = {"event": kind, "actor": actor}
    if target is not None:
        event.update(target=target, target_is_bot=target_is_bot)
    return event


def enqueue(seat: Seat, payload: dict) -> None:
    """Non-blocking send via the seat's writer task. A slow client fills its
    own queue (old snapshots are dropped) without stalling the room."""
    if seat.queue is None:
        return
    try:
        seat.queue.put_nowait(payload)
    except asyncio.QueueFull:
        try:
            seat.queue.get_nowait()  # drop oldest, keep newest
            seat.queue.put_nowait(payload)
        except asyncio.QueueEmpty:
            pass


def _receive_is_legal(ws: WebSocket) -> bool:
    """Would starlette still allow a receive on this socket?

    It must be APPLICATION_STATE, not client_state. starlette's
    receive_text/bytes/json all gate on application_state and raise
    'WebSocket is not connected' from it, and a send that fails with OSError
    sets application_state = DISCONNECTED while leaving client_state at
    CONNECTED. Checking client_state therefore reports "still connected" for
    exactly the socket that is about to raise (Codex, P2 on #643, reproduced
    against real starlette).
    """
    return getattr(ws, "application_state", None) is WebSocketState.CONNECTED


def _record_writer_exit(seat: "Seat", task: asyncio.Task) -> None:
    """Terminal, AUTHORITATIVE record of how a writer task ended.

    The in-body handlers cannot cover every case: a task cancelled before its
    coroutine takes its first step never runs the body at all, so it ends
    done() and cancelled() while the handler has recorded nothing (Codex, P2
    on #641). This callback fires for every completed task regardless, and
    reads the outcome from the TASK ITSELF rather than from whether some
    except clause happened to execute.

    Ownership-guarded for the same reason `_still_owns` is: a displaced
    writer must not stamp the seat the new socket already claimed.
    """
    if seat.writer is not task:
        return
    if seat.writer_exit is not None:
        return                      # the body already recorded it, with detail
    if task.cancelled():
        seat.writer_exit = "cancelled"
        return
    error = task.exception()
    if error is not None:           # body re-raised, or failed before its try
        seat.writer_exit = "error"
        seat.writer_error = f"{type(error).__name__}: {error}"
        logging.warning("websocket writer failed for seat %r: %s",
                        seat.name, seat.writer_error)
    else:
        seat.writer_exit = "returned"


def _start_writer(seat: "Seat", ws: WebSocket) -> asyncio.Task:
    """Spawn a seat's writer and attach its terminal record in ONE place, so
    no spawn path can exist without the diagnostic."""
    task = asyncio.create_task(_writer(ws, seat.queue, seat))
    seat.writer = task
    task.add_done_callback(lambda finished, s=seat: _record_writer_exit(s, finished))
    return task


def _still_owns(seat: "Seat | None") -> bool:
    """Is the calling writer still this seat's CURRENT writer?

    _attach displaces an old socket by cancelling its writer and then resetting
    the seat's fields. The cancelled writer's handler runs afterwards, so
    without this check a displaced writer stamps "cancelled" onto the seat that
    the NEW socket has already claimed -- reporting a dead writer for a
    perfectly healthy connection.
    """
    if seat is None:
        return False
    try:
        return seat.writer is asyncio.current_task()
    except RuntimeError:          # no running loop
        return False


async def _writer(ws: WebSocket, queue: asyncio.Queue,
                  seat: "Seat | None" = None) -> None:
    """Drain one seat's outbound queue to its socket.

    The writer still EXITS on an exception -- that behaviour is unchanged, and
    restarting it is a separate question. What changes is that it no longer
    exits silently. A swallowed exception here mutes the seat permanently while
    every other signal still says healthy: `connected` stays True, `enqueue`
    keeps accepting, and the queue just grows. That left #628 unfalsifiable
    from a log, because the one failure mode that explains the symptom is also
    the one that leaves no trace.

    Cancellation is recorded but NOT logged and NOT treated as an error: a
    displacement or detach cancels the writer as a matter of course. It is
    recorded anyway so that `writer_exit is None` carries real information --
    it means the writer is still running. Before this, a writer that died by
    cancellation was indistinguishable from one that never died, so a quiet
    seat ruled nothing out (Codex, reviewing #640).
    """
    try:
        while True:
            await ws.send_json(await queue.get())
    except asyncio.CancelledError:
        # Record, then RE-RAISE. Swallowing this would break cancellation for
        # every caller that awaits the task.
        if _still_owns(seat):
            seat.writer_exit = "cancelled"
        raise
    except Exception as error:
        detail = f"{type(error).__name__}: {error}"
        if _still_owns(seat):
            seat.writer_error = detail
            seat.writer_exit = "error"
        logging.warning(
            "websocket writer stopped for seat %r after %d queued frames: %s",
            getattr(seat, "name", None),
            queue.qsize(),
            detail,
        )


async def broadcast(room: Room) -> None:
    if room.pending_joins:
        _settle_joins(room)
    if room.game and room.round:
        _sync_move_timer(room)
    for i, seat in enumerate(room.seats):
        if seat is not None and seat.connected and not seat.is_bot:
            if room.game and room.round:
                enqueue(seat, state_for(room, i))
                _send_table_frame(room, i, seat)
            else:
                enqueue(seat, room_json(room, i))
    if room.game and room.round:
        # A newcomer waiting for the handover watches the seat it takes,
        # but holds none of its hidden cards until the seat is theirs: a
        # join abandoned before the handover must not have shown the hand.
        for i, pj in list(room.pending_joins.items()):
            pj.conn.push({**state_for(room, i, to=pj.conn), "joining_you": True,
                          "hand": [], "declare_options": []})


# ----------------------------------------------------------------- bot pump
def _unwatched(room: Room) -> bool:
    """A room with human seats and none of them connected: its bots play at
    EMPTY_ROOM_BOT_DELAY, unless it is closing."""
    if room.closing:
        return False
    humans = [s for s in room.seats if s is not None and not s.is_bot]
    return bool(humans) and not any(s.connected for s in humans)


# Why a room closed, as its room log's ``room_closed`` records it: the
# empty-room grace ran out, a closing room's owed round finished, a closing
# room's round never finished within the grace, or anything else (the last
# human's explicit Leave).
CLOSE_REASONS = frozenset({"empty_ttl", "round_finished", "aborted", "other"})


def _close_phase(room: Room) -> str:
    """The round's phase at a close, in the room log's coarse words."""
    rnd = room.round
    if rnd is None:
        return "lobby"
    if rnd.phase in ("deal", "declare"):
        return "declaring"
    return rnd.phase if rnd.phase in ("bury", "play", "round_end") else "lobby"


def _log_room_closed(room: Room, reason: str) -> None:
    """One ``room_closed`` line in a room that has a log (a game began), so
    a room closed after its humans went reads as closed, not as a stall."""
    if room.game is None:
        return
    try:
        rnd = room.round
        room.log_event("room_closed", reason=reason if reason in CLOSE_REASONS else "other",
                       phase=_close_phase(room),
                       tricks_played=min(25, len(rnd.history)) if rnd is not None else 0)
    except Exception:          # noqa: BLE001 - the record never stops a close
        pass


def _close_room(room: Room, reason: str = "other") -> None:
    """Unregister the room and cancel its tasks (caller holds the lock).
    The task running this call is left to return on its own."""
    if rooms.get(room.code) is room:
        _log_room_closed(room, reason)
        del rooms[room.code]
        MATCHMAKER.room_closed(room.code)
    room.closing = False
    for seat in sorted(room.pending_joins):
        if seat in room.pending_joins:
            _drop_join(room, seat, back_in_line=True, reason="table_closed",
                       message="That game ended. You are back in the queue.")
    current = asyncio.current_task()
    for task in (room.bot_task, room.deal_task, room.watchdog_task, room.cleanup_task):
        if task is not None and task is not current:
            task.cancel()


def _close_when_empty(room: Room, reason: str = "other") -> None:
    """No human is connected any more (caller holds the lock): close now,
    or, while a round in play still owes a rating, finish it first.
    ``reason`` is the room log's close reason for a close now."""
    if ratings.pending(room):
        room.closing = True
        if room.cleanup_task is None or room.cleanup_task.done():
            room.cleanup_task = asyncio.create_task(cleanup_room(room))
        kick_bots(room)
    else:
        _close_room(room, reason)


def current_actor(room: Room) -> int | None:
    rnd = room.round
    if rnd is None or rnd.turn is None or rnd.phase == "round_end":
        return None
    return rnd.turn


def _acting_bot(room: Room) -> Any:
    """The bot that decides for the room now: the served bot, or in a closing
    room the heuristic bot, so a round nobody is in runs no model search."""
    if not room.closing:
        return room.bot
    if room.closing_bot is None:
        room.closing_bot = make_bot("heuristic", seed=room.bot_seed)
    return room.closing_bot


def _keep_acting_bot(room: Room, used: Any, decided: Any) -> None:
    """Store ``decided`` (the copy that made a committed decision) in the slot
    of ``used``, the bot it was copied from."""
    if used is room.closing_bot and used is not None:
        room.closing_bot = decided
    else:
        room.bot = decided


def _log_play(room: Room, seat: int, cards: list[str], bot: bool,
              prev_last, decider: Any = None, *, submitted: list[str] | None = None) -> None:
    extra = {}
    attempt = cards if submitted is None else submitted
    if len(attempt) > len(cards):
        extra["attempted_cards"] = list(attempt)
        extra["engine_resolution"] = "failed_throw_forced"
    if bot:
        rec = getattr(room.bot if decider is None else decider,
                      "last_decision_record", None)
        if rec is not None:
            if sorted(rec.get("played", [])) != sorted(attempt):
                raise RuntimeError(
                    "bot decision record/play mismatch: record says "
                    f"{rec.get('played')}, server received {attempt}")
            extra["decision"] = rec
    room.log_event("play", seat=seat, cards=cards, bot=bot, **extra)
    rnd = room.round
    if rnd and rnd.last_trick is not None and rnd.last_trick is not prev_last:
        lt = rnd.last_trick
        room.log_event("trick", winner=lt.winner, points=lt.points,
                       plays=[{"seat": p.seat, "cards": p.cards}
                              for p in lt.plays])



def _observe_committed_play(room: Room) -> None:
    """Let the COMMITTED room bot read the public failed-throw notice (#707 S8).

    Where this hook lives, and why.  A ``Round.notice`` is posted by the commit
    of a failed throw and replaced by the next one, so a ledger that reads it
    only inside the bot's own decisions misses notices (#745).  The decision
    runs on a deep-copied snapshot (`_snapshot_bot_turn`) against a deep-copied
    round, BEFORE the play commits -- it cannot see its own throw's notice, and
    the whole copy is discarded when the commit is stale.  So the read must
    happen (1) after ``rnd.play`` on the LIVE round, (2) under ``room.lock`` on
    the three commit paths (`bot_step`, `_commit_bot_turn`, the human play in
    `handle_action`), and (3) on ``room.bot`` AS IT IS AFTER THE COMMIT -- in
    `_commit_bot_turn` that is ``snapshot.bot_copy``, which has just become the
    room bot and persists to the next turn.  Reading on the snapshot inside
    `_compute_bot_turn` would be too early and, on a stale commit, lost.

    Best-effort and bounded: a bot without `observe_public` (every non-PV bot)
    is skipped, and nothing raised here reaches the game loop -- the play has
    already committed and is logged; a failed read must never desync a room.
    A flag-off PV bot's `observe_public` is itself a no-op.
    """
    observe = getattr(room.bot, "observe_public", None)
    if observe is None:
        return
    try:
        observe(room.round)
    except Exception as exc:  # never into the loop; the play is already committed
        logging.warning("room %s observe_public failed: %s: %s",
                        room.code, type(exc).__name__, exc)


def pending_ready(room: Room) -> set[int]:
    """Connected humans who have not yet confirmed the round end."""
    return {i for i, sd in enumerate(room.seats)
            if not sd.is_bot and sd.connected} - room.ready


async def advance_if_all_ready(room: Room) -> bool:
    """Start the next round once every CONNECTED human has confirmed.

    Called both when someone clicks and when someone drops: a player who
    leaves during the round-end screen must stop being counted, or the
    remaining players wait forever on a browser that is never coming back
    (Jerry, 2026-08-03).
    """
    rnd, game = room.round, room.game
    if game is None or rnd is None or rnd.phase != "round_end" or game.game_over:
        return False
    # A disconnected seat's kept confirmation alone never starts a round:
    # someone at the table must be there to see it.
    if pending_ready(room) or not any(
            i in room.ready for i, sd in enumerate(room.seats)
            if sd is not None and not sd.is_bot and sd.connected):
        return False
    room.ready.clear()
    new_game = game.result is not None and game.result.point_scored
    game.start_round()
    room.index_round()
    _round_timeouts_reset(room)
    # everyone seated now starts this round, so it is ranked for them
    room.round_end_joins.clear()
    for sd in room.seats:
        if sd is not None:
            sd.joined_round = None
    if new_game:
        # the levels restarted: the bots' level is chosen again, from this
        # round's ordered rating read (``run_deal`` settles it)
        ranked_bots.begin_game(room)
    else:
        # a relaxed level is re-checked from this round's ordered rating
        # read, and rises if a rating crossed its line (``run_deal``)
        ranked_bots.begin_round(room)
    _log_round_start(room)
    saved_games.round_started(room)
    ratings.round_started(room)
    _spawn_room_task(room, "deal_task", run_deal(room))
    return True


def _log_round_start(room: Room) -> int | None:
    rnd, game = room.round, room.game
    assert rnd is not None and game is not None
    players = [{"seat": i, "name": name, "is_bot": is_bot} for i, seat in enumerate(room.seats)
               if seat is not None for name, is_bot in [listed_seat(seat, i)]]
    # Room logs never carry account ids (test_no_log_record_carries_the_account);
    # seats map to accounts through the game_players links instead.
    # ``bot_policy`` names what plays the bot seats, so a relaxed room's
    # rounds (``bot_level`` "standard") stay out of the served bot's tallies;
    # a ranked room with Beginner or Standard opponents logs that level, and
    # names those seats (``standard_seats``); a round whose level is chosen
    # (a game's first) or rises (a later round) logs it in a ``bot_levels``
    # record once it is read. The log is server-only.
    standard = ranked_bots.standard(room)
    offset = room.log_event("round_start", deck=rnd.deck, banker=rnd.banker,
                   trump_rank=rnd.trump_rank, levels=list(game.levels),
                   players=players, bot_seed=room.bot_seed,
                   bot_policy=getattr(room.bot, "policy_name", type(room.bot).__name__),
                   bot_level=ranked_bots.log_level(room) or "advanced",
                   ranked=ratings.ranked(room),
                   **({"standard_seats": sorted(standard)} if standard else {}))
    spectate.round_started(room, offset)
    return offset


def _log_seat(room: Room, kind: str, seat: Seat, reason: str, **fields: Any) -> None:
    """A seat's presence change (``seat_disconnected``, ``seat_reconnected``,
    ``seat_left``) in a started game; a lobby keeps no log of its own.
    ``fields`` are extra record fields (never an address, device or name)."""
    if room.game is not None and seat in room.seats:
        room.log_event(kind, seat=room.seats.index(seat), reason=reason, **fields)


def _log_play_refused(room: Room, seat: int, msg: dict, error: IllegalPlay) -> None:
    """A human play the server refused, with the cards it named (unknown ids
    are kept as ids). The record reveals a hand, so ``saved_games`` never
    serves it (it is not in ``PUBLIC_KEYS``)."""
    rnd = room.round
    if room.game is None or rnd is None:
        return
    ids = msg.get("card_ids")
    ids = ids[:64] if isinstance(ids, list) else []
    attempted = [room.ids[seat].get(i, i)
                 if isinstance(i, int) and not isinstance(i, bool) else None
                 for i in ids]
    room.log_event("play_refused", seat=seat, attempted_cards=attempted,
                   phase=rnd.phase, turn=rnd.turn,
                   code=getattr(error, "code", None) or type(error).__name__,
                   reason=str(error))


def _finish_round(room: Room) -> None:
    """Score the finished round, noting the levels it was played at first."""
    game = room.game
    assert game is not None
    played_at = game.levels
    game.finish_round()
    room.round_levels = (game.round_no, played_at)
    _log_round_end(room)


def _log_round_end(room: Room) -> None:
    r = room.game.result if room.game else None
    if r is None:
        return
    written = room.log_event("round_end", attacker_points=r.attacker_points,
                   kitty=r.kitty_cards, kitty_points=r.kitty_points,
                   winner_team=r.winner_team, level_change=r.level_change,
                   new_levels=list(r.new_levels), next_banker=r.next_banker,
                   game_over=r.game_over, games_won=list(r.games_won),
                   point_scored=r.point_scored)
    spectate.round_ended(room, written is not None)
    # who played the round out, and when, captured once for both writers
    finish = accounts.round_finish(room)
    saved_games.round_ended(room, r, finish)
    ratings.round_ended(room, r, finish)
    _joined_round_ended(room)
    if room.closing:
        _close_room(room, "round_finished")


def bot_step(room: Room, seat: int) -> bool:
    """One bot decision for ``seat`` (caller holds the lock). True if acted."""
    game, rnd = room.game, room.round
    if game is None or rnd is None or game.game_over:
        return False
    try:
        if rnd.phase == "bury":
            cards = room.bot.decide_bury(rnd, seat)
            room.sync_kitty()
            rnd.bury(seat, cards)
            room.remove_codes(seat, cards)
            room.log_event("bury", seat=seat, cards=cards, bot=True)
        elif rnd.phase == "play":
            prev_last = rnd.last_trick
            cards = room.bot.decide_play(rnd, seat)
            rnd.play(seat, cards)
            # a failed throw plays fewer cards than attempted — mirror what
            # the ENGINE recorded, not what the bot asked for
            played = actual_play_after(rnd, seat, prev_last)
            room.remove_codes(seat, played)
            _log_play(room, seat, played, True, prev_last, submitted=cards)
            _observe_committed_play(room)
        else:
            return False
        if rnd.phase == "round_end" and game.result is None:
            _finish_round(room)
        return True
    except IllegalPlay as e:  # bot bug — shouldn't happen; skip safely
        rnd.message = f"Bot error at seat {seat}: {e}"
        return False


@dataclass(frozen=True)
class _BotTurnSnapshot:
    """Immutable ownership token plus isolated state used by one search."""

    game_token: Game
    round_token: Round
    round_copy: Round
    bot_copy: Any
    seat: int
    phase: str
    mode: str
    owner_left_at: float | None
    play_cursor: tuple[int, int] | None
    # copied from the closing room's heuristic bot, not the served bot
    closing_bot: bool = False
    # the level the seat's bot played at (``ranked_bots.level_of``): a
    # commit after it changed is stale
    level: str = "advanced"


@dataclass(frozen=True)
class _BotTurnDecision:
    snapshot: _BotTurnSnapshot
    cards: list[str]
    # the level the search actually played at (``ranked_bots.played_level``
    # of the bot it called); declaring and burying are always the served bot's
    level: str = "advanced"


@dataclass(frozen=True)
class _PreparedBotTurn:
    decision: _BotTurnDecision
    compute_seconds: float
    pacing_seconds: float
    turn_seconds: float


def _turn_eligible(room: Room, seat: int, mode: str, *,
                   owner_left_at: float | None = None) -> bool:
    if current_actor(room) != seat or not 0 <= seat < len(room.seats):
        return False
    owner = room.seats[seat]
    if mode == "bot":
        return owner.is_bot
    if mode == "close":
        return room.closing and not owner.is_bot and not owner.connected
    if mode == "takeover":
        return (
            not owner.is_bot
            and not owner.connected
            and owner.left_at is not None
            and (owner_left_at is None or owner.left_at == owner_left_at)
            and (owner.left_by_choice or now() - owner.left_at >= TAKEOVER_AFTER)
        )
    if mode == "timeout":
        if not room.move_timer or owner.is_bot:
            return False
        if not owner.connected:
            return _away_timed_out(room, seat)
        return owner.away or _timed_out(room, seat)
    raise ValueError(f"unknown bot-turn mode {mode!r}")


def _snapshot_bot_turn(room: Room, seat: int, mode: str
                       ) -> _BotTurnSnapshot | None:
    """Copy a currently eligible turn while the caller holds ``room.lock``.

    Search must not read the live round after the lock is released.  The bot is
    copied too: if a player claims the seat while search is running, discarding
    the result must also discard its RNG/counter advance.
    """
    game, rnd = room.game, room.round
    if (game is None or rnd is None or game.game_over
            or not _turn_eligible(room, seat, mode)):
        return None
    bot = _acting_bot(room)
    # a closing room's heuristic bot has no level
    level = ranked_bots.level_of(room, seat) if bot is room.bot else "advanced"
    bot_copy = copy.deepcopy(bot)
    ranked_bots.pin(bot_copy, seat, level)
    return _BotTurnSnapshot(
        game_token=game,
        round_token=rnd,
        round_copy=copy.deepcopy(rnd),
        bot_copy=bot_copy,
        seat=seat,
        phase=rnd.phase,
        mode=mode,
        owner_left_at=room.seats[seat].left_at,
        play_cursor=(len(rnd.history), len(rnd.trick.plays)) if rnd.phase == "play" else None,
        closing_bot=bot is not room.bot,
        level=level,
    )


def _compute_bot_turn(snapshot: _BotTurnSnapshot) -> _BotTurnDecision:
    rnd, bot, seat = snapshot.round_copy, snapshot.bot_copy, snapshot.seat
    if snapshot.phase == "bury":
        cards = bot.decide_bury(rnd, seat)
    elif snapshot.phase == "play":
        cards = bot.decide_play(rnd, seat)
    else:
        raise IllegalPlay(f"Bot cannot act during {snapshot.phase}.")
    level = ranked_bots.played_level(bot) if snapshot.phase == "play" else snapshot.level
    return _BotTurnDecision(snapshot=snapshot, cards=list(cards), level=level)


async def _compute_bot_turn_off_loop(
        snapshot: _BotTurnSnapshot) -> _BotTurnDecision:
    """Run isolated CPU search without starving every WebSocket room.

    Cancellation is deferred until the worker exits so a cancelled room cannot
    accumulate orphaned report-LCB searches.  This no longer protects live
    mutation—the worker has none—but it keeps CPU ownership bounded.
    """
    worker = asyncio.create_task(
        asyncio.to_thread(_compute_bot_turn, snapshot),
        name=f"bot-search-{snapshot.seat}",
    )
    cancelled: asyncio.CancelledError | None = None
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError as exc:
            cancelled = exc
    result = worker.result()
    if cancelled is not None:
        raise cancelled
    return result


def _search_free_play(snapshot: _BotTurnSnapshot) -> bool:
    """Admission follows the pinned player, even if the live seat changes."""
    if snapshot.phase != "play":
        return False
    bot = snapshot.bot_copy
    if isinstance(bot, ranked_bots.RankedBots):
        if snapshot.level not in ranked_bots.RELAXED_LEVELS:
            return False
        bot = bot.relaxed
    # Keep the optional scorer module off the Advanced-only path.
    if getattr(bot, "mode", None) != "search_free":
        return False
    return isinstance(bot, _relaxed_play_module().RelaxedBot)


async def _paced_bot_step(room: Room, seat: int, *,
                          turn_started: float | None = None,
                          mode: str = "bot",
                          minimum_turn_seconds: float | None = None,
                          ) -> _PreparedBotTurn | None:
    """Search an isolated snapshot while the live room remains claimable."""
    if turn_started is None:
        turn_started = time.perf_counter()
    # The served pace (no explicit minimum) is the one that slows an empty
    # room; a caller's explicit minimum, such as 0 in tests, stands as given.
    served_pace = minimum_turn_seconds is None
    if served_pace:
        minimum_turn_seconds = BOT_DELAY
    async with room.lock:
        snapshot = _snapshot_bot_turn(room, seat, mode)
    if snapshot is None:
        return None
    compute_started = time.perf_counter()
    if advanced_bot.searches(snapshot.bot_copy):
        def emit(kind, **fields):
            # ``phase`` (bury / play) lets a log reader separate bury search
            # time from play search time; the room log otherwise records only
            # the queue/run/complete stages and their elapsed seconds.
            room.log_event("model_search", seat=seat, mode=mode,
                           policy=getattr(snapshot.bot_copy, "policy_name", "W32"),
                           phase=snapshot.phase, event=kind, **fields)
        try:
            decision = await run_model_search(
                lambda: _compute_bot_turn_off_loop(snapshot), emit,
                search_free=_search_free_play(snapshot))
        except Exception:
            # No silent policy downgrade or commit of a partially advanced
            # snapshot. Leave the live state/RNG intact and make the failure
            # visible; an operator can roll back or a human claim the seat.
            async with room.lock:
                if room.round is snapshot.round_token:
                    room.round.message = "Model search failed; claim this seat or contact the host."
                    await broadcast(room)
            raise
    else:
        decision = await _compute_bot_turn_off_loop(snapshot)
    compute_seconds = time.perf_counter() - compute_started
    pacing_seconds = max(
        0.0, minimum_turn_seconds - (time.perf_counter() - turn_started))
    if pacing_seconds:
        await asyncio.sleep(pacing_seconds)
    # An empty room plays slowly. The wait is re-read in slices, so a human
    # connecting cuts it short.
    while served_pace and _unwatched(room):
        remaining = EMPTY_ROOM_BOT_DELAY - (time.perf_counter() - turn_started)
        if remaining <= 0:
            break
        await asyncio.sleep(min(remaining, EMPTY_ROOM_POLL))
        pacing_seconds += min(remaining, EMPTY_ROOM_POLL)
    turn_seconds = time.perf_counter() - turn_started
    return _PreparedBotTurn(
        decision=decision,
        compute_seconds=compute_seconds,
        pacing_seconds=pacing_seconds,
        turn_seconds=turn_seconds,
    )


def _level_changed(room: Room, decision: _BotTurnDecision) -> bool:
    """The level the search played at is not the seat's level now (a ranked
    table's Standard seat became a person's partner during the search, or a
    seat check started or ended): the decision is discarded and the turn
    searched again at the live level."""
    snapshot = decision.snapshot
    if snapshot.closing_bot:
        return False
    return (snapshot.level != ranked_bots.level_of(room, snapshot.seat)
            or (snapshot.phase == "play" and decision.level != snapshot.level))


def _turn_moved_on(room: Room, decision: _BotTurnDecision) -> bool:
    """In the same round, the decision the search was for has been made by
    someone else: the live turn is a later one. A new round, or a turn that
    is still the searched one, is not a move on."""
    snapshot = decision.snapshot
    rnd = room.round
    if (room.game is not snapshot.game_token or rnd is not snapshot.round_token
            or rnd is None):
        return False
    if rnd.phase != snapshot.phase or rnd.turn != snapshot.seat:
        return True
    return (snapshot.phase == "play"
            and snapshot.play_cursor != (len(rnd.history), len(rnd.trick.plays)))


def _commit_bot_turn(room: Room, prepared: _PreparedBotTurn) -> bool:
    """Commit only if snapshot ownership and the live turn are unchanged.

    The caller holds ``room.lock``.  A claim, reconnect, human play, new round,
    or takeover-state change makes the speculative result stale.  In that case
    both the action and the cloned bot RNG/counters are discarded.
    """
    decision = prepared.decision
    snapshot = decision.snapshot
    if (room.game is not snapshot.game_token
            or room.round is not snapshot.round_token
            or room.round is None
            or room.round.phase != snapshot.phase
            # The fourth player can win and immediately lead. Seat and phase
            # then match an OLD snapshot, but the previous follow is not a
            # decision for the new lead. Store this outside round_copy because
            # speculative policy code may mutate its isolated copy.
            or (snapshot.phase == "play" and snapshot.play_cursor !=
                (len(room.round.history), len(room.round.trick.plays)))
            or not _turn_eligible(
                room, snapshot.seat, snapshot.mode,
                owner_left_at=snapshot.owner_left_at)
            or _level_changed(room, decision)):
        return False
    ranked_bots.unpin(snapshot.bot_copy)
    # read before the move below starts a new decision
    expired_away = _expired_away(room, snapshot.seat)
    if snapshot.closing_bot:
        room.closing_bot = snapshot.bot_copy
    else:
        room.bot = snapshot.bot_copy
    rnd = room.round
    seat = snapshot.seat
    try:
        if snapshot.phase == "bury":
            room.sync_kitty()
            rnd.bury(seat, decision.cards)
            room.remove_codes(seat, decision.cards)
            room.log_event("bury", seat=seat, cards=decision.cards, bot=True)
        elif snapshot.phase == "play":
            prev_last = rnd.last_trick
            rnd.play(seat, decision.cards)
            played = actual_play_after(rnd, seat, prev_last)
            room.remove_codes(seat, played)
            _log_play(room, seat, played, True, prev_last,
                      decider=snapshot.bot_copy, submitted=decision.cards)
            # on the served bot: ``snapshot.bot_copy`` unless the room is closing
            _observe_committed_play(room)
        else:  # guarded by snapshot construction; fail closed on corruption
            return False
        if snapshot.mode == "close":
            # the bot played for an absent player: rated as a takeover
            room.seats[seat].bot_announced = True
        if (rnd.phase == "round_end" and not room.seats[seat].connected
                and snapshot.mode in ("takeover", "timeout")):
            # The bot covered a dropped player's final card, after the hold
            # or after their clock ran out while away: the round end below
            # reads this flag when it rates the absence.
            room.seats[seat].bot_announced = True
        if snapshot.mode == "timeout" and not expired_away:
            # A clock that ran out while the seat was away is not a strike,
            # whether or not the seat is back by now: its absence is rated by
            # the hold. Counted here, once per committed action and
            # before the round end below captures ratings: a final-card
            # timeout that makes the seat away must be rated as away.
            _count_timeout(room, seat)
        if rnd.phase == "round_end" and room.game.result is None:
            _finish_round(room)
    except IllegalPlay as exc:
        rnd.message = f"Bot error at seat {seat}: {exc}"
        return False
    return True


def _log_bot_timing(room: Room, prepared: _PreparedBotTurn, *,
                    acted: bool) -> None:
    snapshot = prepared.decision.snapshot
    bury_fields = {}
    if snapshot.phase == "bury":
        record = getattr(snapshot.bot_copy, "last_bury_record", None)
        if isinstance(record, dict) and record.get("schema") in (
                "cwv-bury-policy-v1", "cwv-bury-fallback-v1"):
            bury_fields = {
                "bury_search_status": ("fallback" if record["schema"] == "cwv-bury-fallback-v1"
                                       else "complete"),
                "bury_requested_arm": record["arm"],
                "bury_fallback_reason": record.get("reason"),
                "bury_error_class": record.get("error_class"),
            }
            for name in ("bury_belief_fallbacks", "bury_belief_prep_ms", "bury_belief_prep_slow"):
                if name in record:
                    bury_fields[name] = record[name]
    prior_fields = {}
    # PLAY ONLY, and that is load-bearing.  `room.bot = snapshot.bot_copy` keeps the
    # bot between turns and `decide_bury` never touches `_prior_diagnostics`, so on a
    # bury turn the attribute still holds the PREVIOUS play turn's admission figures.
    # Logging those under phase="bury" would write a number that was never measured
    # for that decision.  The play side is kept honest at the other end, by
    # `CWVPriorAdmissionBot.decide_play` clearing the attribute on entry -- the
    # TRACTOR_LOCK early return never reaches `_candidates`, so clearing there alone
    # is not enough.
    diagnostic = (getattr(snapshot.bot_copy, "_prior_diagnostics", None)
                  if snapshot.phase == "play" else None)
    if isinstance(diagnostic, dict):
        # The admission prior already builds this per decision; until now nothing
        # carried it off the machine, so how much of the wide tail the threshold
        # actually prunes in real play was unmeasurable from the room logs (#419).
        # Logging only: read after the decision, never consulted by it.
        prior_fields = {
            "prior_triggered": bool(diagnostic.get("triggered")),
            "prior_legal_count": diagnostic.get("legal_count"),
            "prior_threshold": (diagnostic.get("threshold")
                                if not diagnostic.get("triggered")
                                else (diagnostic.get("recipe") or {}).get("threshold")),
        }
        if diagnostic.get("triggered"):
            prior_fields.update(
                prior_union_size=diagnostic.get("union_size"),
                prior_anchors_added=diagnostic.get("anchors_added"),
                prior_pool_actions=diagnostic.get("pool_action_count"),
                prior_pool_evaluations=diagnostic.get("pool_evaluations"),
                prior_seconds=round(float(diagnostic.get("prior_seconds") or 0.0), 6),
            )
    room.log_event(
        "bot_timing", seat=snapshot.seat, phase=snapshot.phase,
        policy=getattr(
            snapshot.bot_copy, "policy_name",
            type(snapshot.bot_copy).__name__),
        mode=snapshot.mode,
        compute_seconds=round(prepared.compute_seconds, 6),
        pacing_seconds=round(prepared.pacing_seconds, 6),
        turn_seconds=round(prepared.turn_seconds, 6),
        event_loop_offloaded=True,
        snapshot_isolated=True,
        acted=acted,
        stale_discarded=not acted,
        **prior_fields,
        **bury_fields,
    )


async def pump_bots(room: Room) -> None:
    while True:
        turn_started = time.perf_counter()
        async with room.lock:
            seat = current_actor(room)
            mode = None if seat is None else _auto_mode(room, seat)
            if mode is None:
                return
        prepared = await _paced_bot_step(
            room, seat, turn_started=turn_started, mode=mode,
            minimum_turn_seconds=0.0 if room.closing else None)
        if prepared is None:
            # the turn was no longer eligible at the snapshot: another actor
            # may have moved between the pick above and the snapshot, and a
            # kick it sent then started no second pump. Go on only when the
            # live actor or its mode changed, so an unchanged state exits.
            async with room.lock:
                live = current_actor(room)
                live_mode = None if live is None else _auto_mode(room, live)
            if live_mode is not None and (live, live_mode) != (seat, mode):
                continue
            return
        async with room.lock:
            acted = _commit_bot_turn(room, prepared)
            _log_bot_timing(room, prepared, acted=acted)
            if not acted:
                # another actor moved this turn while the search ran: the
                # pump goes on to the live turn, since a kick that came while
                # this task was still running started no second pump
                if (_level_changed(room, prepared.decision)
                        or _turn_moved_on(room, prepared.decision)):
                    continue
                return
            await broadcast(room)


async def watchdog_tick(room: Room) -> bool:
    """One takeover check. Returns True if a bot acted for an absent human.

    Split out of the loop so tests can drive it with an injected clock rather
    than sleeping through TAKEOVER_AFTER (Codex ship gate P0-3).
    """
    return await _watchdog_body(room)


async def _watchdog_body(room: Room) -> bool:
    """Cover one expired disconnected turn without blocking reconnection."""
    if rooms.get(room.code) is not room:
        return False
    async with room.lock:
        if rooms.get(room.code) is not room:
            return False
        seat = current_actor(room)
        if (seat is None
                or not _turn_eligible(room, seat, "takeover")):
            return False
        if room.seats[seat].bot_announced or room.seats[seat].left_by_choice:
            # an announced cover, or the seat of someone who left, moves at
            # the served pace through pump_bots;
            # here it only restarts a pump that is not running
            kick_bots(room)
            return False
    prepared = await _paced_bot_step(
        room, seat, mode="takeover", minimum_turn_seconds=0.0)
    if prepared is None:
        return False
    async with room.lock:
        if rooms.get(room.code) is not room:
            return False
        owner = room.seats[seat]
        # read before the commit, which announces a final-card cover itself
        was_announced = owner.bot_announced
        acted = _commit_bot_turn(room, prepared)
        _log_bot_timing(room, prepared, acted=acted)
        if not acted:
            return False
        if not was_announced:
            owner.bot_announced = True
            chat_system(room, f"bot is playing for {owner.name} "
                              f"(disconnected)",
                        system_event("bot_playing_for", owner.name))
        await broadcast(room)
        kick_bots(room)
        return True


async def move_timer_tick(room: Room) -> bool:
    """One move-timer check. Returns True if the bot decided for a present
    player (a play, a bury or a round-end Next). Tests drive it with an
    injected clock."""
    if rooms.get(room.code) is not room or not room.move_timer:
        return False
    async with room.lock:
        if rooms.get(room.code) is not room:
            return False
        _sync_move_timer(room)
        rnd, game = room.round, room.game
        if rnd is None or game is None or game.game_over:
            return False
        if rnd.phase == "round_end":
            readied = False
            for s in sorted(_owing_seats(room)):
                sd = room.seats[s]
                if not sd.connected:
                    continue
                if sd.away:
                    room.ready.add(s)
                    readied = True
                elif _timed_out(room, s):
                    room.ready.add(s)
                    if not _expired_away(room, s):
                        _count_timeout(room, s)
                    readied = True
            if not readied:
                return False
            if not await advance_if_all_ready(room):
                await broadcast(room)
            return True
        seat = current_actor(room)
        if seat is None or not _turn_eligible(room, seat, "timeout"):
            return False
        if _auto_mode(room, seat) == "timeout":
            # a present seat that is away has one actor, the bot pump; here
            # the tick only restarts a pump that is not running
            kick_bots(room)
            return False
    prepared = await _paced_bot_step(
        room, seat, mode="timeout", minimum_turn_seconds=0.0)
    if prepared is None:
        return False
    async with room.lock:
        if rooms.get(room.code) is not room:
            return False
        acted = _commit_bot_turn(room, prepared)
        _log_bot_timing(room, prepared, acted=acted)
        if not acted:
            return False
        await broadcast(room)
        kick_bots(room)
        return True


async def watchdog(room: Room) -> None:
    """If the turn-holder is a disconnected human for TAKEOVER_AFTER seconds,
    the bot plays their turn so the game can't stall forever. In a room with
    the move timer it also enforces MOVE_TIMER for present players."""
    while True:
        await asyncio.sleep(MOVE_TIMER_POLL if room.move_timer else 5.0)
        if rooms.get(room.code) is not room:
            return
        await _watchdog_body(room)
        if room.move_timer:
            await move_timer_tick(room)


async def cleanup_room(room: Room) -> None:
    """Close the room only after ROOM_TTL with no humans connected, so a
    refresh or network blip can reclaim the seat and resume the game; the
    bots play slowly meanwhile. A closing room still open after ROOM_TTL
    closes without its round."""
    await asyncio.sleep(ROOM_TTL)
    async with room.lock:
        if any(s.connected for s in room.seats if s is not None and not s.is_bot):
            return
        if room.cleanup_task is asyncio.current_task():
            room.cleanup_task = None
        if room.closing:
            _close_room(room, "aborted")       # the round it waited for never ended
        else:
            _close_when_empty(room, "empty_ttl")


def kick_bots(room: Room) -> None:
    seat = current_actor(room)
    if seat is not None and _auto_mode(room, seat) is not None:
        if room.bot_task is None or room.bot_task.done():
            _spawn_room_task(room, "bot_task", pump_bots(room))


# ---------------------------------------------------------------- room tasks
def _record_room_task_exit(room: "Room", attr: str, task: asyncio.Task) -> None:
    """Terminal record of how a room task ended, from the TASK ITSELF (the
    same design as ``_record_writer_exit``); ownership-guarded so a replaced
    task does not stamp its successor's slot."""
    if getattr(room, attr, None) is not task:
        return
    if task.cancelled():
        room.task_exits[attr] = "cancelled"
        return
    error = task.exception()
    if error is not None:
        room.task_exits[attr] = f"error: {type(error).__name__}: {error}"
        logging.warning("room %s %s failed: %s: %s", room.code, attr,
                        type(error).__name__, error)
    else:
        room.task_exits[attr] = "returned"


def _spawn_room_task(room: "Room", attr: str, coro) -> asyncio.Task:
    """Spawn ``coro`` as ``room.<attr>`` with its terminal record attached in
    ONE place, so no spawn path can exist without the diagnostic (#628)."""
    task = asyncio.create_task(coro)
    setattr(room, attr, task)
    room.task_exits.pop(attr, None)
    task.add_done_callback(lambda finished, r=room, a=attr: _record_room_task_exit(r, a, finished))
    return task


# ---------------------------------------------------------------- deal task
def _declare_logger(room: Room, seat: int, bot, *, final: bool):
    """Keep the admission split on the completion, even for overlapping searches."""
    queue_seconds = None

    def emit(kind, **fields):
        nonlocal queue_seconds
        if kind == "running":
            queue_seconds = fields["elapsed_seconds"]
        elif kind == "completed":
            fields.update(final=final, queue_seconds=queue_seconds)
        room.log_event("model_search", seat=seat, mode="bot", phase="declare",
                       policy=getattr(bot, "policy_name", "W32"),
                       event=kind, **fields)

    return emit


def _commit_declaration(room: Room, rnd: Round, seat: int, *, cards: list[str], bot: bool) -> None:
    rnd.declare(seat, cards)
    # The first frame of the new call can precede the next poll by a bot search.
    if room.declare_until is not None:
        room.declare_until = max(room.declare_until, asyncio.get_running_loop().time() + DECLARE_EXTEND)
    room.log_event("declare", seat=seat, cards=cards, bot=bot)


async def _bot_declares(room: Room, seats: list[int], final: bool = False) -> bool:
    """Declare without holding the room lock during optional model search.

    Callers must NOT hold the lock. Each decision sees the last committed
    declaration. A concurrent human declaration or seat claim invalidates the
    speculative bot state as well as its cards. The flag-off path stays inline.
    """
    original_round = room.round
    complete = True
    for s in seats:
        async with room.lock:
            rnd = room.round
            if (rnd is not original_round or rnd is None
                    or rnd.phase not in ("deal", "declare")):
                return False
            if s >= len(room.seats) or not room.seats[s].is_bot:
                continue
            bot = _acting_bot(room)
            declaring = ranked_bots.declarer(bot, s)
            value_declare = getattr(declaring, "value_declare", False)
            gate = getattr(declaring, "declare_gate", None)
            # Most dealt cards cannot trigger value evaluation. Keep those
            # calls inline before copying or queueing behind another room's
            # model search. Unknown bot implementations stay on the safe
            # off-loop path; only the bot's own gate can certify a cheap call.
            gated = value_declare and (not callable(gate) or gate(rnd, s, final)[1])
            if not gated:
                cards = bot.decide_declare(rnd, s, final=final)
                if cards:
                    try:
                        _commit_declaration(room, rnd, s, cards=cards, bot=True)
                    except IllegalPlay:
                        pass
                    else:
                        # every declaration reaches the table as it commits
                        await broadcast(room)
                continue
            game, owner = room.game, room.seats[s]
            phase, declaration = rnd.phase, rnd.declaration
            hands = tuple(tuple(hand) for hand in rnd.hands)
            round_copy, bot_copy = copy.deepcopy(rnd), copy.deepcopy(bot)
            # bound now: the seats can change while the search is queued
            deciding = ranked_bots.declarer(bot_copy, s)

        # The shared admission wrapper retains its permit through cancellation
        # and drains the thread before returning: no orphan declaration workers.
        # PVSearchBot retains its own cooperative serving budget and heuristic
        # fallback; this wiring does not select a new deployment budget.
        cards = await run_model_search(
            lambda: asyncio.to_thread(deciding.decide_declare, round_copy, s,
                                      final=final),
            _declare_logger(room, s, deciding, final=final))
        async with room.lock:
            if (room.game is not game or room.round is not rnd
                    or _acting_bot(room) is not bot or rnd.phase != phase
                    or ranked_bots.declarer(bot, s) is not declaring
                    or rnd.declaration is not declaration
                    or tuple(tuple(hand) for hand in rnd.hands) != hands
                    or s >= len(room.seats) or room.seats[s] is not owner
                    or not owner.is_bot):
                complete = False
                continue
            if cards:
                try:
                    _commit_declaration(room, rnd, s, cards=cards, bot=True)
                except IllegalPlay:
                    # A rejected answer counts as a pass on this unchanged table.
                    continue
            _keep_acting_bot(room, bot, bot_copy)
            record = getattr(deciding, "last_declare_record", None)
            if record is not None:
                room.log_event("declare_decision", seat=s, record=record, bot=True)
            if cards:
                await broadcast(room)
    return complete


def _spawn_async_mid_deal_task(
    room: Room,
    original_round: Any,
    game: Any,
    owner: Any,
    bot: Any,
    seat: int,
    in_flight: dict[int, asyncio.Task],
    dirty: set[int],
    cancelling: list[bool],
) -> None:
    """Snapshot the live round/bot and register one async mid-deal declare task (caller holds lock)."""
    declaration = original_round.declaration
    round_copy = copy.deepcopy(original_round)
    # bound now: the seats can change before the task runs
    declaring, deciding = ranked_bots.declarer(bot, seat), ranked_bots.declarer(copy.deepcopy(bot), seat)
    task = asyncio.create_task(
        _run_async_mid_deal_declare(
            room, original_round, game, owner, bot, declaring, deciding, round_copy,
            seat, declaration, in_flight, dirty, cancelling,
        )
    )
    in_flight[seat] = task


async def _run_async_mid_deal_declare(
    room: Room,
    original_round: Any,
    game: Any,
    owner: Any,
    bot: Any,
    declaring: object,
    deciding: Any,
    round_copy: Any,
    seat: int,
    declaration: Any,
    in_flight: dict[int, asyncio.Task],
    dirty: set[int],
    cancelling: list[bool],
) -> None:
    """Run one mid-deal gated bot declaration off the deal loop and commit if still valid."""
    cards = await run_model_search(
        lambda: asyncio.to_thread(deciding.decide_declare, round_copy, seat, final=False),
        _declare_logger(room, seat, deciding, final=False),
    )
    async with room.lock:
        rnd = room.round
        still_valid_seat = (
            room.game is game
            and rnd is original_round
            and rnd is not None
            and rnd.phase in ("deal", "declare")
            and seat < len(room.seats)
            and room.seats[seat] is owner
            and owner.is_bot
        )
        if not still_valid_seat:
            return
        live = _acting_bot(room)
        if (rnd.declaration is not declaration or live is not bot
                or ranked_bots.declarer(live, seat) is not declaring):
            # Recheck against the new call, or with the seat's new bot, instead of committing a stale answer.
            dirty.add(seat)
        else:
            # Keep the shared bot identity stable for other seats. Only the copy's record changes.
            committed = False
            if cards:
                try:
                    _commit_declaration(room, rnd, seat, cards=cards, bot=True)
                    committed = True
                except IllegalPlay:
                    committed = False
            record = getattr(deciding, "last_declare_record", None)
            if record is not None and (not cards or committed):
                room.log_event("declare_decision", seat=seat, record=record, bot=True)
            if committed:
                await broadcast(room)

        if seat in dirty and not cancelling[0]:
            dirty.discard(seat)
            bot = live
            declaring = ranked_bots.declarer(bot, seat)
            value_declare = getattr(declaring, "value_declare", False)
            gate = getattr(declaring, "declare_gate", None)
            gated = value_declare and (not callable(gate) or gate(rnd, seat, False)[1])
            if gated:
                _spawn_async_mid_deal_task(
                    room, rnd, game, owner, bot, seat, in_flight, dirty, cancelling,
                )
            elif not value_declare:
                inline_cards = bot.decide_declare(rnd, seat, final=False)
                if inline_cards:
                    try:
                        _commit_declaration(room, rnd, seat, cards=inline_cards, bot=True)
                    except IllegalPlay:
                        pass
                    else:
                        await broadcast(room)


async def _schedule_async_mid_deal_declare(
    room: Room,
    original_round: Any,
    seat: int,
    in_flight: dict[int, asyncio.Task],
    dirty: set[int],
    cancelling: list[bool],
) -> None:
    """Handle one dealt card's bot declare without blocking the card-dealing loop.

    Cheap/ungated checks stay inline; gated value-declare searches spawn at most
    one background task per bot seat at a time, marking the seat dirty when a new
    card arrives during an active search so one fresh re-evaluation runs when it ends.
    """
    async with room.lock:
        rnd = room.round
        if rnd is not original_round or rnd is None or rnd.phase not in ("deal", "declare"):
            return
        if seat >= len(room.seats) or not room.seats[seat].is_bot:
            return
        active = in_flight.get(seat)
        if active is not None and not active.done():
            dirty.add(seat)
            return
        bot = _acting_bot(room)
        declaring = ranked_bots.declarer(bot, seat)
        value_declare = getattr(declaring, "value_declare", False)
        gate = getattr(declaring, "declare_gate", None)
        gated = value_declare and (not callable(gate) or gate(rnd, seat, False)[1])
        if not gated:
            cards = bot.decide_declare(rnd, seat, final=False)
            if cards:
                try:
                    _commit_declaration(room, rnd, seat, cards=cards, bot=True)
                except IllegalPlay:
                    pass
                else:
                    await broadcast(room)
            return
        dirty.discard(seat)
        _spawn_async_mid_deal_task(
            room, rnd, room.game, room.seats[seat], bot, seat, in_flight, dirty, cancelling,
        )


async def _drain_async_declares(
    in_flight: dict[int, asyncio.Task],
    dirty: set[int],
    cancelling: list[bool],
    *,
    cancel: bool = True,
) -> None:
    """Finish or cancel and fully drain all in-flight mid-deal bot declare tasks.

    Shields each child await from caller cancellation so cancelling the parent
    deal task during a natural end-of-deal drain cancels every owned worker,
    finishes draining them all, and then re-raises the caller's CancelledError.
    """
    if cancel:
        cancelling[0] = True
        dirty.clear()
    current = asyncio.current_task()
    baseline_cancels = current.cancelling() if current is not None else 0
    caller_cancelled = False

    while in_flight:
        tasks = list(in_flight.values())
        in_flight.clear()
        if cancel or caller_cancelled:
            for task in tasks:
                if not task.done():
                    task.cancel()
        for task in tasks:
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    if current is not None and current.cancelling() > baseline_cancels:
                        caller_cancelled = True
                        while current.cancelling() > baseline_cancels:
                            current.uncancel()
                        cancelling[0] = True
                        dirty.clear()
                        for other in tasks:
                            if not other.done():
                                other.cancel()
                        for other in in_flight.values():
                            if not other.done():
                                other.cancel()
                    elif task.done():
                        break
                except Exception:
                    # logged once below, from the finished task
                    break
            if task.done() and not task.cancelled():
                exc = task.exception()
                if exc is not None:
                    logging.warning("async mid-deal declare failed: %s: %s", type(exc).__name__, exc)
    if caller_cancelled:
        raise asyncio.CancelledError


def _pending_declare_replies(room: Room, rnd: Round, wave: list[int], *,
                             before: dict | None, complete: bool) -> list[int]:
    """A pass answers only the declaration that seat saw."""
    current = rnd.declaration
    if not complete:
        return list(range(4))
    if current is before:
        return []
    if not current or current == before or current["seat"] not in wave or not room.seats[current["seat"]].is_bot:
        # A replaced snapshot or human call needs a fresh sweep.
        return list(range(4))
    # The caller and subsequent seats already acted on this declaration.
    # A counter in a partial wave also reopens seats outside that wave.
    answered = wave[wave.index(current["seat"]):]
    return [s for s in range(4) if s not in answered and room.seats[s].is_bot and rnd.declare_options(s)]


async def run_deal(room: Room) -> None:
    """Stream the deal card by card, then run the declare grace window."""
    rnd = room.round
    assert rnd is not None
    room.declare_until = None
    loop = asyncio.get_event_loop()
    published: list[float] = []
    in_flight: dict[int, asyncio.Task] = {}
    dirty: set[int] = set()
    cancelling: list[bool] = [False]
    normal_exit = False

    async def pace() -> None:
        # The declare search runs inside the gap between card frames.
        if room.closing:
            await asyncio.sleep(0.0)
        elif published:
            wait = published[-1] + DEAL_DELAY - loop.time()
            if wait > 0:
                await asyncio.sleep(wait)

    try:
        while True:
            await pace()
            async with room.lock:
                if room.round is not rnd:
                    return
                if rnd.phase != "deal":
                    normal_exit = True
                    break
                seat, idx, code = rnd.deal_next()
                room.ids[seat][idx] = code
                if rnd.phase == "declare" and not ASYNC_DEAL_DECLARES:
                    # An unbounded async drain could restart a provisional countdown.
                    room.declare_until = asyncio.get_running_loop().time() + DECLARE_GRACE
                # Time card publications only, excluding intermediate declaration frames.
                await broadcast(room)
                published.append(loop.time())
            if ASYNC_DEAL_DECLARES:
                await _schedule_async_mid_deal_declare(room, rnd, seat, in_flight, dirty, cancelling)
            else:
                await _bot_declares(room, [seat])
            async with room.lock:
                if room.round is not rnd:
                    return
    finally:
        if in_flight:
            await _drain_async_declares(in_flight, dirty, cancelling, cancel=not normal_exit)

    if ASYNC_DEAL_DECLARES:
        # the end-of-deal drain awaited searches, so the round may have been replaced
        async with room.lock:
            if room.round is not rnd:
                return

    # a ranked game's bot level, read while the cards were dealt; card play
    # starts only after the declare window this task closes
    await ranked_bots.settle_game(room, make_relaxed_bot, make_beginner_bot)
    pending = list(range(4))
    last_declaration = rnd.declaration
    deadline = None
    while True:
        if deadline is not None:
            await asyncio.sleep(0.0 if room.closing else 0.25)
        async with room.lock:
            if room.round is not rnd or rnd.phase != "declare":
                return
            before = rnd.declaration
            wave = pending if before is last_declaration else list(range(4))
            if wave and deadline is not None:
                deadline = max(deadline, loop.time() + DECLARE_EXTEND)
        complete = not wave or await _bot_declares(room, wave, final=True)
        async with room.lock:
            if room.round is not rnd or rnd.phase != "declare":
                return
            pending = _pending_declare_replies(room, rnd, wave, before=before, complete=complete)
            last_declaration = rnd.declaration
            if wave:
                for s in range(4):
                    if room.seats[s].is_bot and s not in pending:
                        rnd.passed.add(s)
            if deadline is None:
                room.declare_until = deadline = loop.time() + DECLARE_GRACE
                await broadcast(room)
                continue
            # A search can consume the old deadline before a new call commits.
            if last_declaration is not before:
                deadline = max(deadline, loop.time() + DECLARE_EXTEND)
            waiting = any(not s.is_bot and s.connected and i not in rnd.passed for i, s in enumerate(room.seats))
            if pending or (waiting and loop.time() < deadline):
                if deadline != room.declare_until:
                    room.declare_until = deadline
                    await broadcast(room)
                continue
            room.declare_until = None
            rnd.finalize_declare()
            timing = {}
            if len(published) == 4 * HAND_SIZE and not room.closing:
                timing = {"deal_seconds": published[-1] - published[0],
                          "card_gap_seconds": max(b - a for a, b in pairwise(published))}
            room.log_event("trump", suit=rnd.trump_suit or "NT",
                           rank=rnd.trump_rank, banker=rnd.banker,
                           declared=rnd.declaration is not None, **timing)
            await broadcast(room)
            kick_bots(room)
            return


# ------------------------------------------------------------------ actions
# Room codes guard entry to a table, so they come from the OS generator,
# never a stream another draw could reveal.
_ROOM_CODE_RNG = secrets.SystemRandom()


def live_deck_rng() -> Any:
    """A live table's deck generator: the OS's, since a table's decks are
    shown after each round and must not let anyone predict the next one.
    The one seam a seeded harness replaces to deal known decks."""
    return secrets.SystemRandom()


def new_code() -> str:
    return matchmaking.new_code(
        lambda c: c in rooms or MATCHMAKER.has_code(c), _ROOM_CODE_RNG)


def _card_ids(msg: dict) -> list[int]:
    ids = msg.get("card_ids")
    if (not isinstance(ids, list) or not ids
            or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)
            or len(set(ids)) != len(ids)):
        raise IllegalPlay("Invalid card selection.")
    return ids


class SameDevice(IllegalPlay):
    """A ranked game with two human seats on one device."""


def _refusal(exc: Exception) -> dict:
    """The ``error`` frame a refused action sends back: ``same_device``, an
    ``IllegalPlay`` with its code (if any) and message, and anything else,
    malformed input, as "Invalid request."."""
    if isinstance(exc, SameDevice):
        return {"type": "error", "code": "same_device", "message": str(exc)}
    if isinstance(exc, IllegalPlay):
        code = getattr(exc, "code", None)
        return {"type": "error", **({"code": code} if code else {}), "message": str(exc)}
    return {"type": "error", "message": "Invalid request."}


def _start_game(room: Room) -> None:
    """Start the room's game (caller holds the lock and checked who may)."""
    if room.matched and _same_device_humans(room):
        raise SameDevice("Two players here share one device; a ranked game "
                         "needs one device per player.")
    # A bot plays every seat nobody took, in that seat.
    room.seats = [sd if sd is not None else Seat(name=f"Bot {i}", is_bot=True)
                  for i, sd in enumerate([*room.seats, *[None] * (4 - len(room.seats))])]
    if ratings.ranked(room):
        room.start_level = RANKS[0]      # every rated game starts at the same level
        ranked_bots.begin_game(room)
    if not room.matched:
        # An open table names its people by queue id, so the queue never
        # offers a seat here to someone already sitting at it.
        for sd in room.seats:
            if not sd.is_bot and sd.queue_id is None:
                sd.queue_id = (sd.user_id if sd.user_id is not None
                               else guest_queue_id(sd.device) if sd.device else None)
    # games_to_win=None: a table keeps playing. Holding A scores a
    # point and the levels restart, rather than ending the session.
    room.game = Game(rng=live_deck_rng(),
                     start_level=room.start_level, games_to_win=None)
    if room.resume is not None:
        # The engine reads a game's levels and banker only through these
        # two fields, so setting them before the first round starts the
        # table exactly where the saved game left off.
        room.game.level_idx = [RANKS.index(level) for level in room.resume["levels"]]
        room.game.banker = room.resume["banker"]
        room.game.games_won = list(room.resume.get("games_won") or (0, 0))
    ACTIVITY.games_started += 1
    room.game.start_round()
    room.index_round()
    _round_timeouts_reset(room)
    saved_games.start(room, _log_round_start(room), LOG_DIR)
    ratings.start(room)
    _spawn_room_task(room, "deal_task", run_deal(room))
    if room.watchdog_task is None or room.watchdog_task.done():
        room.watchdog_task = asyncio.create_task(watchdog(room))


async def handle_action(room: Room, seat: int, msg: dict) -> None:
    """Caller holds room.lock. Raises IllegalPlay on bad input."""
    t, game, rnd = msg.get("type"), room.game, room.round
    if t == "start_game":
        # The creator's start, sent for them by ``create_room``: the one way
        # a room's game begins.
        if room.game:
            raise IllegalPlay("Game already started.")
        if seat != room.host:
            raise IllegalPlay("Only the host can start.")
        _start_game(room)
    elif t in tables.LOBBY:
        # a room exists only to play its game, so a lobby control has
        # nothing left to set
        raise IllegalPlay("Game already started.")
    elif game is None or rnd is None:
        raise IllegalPlay("Game not started.")
    elif t == "chat":
        text = chat_filter.mask(str(msg.get("text", "")).strip()[:CHAT_MAX_LEN])
        if not text:
            return
        sender = block_key(room.seats[seat])
        if not limits.allow(limits.ROOM_CHATS, f"{room.code}:{seat}") or (
                sender is not None and not limits.allow(limits.ROOM_CHATS, f"id:{sender}")):
            raise IllegalPlay("Too many messages; wait a minute.")
        room.log_event("chat", seat=seat, text=text, bot=False)
        chat_post(room, {"seat": seat, "name": room.seats[seat].name,
                         "text": text, "t": time.time(), **matchmaking.quick_phrase(msg)},
                  sender=sender)
        return
    elif t == "allow_joiners":
        # A join already waiting for its trick still goes ahead.
        if room.seats[seat].is_bot:
            raise IllegalPlay("This table takes no joiners.")
        if seat != room.host:
            raise NotOpener("Only the table's opener sets Allow joiners.")
        room.allow_joiners = msg.get("on") is True
    elif t == "im_back":
        # Returning gives an outstanding decision a fresh clock.
        sd = room.seats[seat]
        was_away = sd.away
        _player_moved(room, seat)
        if was_away and sd.turn_started is not None:
            sd.turn_started = now()
    elif t == "declare":
        codes = room.codes_for(seat, _card_ids(msg))
        _commit_declaration(room, rnd, seat, cards=codes, bot=False)
        _player_moved(room, seat)
    elif t == "pass_declare":
        call = " ".join(rnd.declaration["cards"]) if rnd.declaration else ""
        if msg.get("seen_call", call) != call:
            return
        rnd.pass_declare(seat)
        _player_moved(room, seat)
    elif t == "bury":
        room.sync_kitty()
        ids = _card_ids(msg)
        codes = room.codes_for(seat, ids)
        rnd.bury(seat, codes)
        room.remove_ids(seat, ids)
        room.log_event("bury", seat=seat, cards=codes, bot=False)
        _player_moved(room, seat)
    elif t == "play":
        ids = _card_ids(msg)
        codes = room.codes_for(seat, ids)
        prev_last = rnd.last_trick
        rnd.play(seat, codes)
        # a failed throw may have played different (fewer) cards than sent;
        # the play landed either in the open trick or the just-closed one
        if rnd.trick and rnd.trick.plays:
            played = rnd.trick.plays[-1].cards
        else:
            assert rnd.last_trick is not None
            played = next(p.cards for p in rnd.last_trick.plays if p.seat == seat)
        if sorted(played) == sorted(codes):
            room.remove_ids(seat, ids)
        else:
            room.remove_codes(seat, played)
        _log_play(room, seat, played, False, prev_last, submitted=codes)
        # a human's play is a committed play too: the room bot's ledger must see
        # the notice it posts (or replaces) before the bot's next turn
        _observe_committed_play(room)
        _player_moved(room, seat)
    elif t == "next_round":
        if rnd.phase != "round_end":
            raise IllegalPlay("Round not finished.")
        if game.game_over:
            raise IllegalPlay("Game is over.")
        # Wait for EVERY connected human to confirm, so nobody's review of
        # the round gets cut short by a faster clicker (Jerry, 2026-08-03).
        room.ready.add(seat)
        _player_moved(room, seat)
        if not await advance_if_all_ready(room):
            await broadcast(room)
    else:
        raise IllegalPlay(f"Unknown action: {t}")

    rnd = room.round
    if rnd and rnd.phase == "round_end" and room.game and room.game.result is None:
        _finish_round(room)


async def _start_created_room(room: Room, me: Seat) -> None:
    """Every ``create_room``, with or without ``start: true``: the creator's
    own ``start_game``, sent for them, so every start check applies and a bot
    takes every empty seat. A refusal discards the room: the creator gets the
    ``error``, then ``left``, through its writer so they arrive in order, and
    ``rooms_created`` counts only a room that started."""
    async with room.lock:
        try:
            await handle_action(room, room.seats.index(me), {"type": "start_game"})
        except Exception as e:
            refusal = _refusal(e)
        else:
            ACTIVITY.rooms_created += 1
            await broadcast(room)
            kick_bots(room)
            return
        enqueue(me, refusal)
        enqueue(me, {"type": "left"})
        if rooms.get(room.code) is room:
            del rooms[room.code]
            MATCHMAKER.room_closed(room.code)
        # the socket returns to the lobby on its next frame, as a displaced
        # seat's does, and the seat's token resumes nothing
        me.removed = True
        me.token = secrets.token_urlsafe(12)


async def _resume_point(user_id: int | None, game_id: Any) -> dict | None:
    """The ``create_room`` ``resume_from`` option: a saved game of the
    signed-in caller's own account. None refuses it (a guest, another
    account's game, an unknown id, no level data)."""
    if user_id is None or not isinstance(game_id, str):
        return None
    return await accounts.STORE.run(saved_games.resume_point, user_id, game_id)


def _resume_refusal(resume: dict, user_id: int) -> dict | None:
    """Why the saved game ``resume`` names may not continue now (an
    ``error`` frame), or None. Any table still playing that game refuses it,
    so one game never runs at two tables. A ranked game keeps the queue's
    rules: not while the account plays another ranked game, nor during its
    queue cooldown. Read with no await before the room is registered, so two
    Continues of one game cannot both pass."""
    game_id = resume["game_id"]
    for room in rooms.values():
        link = room.saved_game
        if ((link is not None and link.id == game_id)
                or (room.resume is not None and room.resume.get("game_id") == game_id)):
            return {"type": "error", "code": "resume_unavailable",
                    "message": RESUME_UNAVAILABLE_MESSAGE}
    if not resume.get("ranked"):
        return None
    if _account_playing(user_id) is not None:
        return {"type": "error", "code": "resume_unavailable",
                "message": ACCOUNT_PLAYING_MESSAGE}
    until = MATCHMAKER.cooldowns.get(user_id, 0.0)
    if until > MATCHMAKER.clock():
        return {"type": "error", "code": "cooldown", "message": INVITE_REFUSALS["cooldown"],
                "cooldown_until": until}
    return None


RESUME_UNAVAILABLE_MESSAGE = "That game can't be continued."


# A guest's device key, ``?device=`` on the socket URL: a random 128-bit
# url-safe token the client keeps (22 base64url characters, or up to 64).
# It stays in memory; it is never logged, stored or sent to anyone.
DEVICE_KEY_RE = re.compile(r"[A-Za-z0-9_-]{22,64}")
# device key -> that guest's queue id: -1, -2, ... in order of first use, so
# a reconnect from the same device keeps its place, pair and cooldown.
GUEST_IDS = limits.GuestIds()


def device_key(raw: Any) -> str | None:
    """The socket's device key, or None when absent or malformed."""
    return raw if isinstance(raw, str) and DEVICE_KEY_RE.fullmatch(raw) else None


def guest_queue_id(device: str) -> int:
    """The negative queue id of the guest on ``device``."""
    return GUEST_IDS.id_for(device)


@dataclass
class _Caller:
    """Who one socket is, as its handlers read it: each read is at the time
    of the call, so an account deleted while the socket stays open reads as
    signed out from then on."""
    ws: WebSocket
    conn: matchmaking.Conn
    user_id: int | None           # the handshake's account; None for a guest
    device: str | None
    guest_id: int | None          # the device's guest queue id, for a guest
    # The same device's guest id when this socket is signed in: the guest
    # signed in here.
    signed_in_guest: int | None
    # The client's address, for the per-address limits; never logged.
    ip: str = "unknown"

    def account_id(self) -> int | None:
        return None if self.user_id is None or accounts.is_deleted(self.user_id) else self.user_id

    def player_name(self, raw: Any) -> str:
        # ``conn.name`` is the account's current name: ``rename_user`` keeps
        # it up to date. A client-sent name is a guest's only.
        if self.account_id() is not None:
            return self.conn.name or "Player"
        return chat_filter.mask(str(raw or "Player"))

    def queue_id(self) -> int | None:
        # The queue's identity for this socket: the account, else the
        # device's guest id; None for a deleted account or a guest whose
        # client sent no device key, which the queue refuses.
        return self.account_id() if self.user_id is not None else self.guest_id


BUSY_MESSAGE = limits.BUSY_MESSAGE
SLOW_DOWN_MESSAGE = "Too many requests; wait a minute."


def _room_capacity() -> bool:
    """Whether the whole-server room cap admits one more room. Every room
    insertion asks this with no await between the answer and the insertion,
    so two opens cannot both take the last place."""
    return len(rooms) < limits.MAX_ROOMS


def _room_refusal(ip: str) -> dict | None:
    """Why ``ip`` may not open a room now (an ``error`` frame), or None."""
    if not _room_capacity():
        return {"type": "error", "code": "server_busy", "message": BUSY_MESSAGE}
    if (sum(1 for r in rooms.values() if r.origin_ip == ip) >= limits.ROOMS_PER_IP
            or not limits.allow(limits.CREATES, ip)):
        return {"type": "error", "code": "rate_limited", "message": SLOW_DOWN_MESSAGE}
    return None


async def _create_room(caller: _Caller, msg: dict) -> tuple[Room, Seat, int] | None:
    """A ``create_room``: the new room, its creator's seat and that seat's
    generation, its game started (or, refused, discarded with the seat
    removed); None when the request is refused before any room exists."""
    ws, device = caller.ws, caller.device
    account_id, player_name = caller.account_id, caller.player_name
    # Absent means "the standard game"; PRESENT AND WRONG is
    # refused rather than coerced, so a client sending a level
    # this server does not know cannot silently get a game at
    # rank 2 while its own UI claims otherwise.
    start_level = msg.get("start_level")
    if start_level is None:
        start_level = RANKS[0]
    elif start_level not in RANKS:
        await send(ws, {"type": "error", "code": "bad_start_level",
                        "message": "Unknown starting level."})
        return None
    # Bots: absent (or null) means the served bot; present and not one of
    # ``matchmaking.BOT_LEVELS`` is refused, as a wrong level is. A saved
    # game keeps the served bot.
    bot_level = msg.get("bot_level")
    if bot_level is None:
        bot_level = "advanced"
    elif bot_level not in matchmaking.BOT_LEVELS:
        await send(ws, {"type": "error", "code": "bad_setting",
                        "message": "Bots is Beginner, Standard or Advanced."})
        return None
    resume = None
    if "resume_from" in msg:
        resume = await _resume_point(account_id(), msg.get("resume_from"))
        if resume is None:
            await send(ws, {"type": "error", "code": "resume_unavailable",
                            "message": RESUME_UNAVAILABLE_MESSAGE})
            return None
    uid = account_id()
    refused = _room_refusal(caller.ip)
    if refused is None and resume is not None:
        refused = (_resume_refusal(resume, uid) if uid is not None
                   else {"type": "error", "code": "resume_unavailable",
                         "message": RESUME_UNAVAILABLE_MESSAGE})
    if refused is not None:
        await send(ws, refused)
        return None
    # A ranked saved game continues as a ranked table, as the queue builds
    # one: rated rounds, the move timer, the leaver rules and queue-only
    # joins.
    ranked = bool(resume is not None and resume.get("ranked"))
    room = Room(code=new_code(), start_level=start_level, resume=resume,
                origin_ip=caller.ip, matched=ranked, move_timer=ranked, queued=ranked,
                bot_level=bot_level if resume is None else "advanced")
    rooms[room.code] = room
    # Through _attach, as every seat: it bumps the generation and issues
    # the resume token, so the creator has an identity and an overlapping
    # refresh takes this seat back rather than adding a second one.
    me = Seat(name=player_name(msg.get("name")), user_id=uid,
              device=device, queue_id=uid if ranked else None)
    if resume is None:
        room.seats.append(me)
    else:
        # the creator back in their saved seat, a bot in each other
        bots = iter(range(1, 4))
        room.seats = [me if i == resume["seat"]
                      else Seat(name=f"Bot {next(bots)}", is_bot=True)
                      for i in range(4)]
        room.host = resume["seat"]
    my_gen = _attach(room, me, ws)
    # The client saves a room only from a room frame, so
    # one goes out before the start begins the game.
    await broadcast(room)
    await _start_created_room(room, me)
    return room, me, my_gen


def _lookup_allowed(ip: str) -> bool:
    """One more code lookup from ``ip``: under its lookup rate and its
    budget of codes that named nothing."""
    return limits.misses_left(ip) and limits.allow(limits.LOOKUPS, ip)


async def _peek_room(caller: _Caller, msg: dict) -> None:
    """A ``peek_room``: who is sitting where, without joining; the lobby
    offers a seat picker from it for a game in progress."""
    ws, conn, account_id = caller.ws, caller.conn, caller.account_id
    asked = matchmaking.normalize_code(msg.get("room"))
    if not _lookup_allowed(caller.ip):
        await send(ws, {"type": "error", "code": "room_not_found",
                        "peek": asked[:matchmaking.CODE_LEN * 2],
                        "message": SLOW_DOWN_MESSAGE})
        return
    target = rooms.get(asked)
    if target is None:
        # Any other code is a queued table's or nothing,
        # read on the lookup limit. Past it the answer is
        # the ``room_not_found`` every client's peek
        # consumer already settles on, so a pending peek
        # never waits on a new refusal. ``peek`` echoes
        # the asked code, so a reply is matched by code.
        echo = asked[:matchmaking.CODE_LEN * 2]
        if not MATCHMAKER.lookup_allowed(conn, account_id()):
            await send(ws, {"type": "error", "code": "room_not_found",
                            "peek": echo,
                            "message": "Too many requests; wait a minute."})
            return
        # a room wins a code both could hold
        seats = MATCHMAKER.peek(asked, caller.queue_id())
        if seats is not None:
            await send(ws, seats)
            return
        limits.record_miss(caller.ip)
        await send(ws, {"type": "error", "code": "room_not_found",
                        "peek": echo, "message": PEEK_NOT_FOUND})
        return
    await send(ws, room_seats_json(target, caller.device, account_id()))


async def _join_room(caller: _Caller, msg: dict) -> tuple[Room, Seat, int] | None:
    """A ``join_room``: the room, the seat taken or taken back and its
    generation; None when the join is refused (its ``error`` sent) or
    waits for an invite's handover."""
    ws, conn, device = caller.ws, caller.conn, caller.device
    account_id, queue_id, player_name = caller.account_id, caller.queue_id, caller.player_name
    signed_in_guest = caller.signed_in_guest
    # what this join took over, for its chat line
    claimed_from_bot = False
    took_from = ""
    took_over_human = False
    code = str(msg.get("room", "")).upper()
    if not _lookup_allowed(caller.ip):
        await send(ws, {"type": "error", "code": "rate_limited",
                        "message": SLOW_DOWN_MESSAGE})
        return None
    target = rooms.get(code)
    rejoin = msg.get("rejoin") is True

    def rejoin_refused() -> bool:
        """Rejoin Duo takes back only the seat its Duo's own room keeps for
        this person; anything else joins nothing."""
        qid = queue_id()
        return (qid is None or target is None or MATCHMAKER.duo_room(qid) != code
                or not _rejoinable(target) or _left_seat_of(target, device, account_id()) is None)

    if rejoin and rejoin_refused():
        # quietly: the socket hears its idle state, with the offer gone
        await send(ws, MATCHMAKER.idle_state(queue_id()))
        return None
    if target is None or target.game is None:
        # a room is joined only once its game is on
        if target is None:
            limits.record_miss(caller.ip)
        await send(ws, {"type": "error", "code": "room_not_found",
                        "message": "Room not found."})
        return None
    tok = msg.get("token")
    qid = queue_id()
    if ((target.matched or _live_ranked_room(target))
            and account_id() is None and device is not None
            and _account_seat_on(target, device) is not None):
        # A guest on the device whose account holds a seat
        # here (it signed out): only signing in returns there.
        await send(ws, {
            "type": "error", "code": "ranked_queue_only",
            "message": "Ranked games are joined through "
                       "the queue."})
        return None
    # A guest comes back to a matched seat by its token
    # alone; a guest who signed in on this device moves
    # its seat over to the account the same way.
    migrate = (_guest_seat_of(target, tok, signed_in_guest)
               if target.matched and account_id() is not None
               and signed_in_guest is not None else None)
    if (target.matched and qid is not None
            and not _holds_seat(target, qid)
            and migrate is None
            and not (account_id() is None
                     and _token_seat(target, tok) is not None)):
        # An invite link to a ranked table: the open-table
        # path for that table (pending until the handover).
        refused = await join_by_invite(
            target, msg.get("seat"), qid,
            player_name(msg.get("name")), conn)
        if refused is not None:
            await send(ws, {
                "type": "error", "code": refused,
                "message": INVITE_REFUSALS[refused],
                **({"cooldown_until": MATCHMAKER.cooldowns[qid]}
                   if refused == "cooldown" else {})})
        return None
    async with target.lock:
        if rejoin and rejoin_refused():
            # the seat went while this join waited for the lock
            await send(ws, MATCHMAKER.idle_state(queue_id()))
            return None
        name = player_name(msg.get("name"))
        # At a ranked table a person only comes back to
        # the seat they already hold: an account to its
        # own seat (or to the guest seat it held on this
        # device before signing in), a guest by its guest
        # seat's token; never a guest to an account's
        # seat (anyone else takes the invite path above).
        held = None
        if target.matched:
            if account_id() is None:
                held = _guest_seat_of(target, tok)
            else:
                held = next(
                    (s for s in target.seats
                     if s is not None and not s.is_bot
                     and s.user_id == account_id()), None)
                if held is None:
                    held = migrate
            if held is None:
                await send(ws, {
                    "type": "error", "code": "ranked_queue_only",
                    "message": "Ranked games are joined through "
                               "the queue."})
                return None
        # A name matches normalised (trimmed, casefolded), so a person
        # back on another device or typing other capitals finds their
        # own seat.
        # Identity order: TOKEN first (the only real identity;
        # it also lets a player resume while their stale socket
        # is still open — the newest connection wins), then a
        # normalised name among DISCONNECTED seats.
        reclaim = _token_seat(target, tok)
        if held is not None:
            reclaim = held
        by_name = False
        # A Leave drops the seat's token on the device, so a casual seat
        # its owner left by choice is found next by the socket's device key
        # or the account that held it: back by code, under whatever name
        # they bring, they take their own seat rather than the next bot's.
        left_seat = (_left_seat_of(target, device, account_id())
                     if reclaim is None and not target.matched else None)
        if left_seat is not None:
            reclaim = left_seat
        if reclaim is None:
            key = name.strip().casefold()
            named = next(
                (i for i, s in enumerate(target.seats)
                 if s is not None and not s.is_bot
                 and not s.connected
                 and s.name.strip().casefold() == key),
                None)
            if (named is not None and _reserved(target, named)
                    and not target.seats[named].left_by_choice):
                # During the hold window a dropped seat is its owner's:
                # only the seat's token (or its account) takes it back,
                # never its name alone. A Leave holds nothing (the bot
                # covers the seat at once) and clears the saved token, so
                # the leaver comes back by the code under the name.
                sd = target.seats[named]
                if sd.user_id is None or sd.user_id != account_id():
                    secs = _takeover_in(target, named) or 0
                    await send(ws, {
                        "type": "error", "code": "seat_reserved",
                        "message": f"A player just dropped — "
                                   f"their seat is held for "
                                   f"{secs:.0f}s in case they "
                                   f"come back."})
                    return None
            reclaim = target.seats[named] if named is not None else None
            by_name = reclaim is not None
        if (target.matched and device is not None
                and _device_seated(target, device, reclaim)):
            await send(ws, {"type": "error", "code": "same_device",
                            "message": SAME_DEVICE_MESSAGE})
            return None
        if reclaim is not None:
            me = reclaim
            me.device = device
            if target.matched:
                me.queue_id = qid
            # The seat's account follows the socket that now
            # owns it: a sign-in reconnect brings one, a
            # sign-out reconnect (or a guest's by-name
            # re-entry) brings none and clears it.
            held_by = me.user_id
            me.user_id = account_id()
            ranked_bots.seat_changed(target, target.seats.index(me), held_by,
                                     lambda: kick_bots(target))
            if (me.user_id is not None or left_seat is not None) and me.name != name:
                _rename_seat(target, me, name)
            saved_games.seat_changed(target, target.seats.index(me))
        else:
            # Take over a BOT's seat, mid-game if need be —
            # the hand already exists, so a late arrival can
            # sit down without restarting.
            # Safe under the room lock: pump_bots re-checks
            # is_bot after every BOT_DELAY and exits cleanly
            # when a seat stops being a bot.
            want = msg.get("seat")
            # Claimable = bot seats, plus seats whose human has
            # dropped (a bot is covering those anyway), so a 4-human
            # game with one player offline still has that seat to
            # take, for that player under another name too.
            # a bot seat a queue newcomer's Join holds is
            # theirs at the handover, not up for a claim
            botseats = [i for i, sd in enumerate(target.seats)
                        if sd.is_bot and i not in target.pending_joins]
            # A dropped seat is RESERVED for its owner during
            # the grace window, so nobody can claim it the
            # instant a player blips. After the window
            # the bot is covering and the seat is open to all.
            dropped = [i for i, sd in enumerate(target.seats)
                       if not sd.is_bot and not sd.connected
                       and not _reserved(target, i)
                       and i not in target.pending_joins]
            claimable = botseats + dropped
            if isinstance(want, bool) or not (
                    want is None or isinstance(want, int)):
                want = None          # malformed: treat as "any"
            if want is not None and want not in claimable:
                # Two people can pick the same seat between the
                # peek and the join. Silently seating the loser
                # somewhere else puts them on a team they did
                # not choose — refuse and let them re-pick.
                await send(ws, {
                    "type": "error", "code": "seat_unavailable",
                    "message": "That seat was just taken — "
                               "pick another."})
                return None
            pick = want if want is not None else (
                target.friend_seat if target.friend_seat in botseats
                else botseats[0] if botseats else None)
            if pick is None:
                reserved = [i for i, sd in enumerate(target.seats)
                            if _reserved(target, i)]
                if reserved and not dropped:
                    secs = max((_takeover_in(target, i) or 0)
                               for i in reserved)
                    await send(ws, {
                        "type": "error", "code": "seat_reserved",
                        "message": f"A player just dropped — "
                                   f"their seat is held for "
                                   f"{secs:.0f}s in case they "
                                   f"come back."})
                elif dropped:
                    # Seats exist, but each belongs to someone
                    # who may be reconnecting: make the caller
                    # choose one deliberately.
                    await send(ws, {
                        "type": "error", "code": "choose_seat",
                        "message": "Every seat is taken, but "
                                   "a player is offline — pick "
                                   "their seat to take over."})
                else:
                    await send(ws, {
                        "type": "error", "code": "room_full",
                        "message": "Room is full — every seat "
                                   "is taken by a human."})
                return None
            me = target.seats[pick]
            took_from = me.name
            took_over_human = not me.is_bot
            held_by = None if me.is_bot else me.user_id
            me.bot_announced = False
            _player_moved(target, pick)
            # A pass belongs to the previous player. Token resumes keep it.
            if target.round is not None and target.round.phase == "declare":
                target.round.passed.discard(pick)
            me.timeouts_in_round = 0
            # Queue penalties and resume tokens belong to the former occupant.
            me.joined_round = None
            me.token = secrets.token_urlsafe(12)
            me.is_bot = False
            me.name = name
            me.user_id = account_id()
            me.device = device
            # Keep the queue from offering them their own seat.
            me.queue_id = qid
            saved_games.seat_changed(target, pick)
            target.companion_homes.pop(pick, None)
            ranked_bots.seat_changed(target, pick, held_by,
                                     lambda: kick_bots(target))
            spectate.claimed(target, target.log_event("seat_claimed", seat=pick,
                                                      name=name, bot=False), me.user_id)
            claimed_from_bot = True
            mid_round = (target.game is not None and target.round is not None
                         and target.round.phase != "round_end")
            me.took_from = ((took_from, not took_over_human, target.game.round_no)
                            if mid_round and target.game is not None else None)
        room = target
        if by_name:
            # HOUSE TRUST MODEL, stated plainly: a dropped
            # seat can be re-entered by anyone who types that
            # player's name. It is the same permission the
            # seat picker already grants deliberately, so the
            # name path grants no MORE access — but it must
            # not hand over the original owner's token, or an
            # impersonator could later displace the real owner.
            me.token = secrets.token_urlsafe(12)
        my_gen = _attach(room, me, ws)
        if reclaim is not None:
            _log_seat(room, "seat_reconnected", me,
                      "name" if by_name
                      else "account" if held is not None
                      else "left_seat" if left_seat is not None
                      else "token")
            chat_system(
                room,
                f"{name} reconnected"
                + (" — taking over from the bot"
                   if me.bot_announced else ""),
                system_event("reconnected_from_bot" if me.bot_announced
                             else "reconnected", name))
            me.bot_announced = False
        elif claimed_from_bot:
            chat_system(
                room,
                f"{name} took over for {took_from} (offline)"
                if took_over_human
                else f"{name} took {took_from}'s seat",
                system_event("took_over" if took_over_human else "took_seat",
                             name, took_from, not took_over_human))
        else:
            chat_system(room, f"{name} joined", system_event("joined", name))
        kick_bots(room)      # remaining bot seats keep playing
        await broadcast(room)
    return room, me, my_gen


# --------------------------------------------------------------- websocket
def _socket_ip(ws: Any) -> str:
    """The client's address for the per-address limits; a socket that
    carries no handshake (an in-process harness) counts as one client."""
    if getattr(ws, "headers", None) is None:
        return "unknown"
    return accounts.client_ip(ws)


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    ip = _socket_ip(ws)
    if not limits.SOCKETS.acquire(ip):
        # refused at the handshake: the client's reconnect backs off
        await ws.close(code=1013)
        return
    try:
        await _ws_session(ws, ip)
    finally:
        limits.SOCKETS.release(ip)


async def _ws_session(ws: WebSocket, ip: str) -> None:
    await ws.accept()
    opened_at = last_frame_at = now()
    close_code: int | None = None   # the peer's close code, when it sent one
    room: Room | None = None
    me: Seat | None = None  # seat OBJECT — indexes shift when lobby seats leave
    my_gen = 0              # connection generation this socket owns
    # Optional sign-in, read once from the handshake cookie (a guest has none).
    # It changes two things: the seat remembers the account, and a signed-in
    # player is always called by the account's current name (the display
    # name they chose, else their first name), whatever name the client sends.
    handshake = object()
    renames: dict[int, str] = {}
    _HANDSHAKE_RENAMES[handshake] = renames
    try:
        user = await accounts.websocket_user(ws)
        user_id = user["id"] if user else None
        if ws.query_params.get("heartbeat") == "1":
            ready: dict = {"type": "heartbeat_ready",
                           # whether this account is shown the Collection now: a
                           # secret change restarts the machine, every page
                           # reconnects, and its companions follow this, no reload
                           "collection": accounts.collection_for(user_id)}
            if WEB_BUILD is not None:
                # a page of an older build reloads itself at a safe moment
                ready["build"] = WEB_BUILD
            await send(ws, ready)
    finally:
        del _HANDSHAKE_RENAMES[handshake]
    # Apply any committed rename for this account before registering, with no await between.
    default_name = renames.get(user_id, accounts.effective_name(user)) if user else ""
    # the handshake account's kind for telemetry's ``who``; never its id
    account_kind = "device" if user and accounts.is_device_account(user) else "linked"
    device = device_key(ws.query_params.get("device"))
    guest_id = guest_queue_id(device) if user_id is None and device is not None else None
    conn = matchmaking.Conn(ws, user_id, default_name,
                            queue_id=user_id if user_id is not None else guest_id,
                            device=device)
    # for telemetry: the iOS app's bare version, and a yes if the account is ours; a
    # socket stand-in without headers (the offline fixtures) has none
    headers = getattr(ws, "headers", None)
    agent = headers.get("user-agent") if headers is not None else None
    telemetry.handshake(conn, agent, user_id)
    boards.saw_app(user_id, agent)
    LIVE_CONNS.add(conn)
    # The same device's guest id, when this socket is signed in: the guest
    # signed in here. Its queue, waiting-table seat, pair and pending Join
    # end now (a matched seat moves over on rejoin by its resume token).
    signed_in_guest = (GUEST_IDS.get(device)
                       if user_id is not None and device is not None else None)
    caller = _Caller(ws, conn, user_id, device, guest_id, signed_in_guest, ip)
    account_id, queue_id = caller.account_id, caller.queue_id
    if user_id is not None:
        try:
            await blocks.ensure_loaded(user_id)
        except Exception as exc:    # noqa: BLE001 - play goes on; the next socket retries
            logging.warning("blocks not loaded (%s)", type(exc).__name__)
    if signed_in_guest is not None:
        old_conn = MATCHMAKER.conns.get(signed_in_guest)
        if old_conn is not None and old_conn.joining is not None:
            await end_pending_join(old_conn, penalty=False)
        MATCHMAKER.signed_in(signed_in_guest, user_id)
    MATCHMAKER.connect(conn)

    try:
        while True:
            try:
                msg = await ws.receive_json()
                last_frame_at = now()
            except RuntimeError:
                # starlette raises RuntimeError, not WebSocketDisconnect, when
                # the peer is already gone (#639). Scoped to the RECEIVE so a
                # RuntimeError from anything else in this loop still escapes,
                # and gated on whether a receive was legal at all -- not on the
                # message text, which would break silently on a reword.
                if _receive_is_legal(ws):
                    raise
                break
            if not isinstance(msg, dict):
                continue
            t = msg.get("type")
            if conn.adopted is not None:       # the queue seated this socket
                room, me, my_gen = conn.adopted
                conn.adopted = None
            if room is not None and room.aborted:
                room, me = None, None
            if me is not None and me.removed:
                # this seat left the room: back to the lobby, no room
                _detach(me)
                room, me = None, None
                MATCHMAKER.return_to_lobby(conn)
            if me is not None and me.left_gen == my_gen:
                # the account left this seat from another of its sockets
                await send(ws, {"type": "left"})
                room, me = None, None
                MATCHMAKER.return_to_lobby(conn)
            if (legacy := tables.legacy_name(msg)) is not None:
                ACTIVITY.legacy_used(legacy)
            if tables.retired(msg):
                # an old page: the backend's own names are not a client's
                await send(ws, {"type": "error", "code": "retired",
                                "message": tables.RETIRED_MESSAGE})
                continue
            # A canonical name becomes the message the socket's backend
            # handles before any guard reads ``t``, so each guard applies
            # to it as to the backend's own name.
            canonical = t if isinstance(t, str) and t in tables.CANONICAL else None
            if canonical is not None:
                if room is None or me is None:
                    msg = tables.for_queue(msg, joining=conn.joining is not None,
                                           room_codes=rooms,
                                           table_codes=MATCHMAKER.entry_codes)
                else:
                    msg = tables.for_room(msg)
                t = msg.get("type")
            if t == "ping":
                nonce = msg.get("nonce")
                if type(nonce) is int and 0 <= nonce <= 9007199254740991:
                    await send(ws, {"type": "pong", "nonce": nonce})
                continue
            if t == "client_event":
                # UI flow events: allow-listed, to their own sink, never a room log
                telemetry.receive(conn, msg, "guest" if account_id() is None else account_kind)
                continue
            if room is None or me is None:
                if t == "leave_room" and conn.joining is not None:
                    # Leave before the handover: the Join ends, with the
                    # join-then-leave cooldown, and the seat stays the bot's.
                    await end_pending_join(conn, penalty=True)
                    await send(ws, {"type": "left"})
                    continue
                if (t in QUEUE_STARTS and account_id() is None and device is not None
                        and _account_game_on(device) is not None):
                    # Signed out of a ranked game still in play: this device's
                    # seat waits for the account, so its guest does not queue.
                    await send(ws, {"type": "error", "code": "account_in_game",
                                    "message": ACCOUNT_IN_GAME_MESSAGE})
                    continue
                if (t in QUEUE_STARTS and account_id() is not None
                        and _account_playing(account_id()) is not None):
                    # The account plays a ranked game on another socket: one
                    # person holds one seat, so this one does not queue.
                    await send(ws, {"type": "error", "code": "account_in_game",
                                    "message": ACCOUNT_PLAYING_MESSAGE})
                    continue
                if t in QUEUE_STARTS and not limits.allow(limits.QUEUE_STARTS, ip):
                    await send(ws, {"type": "error", "code": "rate_limited",
                                    "message": SLOW_DOWN_MESSAGE})
                    continue
                if t in matchmaking.QUEUE_MESSAGES:
                    if account_id() is None and msg.get("name"):
                        # a guest is called in the queue what it typed
                        conn.name = chat_filter.mask(str(msg["name"]).strip()[:accounts.DISPLAY_NAME_MAX])
                    await MATCHMAKER.handle(conn, msg, queue_id())
                    continue
                if t in ("create_room", "join_room"):
                    MATCHMAKER.enter_room(conn)
                try:
                    if t == "create_room":
                        got = await _create_room(caller, msg)
                        if got is not None:
                            room, me, my_gen = got
                    elif t == "peek_room":
                        await _peek_room(caller, msg)
                    elif t == "join_room":
                        got = await _join_room(caller, msg)
                        if got is not None:
                            room, me, my_gen = got
                    else:
                        await send(ws, {"type": "error", "code": "no_room",
                                        "message": "Join a room first."})
                finally:
                    # A failed create or join returns the socket to the lobby;
                    # a seat taken elsewhere ends its queue entry.
                    if t in ("create_room", "join_room"):
                        if conn.joining is not None:
                            pass       # an invite Join waits for its handover
                        elif room is None or me is None:
                            MATCHMAKER.return_to_lobby(conn)
                        else:
                            MATCHMAKER.leave_for_room(conn)
                continue

            # A socket that has been displaced by a newer connection owns
            # nothing: its leave_room previously detached the LIVE connection
            # and deleted the room, and it could still submit plays.
            # The one exception is the seat's own account pressing Leave on
            # a socket that another of its tabs or devices displaced by
            # resuming: that is still the person leaving, so the seat is
            # left, and the socket now holding it is sent back to the lobby.
            if (my_gen != me.gen and t == "leave_room" and account_id() is not None
                    and me.user_id == account_id() and me.connected):
                my_gen = me.left_gen = me.gen
            if my_gen != me.gen:
                await send(ws, {"type": "error", "code": "stale_connection",
                                "message": "This connection was replaced by a "
                                           "newer one."})
                break

            if t == "leave_room":
                async with room.lock:
                    # Ownership can change while this frame waits for the lock.
                    if my_gen != me.gen:
                        await send(ws, {"type": "error", "code": "stale_connection",
                                        "message": "This connection was replaced by a "
                                                   "newer one."})
                        break
                    chat_system(room, f"{me.name} left", system_event("left", me.name))
                    _log_seat(room, "seat_left", me, "leave")
                    if me in room.seats:
                        ratings.seat_left(room, room.seats.index(me))
                    # a newcomer leaving the round it joined mid-way: the
                    # seat is a bot's again, and the queue bars the table (rule
                    # in _joined_leave_penalty). At the round end that round is
                    # over, so leaving then is an ordinary between-rounds leave.
                    joined_leave = (room.game is not None and not room.game.game_over
                                    and me in room.seats and not me.is_bot
                                    and me.joined_round == room.game.round_no
                                    and room.round is not None
                                    and room.round.phase != "round_end")
                    leaver_qid = me.queue_id
                    if me in room.seats:
                        # a player who leaves is not counted as confirming
                        room.ready.discard(room.seats.index(me))
                    _detach(me, room, my_gen)
                    if (room.game is not None and not joined_leave
                            and me in room.seats and not me.is_bot
                            and not me.connected):
                        # a deliberate Leave: the bot covers the seat now,
                        # with no disconnect grace to wait out
                        me.left_by_choice = True
                        _pass_opener_mid_game(room, room.seats.index(me))
                    if joined_leave:
                        gone = room.seats.index(me)
                        _revert_to_bot(room, gone)
                        # a newcomer holding the opener's controls hands them on
                        _pass_opener_mid_game(room, gone)
                        _joined_leave_penalty(room, leaver_qid)
                        kick_bots(room)
                    # the seat stays (reclaimable); bots cover it.
                    # The last human leaving closes the room.
                    if not any(x.connected for x in room.seats
                               if not x.is_bot):
                        _close_when_empty(room)
                    # An explicit leave re-checks the round-end quorum as
                    # an abrupt disconnect does, so the last unready player
                    # leaving never holds everyone else at the round end.
                    elif not await advance_if_all_ready(room):
                        await broadcast(room)
                    kick_bots(room)
                await send(ws, {"type": "left"})
                room, me = None, None
                MATCHMAKER.return_to_lobby(conn)
                continue
            if t in matchmaking.QUEUE_MESSAGES and canonical is None:
                await MATCHMAKER.handle(conn, msg, queue_id())
                continue
            if t == "companion":
                companion_message(room, me, msg)
                continue
            if t == "report_player":
                await _report_player(room, me, account_id(), msg)
                continue
            if t == "block_player":
                await _block_player(room, me, msg)
                continue
            async with room.lock:
                # Ownership can change while this frame waits for the lock.
                if my_gen != me.gen:
                    await send(ws, {"type": "error", "code": "stale_connection",
                                    "message": "This connection was replaced by a "
                                               "newer one."})
                    break
                try:
                    seat_idx = room.seats.index(me)
                except ValueError:  # seat vanished — shouldn't happen mid-game
                    room, me = None, None
                    MATCHMAKER.return_to_lobby(conn)
                    await send(ws, {"type": "error", "code": "room_not_found",
                                    "message": "Seat no longer exists."})
                    continue
                try:
                    await handle_action(room, seat_idx, msg)
                    await broadcast(room)
                    kick_bots(room)
                except Exception as e:  # malformed input must not kill the socket
                    if t == "play" and isinstance(e, IllegalPlay) and not isinstance(e, SameDevice):
                        _log_play_refused(room, seat_idx, msg, e)
                    enqueue(me, _refusal(e))
    except WebSocketDisconnect as exc:
        close_code = exc.code
    finally:
        if conn.adopted is not None:
            room, me, my_gen = conn.adopted
            conn.adopted = None
        if conn.joining is not None:
            # the newcomer's socket went before the handover: the Join ends
            await end_pending_join(conn, penalty=False)
        MATCHMAKER.disconnect(conn)
        if me is not None and me.removed:
            _detach(me)
        elif me is not None and me.left_gen == my_gen:
            pass                       # the account already left this seat
        elif room is not None and me is not None:
            async with room.lock:
                # a socket its own replacement displaced closing is no
                # disconnect: the seat is still held, by the newer socket
                if not me.is_bot and me.connected and my_gen == me.gen:
                    chat_system(room, f"{me.name} disconnected",
                                system_event("disconnected", me.name))
                    closed_at = now()
                    _log_seat(room, "seat_disconnected", me, "socket_closed",
                              close_code=close_code,
                              socket_age_s=round(closed_at - opened_at, 1),
                              since_last_frame_s=round(closed_at - last_frame_at, 1))
                _detach(me, room, my_gen)
                if not any(x.connected for x in room.seats
                           if x is not None and not x.is_bot):
                    if room.cleanup_task is None or room.cleanup_task.done():
                        room.cleanup_task = asyncio.create_task(cleanup_room(room))
                elif not await advance_if_all_ready(room):
                    await broadcast(room)



async def _block_player(room: Room, me: Seat, msg: dict) -> None:
    """Block (``on`` true or absent) or unblock the person in ``msg``'s seat
    for this seat's occupant. A block between two accounts is stored off the
    event loop first; then this seat alone gets its scrollback and its state
    as it now sees them. Nothing about a block reaches any other seat."""
    stored = None
    async with room.lock:
        if me not in room.seats:
            return
        target = msg.get("seat")
        on = msg.get("on") is not False
        try:
            if type(target) is not int or not 0 <= target < len(room.seats):
                raise blocks.BlockRefused("block_bad_seat", "That seat cannot be blocked.")
            other = room.seats[target]
            if other.is_bot:
                raise blocks.BlockRefused("block_bot", "Bots cannot be blocked.")
            viewer, key = block_key(me), block_key(other)
            if other is me or viewer is None or key is None:
                raise blocks.BlockRefused("block_bad_seat", "That seat cannot be blocked.")
            if not blocks.LIMITER.allow(str(viewer)):
                raise blocks.BlockRefused("block_rate_limited", "Too many changes. Try again later.")
            if blocks.set_block(viewer, key, on):
                stored = (viewer, key)
        except blocks.BlockRefused as refused:
            enqueue(me, {"type": "error", "code": refused.code, "message": str(refused)})
            return
    if stored is not None:
        try:
            await blocks.store(*stored, on)
        except Exception as exc:    # noqa: BLE001 - the block holds for this process
            logging.warning("block not stored (%s)", type(exc).__name__)
    async with room.lock:
        if me not in room.seats:
            return
        enqueue(me, chat_snapshot(room, me))
        if room.game is not None and room.round is not None:
            enqueue(me, state_for(room, room.seats.index(me)))


async def _report_player(room: Room, me: Seat, account: int | None, msg: dict) -> None:
    """Store a report on another seat and confirm it to the reporter only.
    The record is built under the room lock and written off the event loop;
    nothing about the report reaches the other seats or the room state."""
    async with room.lock:
        if me not in room.seats:
            return
        try:
            record = reports.build(room, room.seats.index(me), account, msg)
        except reports.ReportRefused as refused:
            enqueue(me, {"type": "error", "code": refused.code, "message": str(refused)})
            return
    try:
        await asyncio.get_running_loop().run_in_executor(None, reports.store, record)
    except OSError:
        enqueue(me, {"type": "error", "code": "report_not_stored",
                     "message": "The report could not be sent. Try again later."})
        return
    enqueue(me, {"type": "report_received", "seat": record["reported"]["seat"],
                 "message": f"Thanks. {record['reported']['name']} was reported for review."})


async def start_matched_room(match_id: str | None, slots: list,
                             conns: dict, *, mode: str = "ranked",
                             chat: Any = (), chat_senders: Any = None,
                             code: str | None = None,
                             allow_joiners: bool = True,
                             start_level: str = RANKS[0],
                             bot_level: str = "advanced",
                             friend_seat: int | None = None) -> str:
    """Build, seat and start the room for a waiting table (``match_id`` is
    the table's id) or an entry that starts alone with bots (``None``).
    ``mode`` "ranked" builds a rated matched room; "casual" an unrated room
    with no move timer, open to casual joiners. ``chat`` is the waiting
    table's chat, which becomes the room's first scrollback (unlogged, as it
    was at the table), and ``chat_senders`` each of its lines' sender by line
    id there (server-only). ``code`` is the table's code, which the queue has just
    released for the room, so the table's invite link leads here;
    ``allow_joiners`` and a casual table's ``start_level`` and
    ``bot_level`` carry over (a ranked one refuses Standard), and
    ``friend_seat`` is the seat a Duo table still held for its friend.
    Slots arrive in seat order; every
    human's socket is bound to its seat here, before anything awaits, so the
    socket's receive loop adopts the room on its next message.

    The start is all or nothing: if anything fails once the room is
    registered, the room is unregistered and aborted, every attached seat is
    detached and every socket is back in the lobby with no adoption pending,
    before the error reaches the matchmaker that requeues these players."""
    if not _room_capacity():
        # The matchmaker asks the same question before it takes anyone out
        # of the queue; this keeps the cap whoever calls.
        raise limits.ServerBusy(BUSY_MESSAGE)
    ranked = mode != "casual"
    if ranked and bot_level != "advanced":
        raise ValueError("a ranked table plays the served bot")
    if not code or code in rooms or MATCHMAKER.has_code(code):
        code = new_code()
    room = Room(code=code, matched=ranked, move_timer=ranked, queued=True,
                allow_joiners=allow_joiners,
                start_level=start_level if not ranked and start_level in RANKS else RANKS[0],
                bot_level=bot_level,
                waiting_table=match_id, friend_seat=friend_seat,
                table_humans=sum(1 for slot in slots if slot.user_id is not None))
    for line in chat:
        room.chat_seq += 1
        room.chat.append({"seat": line["seat"], "name": line["name"], "text": line["text"],
                          "t": line["t"], "id": room.chat_seq, "room": room.code,
                          **matchmaking.quick_phrase(line)})
        # the queue's record of who wrote the line, never the seat's
        # occupant now: a seat changes hands while a table waits
        sender = (chat_senders or {}).get(line.get("id"))
        if sender is not None:
            room.chat_senders[room.chat_seq] = sender
    del room.chat[:-CHAT_KEEP]
    kept = {line["id"] for line in room.chat}
    room.chat_senders = {i: k for i, k in room.chat_senders.items() if i in kept}
    rooms[room.code] = room
    attached: list[tuple[Seat, Any, int]] = []
    try:
        humans = []
        for i, slot in enumerate(slots):
            # ``slot.user_id`` is the queue id: negative for a guest
            if slot.user_id is None:
                room.seats.append(Seat(name=f"Bot {i}", is_bot=True))
            else:
                conn = conns[slot.user_id]
                seat = Seat(name=slot.name or "Player", user_id=_account_of(slot.user_id),
                            queue_id=slot.user_id, device=conn.device)
                room.seats.append(seat)
                humans.append((seat, conn))
        room.host = room.seats.index(humans[0][0])
        async with room.lock:
            for seat, conn in humans:
                gen = _attach(room, seat, conn.ws)
                attached.append((seat, conn, gen))
                conn.adopted = (room, seat, gen)
                MATCHMAKER.enter_room(conn)
                enqueue(seat, {"type": "match_started", "match_id": match_id,
                               "room": room.code, "rated": ratings.ranked(room),
                               **({"guest": True} if seat.user_id is None else {})})
            await broadcast(room)
            await handle_action(room, room.host, {"type": "start_game"})
            await broadcast(room)
            kick_bots(room)
    except BaseException:
        _unwind_matched_room(room, attached, conns.values())
        raise
    ACTIVITY.rooms_created += 1
    return room.code


def _unwind_matched_room(room: Room, attached: list, conns) -> None:
    room.aborted = True
    if room.game is not None:       # start_game ran: undo its durable effects
        ACTIVITY.games_started -= 1
        saved_games.abort(room)
        room.ratings = None
    if rooms.get(room.code) is room:
        del rooms[room.code]
        MATCHMAKER.room_closed(room.code)
    for task in (room.bot_task, room.deal_task, room.watchdog_task, room.cleanup_task):
        if task is not None:
            task.cancel()
    for seat, _conn, gen in attached:
        _detach(seat, room, gen)
    for conn in conns:
        if conn.adopted is not None and conn.adopted[0] is room:
            conn.adopted = None
        MATCHMAKER.return_to_lobby(conn)


# ---------------------------------------------------------- open tables
@dataclass
class PendingJoin:
    """A newcomer's Join of an open-table seat, waiting for its handover:
    the bot (or the away owner's bot) plays the seat until then. ``uid``
    is the newcomer's queue id (negative for a guest)."""
    uid: int
    name: str
    conn: Any                     # the newcomer's ``matchmaking.Conn``
    away: bool = False            # the seat is an away player's, not a bot's
    # A queued pair's two Joins share a group: they are seated together and
    # end together. ``confirmer`` is the account whose Join it was; only it
    # pays the join-then-leave cost for leaving before the handover.
    group: str | None = None
    confirmer: int | None = None


def _joinable(room: Room, invite: bool = False) -> bool:
    """A game in play, ranked (queue-matched, or a created ranked room) or
    casual (a created room, or one the casual queue built), that takes
    joiners and still has a person connected at it. An invite link is the
    table's own consent, so it does not need Allow joiners."""
    game = room.game
    return (not room.aborted and rooms.get(room.code) is room
            and (room.allow_joiners or invite)
            and game is not None and room.round is not None and not game.game_over
            and any(sd is not None and not sd.is_bot and sd.connected for sd in room.seats))


def _away_offerable(room: Room, seat: int) -> bool:
    """A present player's seat that the bot has played for the whole
    previous round: offered from the round boundary on (at a round end the
    round just played is the previous one)."""
    sd, game = room.seats[seat], room.game
    if sd.is_bot or not sd.away or sd.away_since is None or game is None:
        return False
    boundary = game.round_no if room.round.phase == "round_end" else game.round_no - 1
    return sd.away_since <= boundary - 1


def _open_seats(room: Room, invite: bool = False) -> list[int]:
    """The seats a newcomer may take: bot seats, and away seats from the
    round boundary, none already claimed by a waiting Join."""
    if not _joinable(room, invite):
        return []
    return [i for i, sd in enumerate(room.seats)
            if i not in room.pending_joins and (sd.is_bot or _away_offerable(room, i))]


def presence_counts() -> tuple[int, int, int, int]:
    """The presence line: open tables (games in play with a seat a newcomer
    may take and someone connected), the connected humans seated at them,
    and how many of those tables are ranked and how many casual."""
    tables = playing = ranked = 0
    for room in list(rooms.values()):
        if not _open_seats(room):
            continue
        tables += 1
        ranked += ratings.ranked(room)
        playing += sum(1 for sd in room.seats if sd is not None and not sd.is_bot and sd.connected)
    return tables, playing, ranked, tables - ranked


def open_tables() -> list[dict]:
    """Every open table as the matchmaker sees it: its code, its mode
    ("ranked" or "casual"; the queue offers a table only to its own mode),
    whether it is at a round end (a newcomer then plays, ranked, from the
    next round), and the four seats with who holds them and which a newcomer
    may take."""
    out = []
    for room in list(rooms.values()):
        seats = _open_seats(room)
        if not seats:
            continue
        view = []
        for i, sd in enumerate(room.seats):
            assert sd is not None          # a game in play has every seat filled
            pj, (name, is_bot) = room.pending_joins.get(i), listed_seat(sd, i)
            view.append({"name": pj.name if pj else name,
                         "bot": is_bot and pj is None,
                         "away": i in seats and not sd.is_bot,
                         "open": i in seats, "team": i % 2,
                         "queue_id": pj.uid if pj else sd.queue_id,
                         "device": pj.conn.device if pj else sd.device})
        out.append({"code": room.code, "seats": view,
                    "mode": "ranked" if ratings.ranked(room) else "casual",
                    "round_end": room.round.phase == "round_end"})
    return out


async def join_open_table(code: str, seat: int, uid: int, name: str, conn: Any) -> str | None:
    """A newcomer confirmed a seat: it is theirs, pending the handover at
    the next trick boundary (at once when the seat owes nothing). The first
    confirm wins; a later one for the same seat is ``seat_taken``."""
    room = rooms.get(code)
    if room is None:
        return "closed"
    async with room.lock:
        seats = _open_seats(room)
        if seat not in seats:
            return "seat_taken" if seats else "closed"
        if _holds_seat(room, uid):
            return "closed"
        if conn.device is not None and _device_seated(room, conn.device):
            return "same_device"
        await _claim_open_seat(room, seat, uid, name, conn)
    return None


def _holds_seat(room: Room, qid: int) -> bool:
    """Whether queue id ``qid`` holds a seat at the matched room, or a Join
    waiting for one."""
    account = _account_of(qid)
    return any(sd is not None and not sd.is_bot
               and (sd.queue_id == qid
                    or (account is not None and sd.user_id == account))
               for sd in room.seats) or any(
        pj.uid == qid for pj in room.pending_joins.values())


def _device_seated(room: Room, device: str, besides: Seat | None = None) -> bool:
    """Whether ``device`` already holds a human seat (other than
    ``besides``) at the room, or a Join waiting for one."""
    return any(sd is not None and sd is not besides and not sd.is_bot
               and sd.device == device for sd in room.seats) or any(
        pj.conn.device == device for pj in room.pending_joins.values())


def _token_seat(room: Room, tok: Any) -> Seat | None:
    """The human seat whose resume token is ``tok``."""
    if not isinstance(tok, str) or not tok:
        return None
    return next((s for s in room.seats if s is not None and not s.is_bot
                 and secrets.compare_digest(s.token, tok)), None)


def _left_seat_of(room: Room, device: str | None, user_id: int | None) -> Seat | None:
    """The seat this device or account left by choice and nobody has taken
    since (it is still the leaver's, bot-covered)."""
    if device is None and user_id is None:
        return None
    return next((s for s in room.seats if s is not None and not s.is_bot
                 and not s.connected and s.left_by_choice
                 and ((device is not None and s.device == device)
                      or (user_id is not None and s.user_id == user_id))), None)


def _guest_seat_of(room: Room, tok: Any, guest: int | None = None) -> Seat | None:
    """The guest-held seat whose resume token is ``tok`` (and, given
    ``guest``, that guest's queue id holds it); never an account's seat."""
    seat = _token_seat(room, tok)
    if (seat is None or seat.user_id is not None or seat.queue_id is None
            or seat.queue_id >= 0 or (guest is not None and seat.queue_id != guest)):
        return None
    return seat


def _same_device_humans(room: Room) -> bool:
    """Whether two human seats at the room share a device key."""
    devices = [sd.device for sd in room.seats
               if sd is not None and not sd.is_bot and sd.device is not None]
    return len(set(devices)) < len(devices)


def _account_of(qid: int | None) -> int | None:
    """The account id a queue id names; None for a guest's (negative) id."""
    return qid if qid is not None and qid > 0 else None


SAME_DEVICE_MESSAGE = "Someone on this device is already at that table."
# A peek of a code that names no room and no queued table.
PEEK_NOT_FOUND = "No table has that code."
ACCOUNT_IN_GAME_MESSAGE = "Sign in again to return to your game."
ACCOUNT_PLAYING_MESSAGE = "You are already in a game on another device."
# The queue messages that start a search or a seat; a guest whose device's
# account is in a ranked game in play is refused them.
QUEUE_STARTS = frozenset({"queue_join", "queue_start_bots", "open_table_join"})


def _account_seat_on(room: Room, device: str) -> Seat | None:
    """The account-held human seat at ``room`` that ``device`` sat in."""
    return next((sd for sd in room.seats
                 if sd is not None and not sd.is_bot and sd.user_id is not None
                 and sd.device == device), None)


def _live_ranked_room(room: Room) -> bool:
    """A ranked game in play: queue-matched, not aborted, closing or over."""
    game = room.game
    return (room.matched and not room.aborted and not room.closing
            and game is not None and not game.game_over)


def _account_playing(uid: int) -> Room | None:
    """A ranked game in play where the account holds a connected seat. A
    seat it left or whose socket went does not hold it: the bots cover it
    and the account may queue again."""
    for room in list(rooms.values()):
        if _live_ranked_room(room) and any(
                sd is not None and not sd.is_bot and sd.user_id == uid and sd.connected
                for sd in room.seats):
            return room
    return None


def _account_game_on(device: str) -> Room | None:
    """A ranked game in play where an account holds a seat from ``device``."""
    for room in list(rooms.values()):
        if _live_ranked_room(room) and _account_seat_on(room, device) is not None:
            return room
    return None


async def _claim_open_seat(room: Room, seat: int, uid: int, name: str, conn: Any, *,
                           group: str | None = None, confirmer: int | None = None,
                           announce: bool = True) -> None:
    """The seat is the newcomer's, pending the handover (caller holds the
    lock and has checked the seat is open)."""
    room.pending_joins[seat] = PendingJoin(uid=uid, name=name or "Player", conn=conn,
                                           away=not room.seats[seat].is_bot, group=group,
                                           confirmer=uid if confirmer is None else confirmer)
    conn.joining = (room, seat)
    MATCHMAKER.enter_room(conn)
    conn.push({"type": "match_started", "match_id": None, "room": room.code,
               "rated": ratings.ranked(room), "joining": True, "seat": seat,
               **({"guest": True} if uid < 0 else {})})
    _tell_first_joiner(room, seat, name or "Player")
    if announce:
        await broadcast(room)
        kick_bots(room)


def _tell_first_joiner(room: Room, seat: int, name: str) -> None:
    """A game someone started alone gets its first joiner: the people
    already playing hear it once (who, which seat, and that the move clock
    runs from now), so a solo game that turns shared is never a surprise."""
    if room.first_joiner_told or not room.queued or room.waiting_table is not None:
        return
    room.first_joiner_told = True
    payload = {"type": "first_joiner", "name": name, "seat": seat,
               "move_secs": int(MOVE_TIMER) if room.move_timer else None,
               "round_end": room.round is not None and room.round.phase == "round_end"}
    for sd in room.seats:
        if sd is not None and not sd.is_bot:
            enqueue(sd, payload)


async def join_pair_open_table(code: str, seats: list[int], uids: list[int], names: list[str],
                               conns: list[Any], confirmer: int) -> str | None:
    """A queued pair confirmed: both partner seats are theirs at once,
    pending one shared handover, or neither is."""
    room = rooms.get(code)
    if room is None:
        return "closed"
    async with room.lock:
        open_ = _open_seats(room)
        if (len(seats) != 2 or (seats[0] + 2) % 4 != seats[1]
                or not all(s in open_ for s in seats)):
            return "seat_taken" if open_ else "closed"
        if any(_holds_seat(room, u) for u in uids):
            return "closed"
        devices = [c.device for c in conns if c.device is not None]
        if len(set(devices)) < len(devices) or any(_device_seated(room, d) for d in devices):
            return "same_device"
        group = secrets.token_hex(6)
        for seat, uid, name, conn in zip(seats, uids, names, conns):
            await _claim_open_seat(room, seat, uid, name, conn, group=group,
                                   confirmer=confirmer, announce=False)
        await broadcast(room)
        kick_bots(room)
    return None


def _default_seat(room: Room, seats: list[int]) -> int:
    """The lone player's partner seat when it is open, else the first."""
    humans = [i for i, sd in enumerate(room.seats)
              if not sd.is_bot and i not in seats] + list(room.pending_joins)
    if len(humans) == 1 and (humans[0] + 2) % 4 in seats:
        return (humans[0] + 2) % 4
    return seats[0]


async def join_by_invite(room: Room, seat: Any, uid: int, name: str, conn: Any) -> str | None:
    """A friend (``uid`` is their queue id) opened a ranked table's invite
    link: the open-table path for that table (any open seat, the handover
    after the trick, the first round unranked), even with Allow joiners off.
    Returns a refusal code: ``cooldown``, ``table_left`` (they left this
    table after joining it), ``table_full``, ``seat_unavailable`` or
    ``same_device`` (this device already holds a seat there)."""
    if MATCHMAKER.cooldowns.get(uid, 0.0) > MATCHMAKER.clock():
        return "cooldown"
    if room.code in MATCHMAKER.barred.get(uid, ()):
        return "table_left"
    async with room.lock:
        seats = _open_seats(room, invite=True)
        if not seats or _holds_seat(room, uid):
            return "table_full"
        if isinstance(seat, bool) or not (seat is None or isinstance(seat, int)):
            seat = None
        if seat is None:
            seat = room.friend_seat if room.friend_seat in seats else _default_seat(room, seats)
        if seat not in seats:
            return "seat_unavailable"
        if conn.device is not None and _device_seated(room, conn.device):
            return "same_device"
        MATCHMAKER.leave_for_room(conn)
        MATCHMAKER.invite_joining(uid, room.code)
        await _claim_open_seat(room, seat, uid, name, conn)
    return None


INVITE_REFUSALS = {
    "cooldown": "You left a table you joined. You can join again in 1 minute.",
    "table_left": "You left this table, so you can't join it again.",
    "table_full": "Table is full.",
    "seat_unavailable": "That seat was just taken — pick another.",
    "same_device": SAME_DEVICE_MESSAGE,
}


def _join_due(room: Room, seat: int) -> bool:
    """Can the seat change hands now: at a round end, or a trick boundary,
    or whenever it owes nothing (dealing, declaring, someone else's bury,
    or it already played to this trick). Never mid-bury."""
    game, rnd = room.game, room.round
    if game is None or rnd is None or game.game_over:
        return False
    if rnd.phase == "bury":
        return rnd.turn != seat
    if rnd.phase == "play":
        trick = rnd.trick
        return trick is None or not trick.plays or any(p.seat == seat for p in trick.plays)
    return True


def _join_notices(room: Room) -> list[dict]:
    """The table's corner line: who takes a seat after this trick, and who
    was seated at this round end and plays from the next round."""
    out = [{"seat": i, "name": pj.name, "when": "trick"}
           for i, pj in sorted(room.pending_joins.items())]
    if room.round is not None and room.round.phase == "round_end":
        out += [{"seat": i, "name": n, "when": "round"}
                for i, n in sorted(room.round_end_joins.items())]
    return out


def _drop_join(room: Room, seat: int, *, back_in_line: bool, penalty: bool = False,
               reason: str | None = None, message: str | None = None) -> None:
    """End a Join before its handover (caller holds the lock). The newcomer
    is told when it did not ask, and is back in the lobby (and, with
    ``back_in_line``, at the front of the queue)."""
    pj = room.pending_joins.pop(seat)
    pj.conn.joining = None
    if reason is not None:
        pj.conn.push({"type": "left", "reason": reason, "message": message})
    MATCHMAKER.return_to_lobby(pj.conn)
    # leaving a casual table is free: the table is barred, with no cooldown
    MATCHMAKER.join_ended(pj.uid, back_in_line=back_in_line, penalty=penalty,
                          cooldown=ratings.ranked(room))


async def end_pending_join(conn: Any, *, penalty: bool) -> None:
    """The newcomer on ``conn`` left (``penalty``) or lost its socket before
    the handover: its Join ends and the seat stays as it was. A pair's Join
    ends for both, and the leave costs only the member who confirmed."""
    if conn.joining is None:
        return
    jroom, jseat = conn.joining
    async with jroom.lock:
        pj = jroom.pending_joins.get(jseat)
        if pj is not None and pj.conn is conn:
            for seat in _join_group(jroom, jseat):
                if seat == jseat:
                    _drop_join(jroom, seat, back_in_line=False,
                               penalty=penalty and pj.confirmer == pj.uid)
                else:
                    _drop_join(jroom, seat, back_in_line=False, reason="partner_left",
                               message=f"{pj.name} left, so your join was cancelled.")
            await broadcast(jroom)
    conn.joining = None


def _join_group(room: Room, seat: int) -> list[int]:
    """The seats whose Joins stand or fall with this one's."""
    group = room.pending_joins[seat].group
    if group is None:
        return [seat]
    return sorted(s for s, pj in room.pending_joins.items() if pj.group == group)


def _settle_joins(room: Room) -> None:
    """Hand every waiting Join its seat when the seat can change hands, or
    drop it: the away owner came back first, the game ended, or the
    newcomer's socket went (caller holds the lock; ``broadcast`` runs it
    before every frame)."""
    for seat in sorted(room.pending_joins):
        if seat not in room.pending_joins:
            continue                   # settled with its pair
        group = _join_group(room, seat)
        gone = [s for s in group if room.pending_joins[s].conn.closed]
        reclaimed = [s for s in group if room.pending_joins[s].away
                     and (room.seats[s].is_bot or not room.seats[s].away)]
        if gone:
            who = room.pending_joins[gone[0]].name
            for s in group:
                if s in gone:
                    _drop_join(room, s, back_in_line=False)
                else:
                    _drop_join(room, s, back_in_line=False, reason="partner_left",
                               message=f"{who} left, so your join was cancelled.")
        elif reclaimed:
            owner = room.seats[reclaimed[0]].name
            for s in group:
                _drop_join(room, s, back_in_line=True, reason="reclaimed",
                           message=f"{owner} came back to the seat. You are back in the queue.")
        elif room.game is None or room.game.game_over or room.aborted:
            for s in group:
                _drop_join(room, s, back_in_line=True, reason="table_closed",
                           message="That game ended. You are back in the queue.")
        elif all(_join_due(room, s) for s in group):
            # a pair takes its two seats at the same boundary
            for s in group:
                _seat_newcomer(room, s, room.pending_joins[s])


def _seat_newcomer(room: Room, seat: int, pj: PendingJoin) -> None:
    """The handover: the newcomer holds the seat from here. A bot seat
    changes hands in place, as a mid-game claim does; an away player's seat
    gets a new Seat and its owner's socket is sent back to the lobby."""
    old = room.seats[seat]
    at_round_end = room.round.phase == "round_end"
    if room.round.phase == "declare":
        room.round.passed.discard(seat)
    took = old.name
    took_bot = old.is_bot
    before = None if old.is_bot else old.user_id
    if old.is_bot:
        me = old
        me.bot_name = old.name
    else:
        displaced_ws, owner = old.ws, old.queue_id
        _detach(old, room, old.gen)
        old.removed = True
        me = Seat(name=pj.name, bot_name=f"Bot {seat}")
        room.seats[seat] = me
        holder = MATCHMAKER._live(owner) if owner is not None else None
        if holder is not None and displaced_ws is not None and holder.ws is displaced_ws:
            holder.push({"type": "left", "reason": "seat_given",
                         "message": "You were away for a whole round, so a new player "
                                    "took your seat."})
    me.is_bot = False
    me.name = pj.name
    me.user_id = _account_of(pj.uid)
    me.queue_id = pj.uid
    me.device = pj.conn.device
    me.token = secrets.token_urlsafe(12)
    me.bot_announced = False
    me.away, me.away_since = False, None
    me.timeouts_in_row = me.timeouts_in_round = 0
    _clear_move_clock(me)
    me.joined_round = None if at_round_end else room.game.round_no
    me.took_from = None if at_round_end else (took, took_bot, room.game.round_no)
    if at_round_end:
        room.round_end_joins[seat] = pj.name
    del room.pending_joins[seat]
    pj.conn.joining = None
    saved_games.seat_changed(room, seat)
    room.companion_homes.pop(seat, None)
    ranked_bots.seat_changed(room, seat, before, lambda: kick_bots(room))
    spectate.claimed(room, room.log_event("seat_claimed", seat=seat, name=pj.name, bot=False),
                     me.user_id)
    gen = _attach(room, me, pj.conn.ws)
    pj.conn.adopted = (room, me, gen)
    MATCHMAKER.join_seated(pj.uid)
    chat_system(room, f"{pj.name} took {took}'s seat",
                system_event("took_seat", pj.name, took, took_bot))


# The least time between two moves one seat shares with the table, by move.
COMPANION_GAPS = {"special": 5.0, "home": 1.0}


def companion_message(room: Room, me: Seat, msg: dict, now: float | None = None) -> bool:
    """A seated person's companion move, shared with everyone else at the
    table: its special (``{"act": "special"}``) or the spot they parked it
    (``{"act": "home", "x", "y"}``, a point of the felt's safe area from 0 to
    1). Only the seat's own live socket, a person with a companion drawn,
    sends one; a move sooner than ``COMPANION_GAPS`` after the seat's last of
    its kind, a bad point or anything else is dropped without a word. A home
    is kept for the frames a rejoin reads (``companion_homes``). True when
    it was relayed."""
    act = msg.get("act")
    if not isinstance(act, str) or act not in COMPANION_GAPS or me not in room.seats or me.is_bot or not me.connected:
        return False
    seat = room.seats.index(me)
    if seat_look(me) is None or room.game is None:
        return False
    out: dict[str, Any] = {"type": "companion", "seat": seat, "act": act}
    if act == "home":
        x, y = msg.get("x"), msg.get("y")
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 for v in (x, y)):
            return False
        out["x"], out["y"] = round(float(x), 4), round(float(y), 4)
    t = time.monotonic() if now is None else now
    if t - room.companion_sent.get((seat, act), -1e9) < COMPANION_GAPS[act]:
        return False
    room.companion_sent[(seat, act)] = t
    if act == "home":
        room.companion_homes[seat] = (out["x"], out["y"])
    for i, sd in enumerate(room.seats):
        if i != seat and sd is not None and sd.connected and not sd.is_bot:
            enqueue(sd, out)
    for i, pj in list(room.pending_joins.items()):
        pj.conn.push(out)
    return True


def _revert_to_bot(room: Room, seat: int) -> None:
    """A newcomer left during the round they joined: the seat is a bot's
    again (caller holds the lock and has detached the socket)."""
    sd = room.seats[seat]
    room.companion_homes.pop(seat, None)
    sd.is_bot = True
    sd.name = sd.bot_name or f"Bot {seat}"
    sd.user_id = None
    sd.queue_id = sd.device = None
    sd.token = secrets.token_urlsafe(12)
    sd.joined_round = None
    sd.took_from = None
    sd.away, sd.away_since = False, None
    sd.bot_announced = False
    sd.timeouts_in_row = sd.timeouts_in_round = 0
    _clear_move_clock(sd)
    sd.left_at = None
    sd.left_by_choice = False
    saved_games.seat_changed(room, seat)
    room.companion_homes.pop(seat, None)
    spectate.claimed(room, room.log_event("seat_claimed", seat=seat, name=sd.name, bot=True), None)


def _joined_leave_penalty(room: Room, qid: int | None) -> None:
    """Leaving (or abandoning) the round one joined mid-way: this table is
    never offered again to the account or guest (queue id ``qid``), and at a
    ranked table a queue cooldown starts. No rating cost follows: that round
    was never rated for them, and their next rated round is scored in full."""
    ranked = ratings.ranked(room)
    if qid is not None:
        MATCHMAKER.left_open_table(qid, room.code, cooldown=ranked)


def _joined_round_ended(room: Room) -> None:
    """At the end of a round someone joined mid-way: a newcomer who went
    away or whose socket the bot took over abandoned it, as a leave would."""
    game = room.game
    if game is None:
        return
    for sd in room.seats:
        if (sd is not None and not sd.is_bot and sd.joined_round == game.round_no
                and (sd.away or (not sd.connected and sd.bot_announced))):
            _joined_leave_penalty(room, sd.queue_id)


def room_back(code: str, user_id: int | None, device: str | None) -> int | None:
    """The seat this account or device left by choice in room ``code`` (a
    Duo's room from the queue) and may take back by Rejoin Duo, or None:
    the room gone, over or ranked (a ranked room offers no leaver its seat),
    or no such seat there."""
    room = rooms.get(code)
    if room is None or not _rejoinable(room):
        return None
    seat = _left_seat_of(room, device, user_id)
    return room.seats.index(seat) if seat is not None else None


def _rejoinable(room: Room) -> bool:
    game = room.game
    return (not room.matched and room.queued and not room.aborted and not room.closing
            and game is not None and not game.game_over)


MATCHMAKER = matchmaking.Matchmaker(start_room=start_matched_room,
                                    room_capacity=_room_capacity,
                                    room_live=lambda code: code in rooms,
                                    open_tables=open_tables,
                                    join_table=join_open_table,
                                    join_pair=join_pair_open_table,
                                    presence=presence_counts,
                                    watch=spectate.presence,
                                    watch_key=spectate.presence_key,
                                    room_back=room_back)


def _attach(room: Room, seat: Seat, ws: WebSocket) -> int:
    """Bind a socket to a seat as ONE transition (caller holds the room lock).

    Membership used to be updated inline at each call site — connected flag,
    queue, writer, cleanup task, scrollback — and the paths drifted apart.
    That is how a dropped player's seat became unreachable while still looking
    occupied (Jerry, 2026-08-03) and why Codex asked for a single owner of the
    transition.
    """
    # The round-end confirmation stays through a short absence or a socket
    # replacing a live one; a longer absence or a seat newly taken drops it.
    kept = seat.connected or (seat.left_at is not None
                              and now() - seat.left_at <= READY_KEEP_SECONDS)
    if not kept and seat in room.seats:
        room.ready.discard(room.seats.index(seat))
    if room.cleanup_task is not None:
        room.cleanup_task.cancel()
        room.cleanup_task = None
    room.closing = False             # a human is back: the game goes on
    if seat.writer is not None:      # displace any older live socket
        seat.writer.cancel()
    _resume_move_clock(room, seat)
    seat.gen += 1
    seat.ws, seat.connected = ws, True
    seat.left_at = None
    seat.left_by_choice = False
    seat.queue = asyncio.Queue(maxsize=128)
    seat.writer_error = None      # fresh socket, fresh writer
    seat.writer_exit = None
    seat.table_sent = None
    _start_writer(seat, ws)
    enqueue(seat, {"type": "resume", "token": seat.token, "gen": seat.gen})
    enqueue(seat, chat_snapshot(room, seat))   # one snapshot, before the first state
    return seat.gen


def _detach(seat: Seat, room: Room | None = None,
            gen: int | None = None) -> None:
    """Unbind a websocket from a seat (caller holds the room lock).

    A detached seat stops being waited on at the round end (``pending_ready``
    counts connected humans only). Its own confirmation is kept: ``_attach``
    drops it if the absence outlasts READY_KEEP_SECONDS, and a Leave drops
    it at once.
    """
    if gen is not None and gen != seat.gen:
        return                       # a newer socket owns this seat now
    seat.ws, seat.connected = None, False
    seat.left_at = now()
    if seat.writer is not None:
        seat.writer.cancel()
    seat.writer, seat.queue = None, None
    try:                     # watchdog clock; unavailable off-loop (tests)
        seat.last_seen = asyncio.get_event_loop().time()
    except RuntimeError:
        pass


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "rooms": len(rooms),
            "bot": served_bot_name(), "advanced": advanced_bot.health(),
            # Whether the compiled hot-path engine actually ACTIVATED, not
            # merely whether the .so shipped. `fast.py` falls back silently, so
            # without this a mismatched or missing extension is invisible and
            # the server just runs ~3x slower for months (it did).
            "fast": _fast_active(),
            # The served policy prior (#435), or null: a deploy that binds a
            # prior must show its SHA256 here, and a rollback must show null.
            "prior": _prior_health(),
            "pv_search": _pv_search_health(),
            # Whether optional Google sign-in is configured (GOOGLE_CLIENT_ID).
            "accounts": accounts.health(),
            # Since this process started: rooms, games, records on disk and
            # record write failures, so a quiet week and a silent log failure
            # read differently without opening the volume.
            "activity": ACTIVITY.health(),
            # Since this process started, how often each old message name
            # arrived: an alias may retire once its count stays at zero.
            "legacy_messages": dict(ACTIVITY.legacy_messages),
            # The served page's build id, as heartbeat_ready announces it.
            "web_build": WEB_BUILD,
            # Ladder matches are not rooms and never count in ``rooms``;
            # their counts and switches, no ids.
            "ladder": ladder_routes.health()}


def room_invite_seats(room: Room) -> list[tuple] | None:
    """A room's seats as its link preview shows them, from the Join panel's
    own projection (``room_seats_json``): a seat is free when that frame
    says a joiner may claim it, and none is when it says the table is full.
    A departed player's claimable seat is an empty seat, never their name;
    a reserved one keeps its holder, with its ``accounts.card_look``. None for a room a code join cannot
    enter: no game yet, over, aborted, closing or no longer the code's."""
    game = room.game
    if (rooms.get(room.code) is not room or room.aborted or room.closing
            or game is None or game.game_over):
        return None
    frame = room_seats_json(room)
    by_seat = {s["seat"]: s for s in frame["seats"]}
    seats: list[tuple[str, str | None, bool]] = []
    for i in range(4):
        s = by_seat.get(i)
        free = s is not None and bool(s["claimable"]) and not frame.get("full")
        if s is None:
            seats.append((invite_preview.OPEN, None, False))
        elif s["is_bot"]:
            seats.append((invite_preview.BOT, None, free))
        elif free:
            seats.append((invite_preview.OPEN, None, True))
        else:
            sd = room.seats[i]
            seats.append((invite_preview.PERSON, s["name"], False,
                          accounts.card_look(sd.user_id if sd is not None else None)))
    return seats


def invite_view(code: str) -> invite_preview.TableView | None:
    """The link preview's view of the live room or queued table ``code``
    names, as a join by that code would find it; None for any other code and
    for a table that join cannot enter."""
    room = rooms.get(code)
    if room is not None:
        seats = room_invite_seats(room)
        if seats is None:
            return None
        return invite_preview.table_view(code, room.host, seats, f"r{room.preview_id}")
    found = MATCHMAKER.invite_seats(code)
    if found is None:
        return None
    opener, seats, table_id = found
    return invite_preview.table_view(code, opener, seats, f"q{table_id}")


def preview_lookup(raw: object, ip: str) -> invite_preview.TableView | None:
    """``invite_view`` on the code peeks' own budget: a malformed code is
    never looked up, a lookup past the budget finds nothing, and a code
    that names nothing spends a miss, so guessing codes through previews is
    no cheaper than through the Join box."""
    code = invite_preview.valid_code(raw)
    if code is None or not _lookup_allowed(ip):
        return None
    if code not in rooms and not MATCHMAKER.has_code(code):
        limits.record_miss(ip)
        return None
    return invite_view(code)


async def og_table_card(code: str, request: Request) -> Response:
    """``GET /og/table/<code>.png?s=<state>``: the live table's card while
    its state is still the one the page's URL was made for; for any other
    code or state, the same card with no table on it. Reusable for a minute."""
    view = invite_preview.card_for(preview_lookup(code, accounts.client_ip(request)),
                                   request.query_params.get("s"))
    png = await asyncio.to_thread(invite_preview.render_png, view)
    return Response(png, media_type="image/png",
                    headers={"Cache-Control": f"public, max-age={int(invite_preview.CACHE_SECS)}"})


app.add_api_route("/og/table/{code}.png", og_table_card, methods=["GET", "HEAD"],
                  include_in_schema=False)


from .debug import register_debug  # noqa: E402

register_debug(app, rooms)
def detach_deleted_user(user_id: int) -> None:
    """``DELETE /api/me`` hook: every live seat held by the deleted account
    becomes a guest seat, and its open saved-game link is closed, so no later
    round or game links that id."""
    for room in list(rooms.values()):
        for index, seat in enumerate(room.seats):
            if seat is not None and seat.user_id == user_id:
                seat.user_id = None
                saved_games.seat_changed(room, index)


accounts.USER_DELETED_HOOKS.append(detach_deleted_user)

# Every open socket's queue view, so a rename reaches the sockets it was
# read into at the handshake.
LIVE_CONNS: "weakref.WeakSet[matchmaking.Conn]" = weakref.WeakSet()
_HANDSHAKE_RENAMES: dict[object, dict[int, str]] = {}


def _rename_seat(room: Room, seat: Seat, name: str) -> None:
    seat.name = name
    if room.game is not None and seat in room.seats:
        room.log_event("seat_renamed", seat=room.seats.index(seat), name=name)


async def _broadcast_locked(room: Room) -> None:
    async with room.lock:
        if rooms.get(room.code) is room and not room.aborted:
            await broadcast(room)


def rename_user(user_id: int, name: str) -> None:
    """``PATCH /api/me`` hook: the account's new effective name replaces the
    old one on its open sockets, in its pair and queue, and on every seat it
    holds or is about to take; each room it sits in is sent a fresh frame."""
    for renames in _HANDSHAKE_RENAMES.values():
        renames[user_id] = name
    for conn in list(LIVE_CONNS):
        if conn.user_id == user_id:
            conn.name = name
    MATCHMAKER.renamed(user_id, name)
    for room in list(rooms.values()):
        changed = False
        for seat in room.seats:
            if (seat is not None and not seat.is_bot and seat.user_id == user_id
                    and seat.name != name):
                _rename_seat(room, seat, name)
                changed = True
        for pj in room.pending_joins.values():
            if pj.uid == user_id and pj.name != name:
                pj.name = name
                changed = True
        for index in list(room.round_end_joins):
            if room.seats[index].user_id == user_id:
                room.round_end_joins[index] = name
        if changed:
            task = asyncio.get_running_loop().create_task(_broadcast_locked(room))
            _RENAME_TASKS.add(task)
            task.add_done_callback(_RENAME_TASKS.discard)


_RENAME_TASKS: set[asyncio.Task] = set()
accounts.USER_RENAMED_HOOKS.append(rename_user)
# /api/auth/*, /api/me, /api/me/games: registered before the static mount so the catch-all
# page handler never shadows them.
accounts.register_accounts(app)
saved_games.register_saved_games(app)
spectate.register_spectate(app)
ladder_routes.register_ladder(app)
ratings.register_ratings(app)
nearby_logs.register_nearby_logs(app)

# ------------------------------------------------------------------ static
# a registered bot's page, or a house bot's for any policy the ladder can seat
_LADDER_BOT_PAGE = re.compile(r"ladder/bots/(?:b_[0-9a-f]{12}|h_(?:" + "|".join(sorted(HOUSE_POLICIES)) + "))")


class WebFiles(StaticFiles):
    """The built page. Vite names every file under assets/ by its content
    hash, so those may be cached forever, and the sound clips and the tech
    report's fonts and films are fetched with a ``?v=`` version, so those may too; everything else (index.html,
    the icons, the og/ preview) keeps its name across deploys, so a browser
    re-checks it each load and picks up a new deploy at once instead of
    holding the old page, which points at the old assets.

    The build writes ``<file>.br`` and ``<file>.gz`` beside each file under
    assets/ (vite.config.ts); a browser that accepts one gets it, with the
    original file's type."""

    PRECOMPRESSED = (("br", ".br"), ("gzip", ".gz"))

    async def get_response(self, path: str, scope):
        from urllib.parse import parse_qs

        if path.casefold() == "ladder.html":
            return Response(status_code=404, headers={"Cache-Control": "no-store"})
        board = path in ("ladder", "ladder/start") or re.fullmatch(_LADDER_BOT_PAGE, path)
        ladder = board or re.fullmatch(r"ladder/games/g_[0-9a-f]{16}(?:/[1-9][0-9]{0,8})?", path)
        if ladder and scope["method"] in ("GET", "HEAD"):
            if ladder_routes.LADDER is None:
                return Response(status_code=404, headers={"Cache-Control": "no-store"})
            return await ladder_page(ladder_routes.LADDER, Path(self.directory) / ("ladder.html" if board else "index.html"), path)
        if path.startswith("assets/"):
            response = await self._precompressed(path, scope)
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            response.headers["Vary"] = "Accept-Encoding"
            return response
        if path in (".", "index.html") and scope["method"] in ("GET", "HEAD"):
            invite = self._invite_page(scope)
            if invite is not None:
                return invite
        response = await super().get_response(path, scope)
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        versioned = path.startswith(("sounds/", "report/")) and bool(query.get("v"))
        if versioned and response.status_code in (200, 304):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response

    def _invite_page(self, scope) -> HTMLResponse | None:
        """The page for an invite link ``/?code=<code>`` (or the older
        ``?room=``) to a live table: the same page with that table's preview
        tags, in Chinese when the asker prefers it. None for any other code,
        which gets the page as it is."""
        from urllib.parse import parse_qs

        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        raw = (query.get("code") or query.get("room") or [None])[0]
        if raw is None:
            return None
        request = Request(scope)
        view = preview_lookup(raw, accounts.client_ip(request))
        if view is None:
            return None
        try:
            page = (Path(self.directory) / "index.html").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        zh = invite_preview.prefers_zh(request.headers.get("accept-language"))
        return HTMLResponse(invite_preview.page_tags(page, view, zh),
                            headers={"Cache-Control": "no-cache", "Vary": "Accept-Language"})

    async def _precompressed(self, path, scope):
        import mimetypes
        import stat

        import anyio

        accepted = accepted_encodings(scope)
        if scope["method"] in ("GET", "HEAD") and not path.endswith((".br", ".gz")):
            for coding, suffix in self.PRECOMPRESSED:
                if coding not in accepted:
                    continue
                try:
                    full, found = await anyio.to_thread.run_sync(self.lookup_path, path + suffix)
                except (OSError, ValueError):
                    break
                if found is None or not stat.S_ISREG(found.st_mode):
                    continue
                response = self.file_response(full, found, scope)
                media_type = mimetypes.guess_type(path)[0] or "text/plain"
                if media_type.startswith("text/"):
                    media_type += "; charset=utf-8"
                response.headers["Content-Type"] = media_type
                response.headers["Content-Encoding"] = coding
                return response
        return await super().get_response(path, scope)


dist = Path(__file__).resolve().parents[3] / "web" / "dist"


def web_build(directory: Path) -> str | None:
    """The served page's build id: the ``shengji-build`` meta tag the web
    build writes into index.html (vite.config.ts), or None without one."""
    try:
        html = (directory / "index.html").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    found = re.search(r'<meta name="shengji-build" content="([A-Za-z0-9]{1,40})"', html)
    return found.group(1) if found else None


WEB_BUILD = web_build(dist)
support.register_support(app, dist)
if dist.is_dir():
    app.mount("/", WebFiles(directory=dist, html=True), name="web")


def main() -> None:
    import uvicorn
    uvicorn.run("shengji.api.server:app", host="0.0.0.0", port=8000, proxy_headers=False,
                ws_max_size=limits.WS_MAX_BYTES,
                ws_ping_interval=WS_PING_INTERVAL, ws_ping_timeout=WS_PING_TIMEOUT)
