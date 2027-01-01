"""The ladder's HTTP API under ``/api/ladder`` (spec section 2).

``register_ladder(app)`` adds the routes whatever the settings say; with the
ladder off (``SHENGJI_LADDER`` unset or 0) each answers 503
``ladder_disabled`` before reading anything, ``startup`` returns at once,
and no database is opened, no task runs and no table exists.

Who is who. A bot authenticates with ``Authorization: Bearer osj_…``.
Registration is anonymous: ``POST /bots`` returns a key once, and the key
itself is the only proof of ownership, so rotating takes the current key.
Each request's client address is reduced at once to its network tag
(``keys.ip_tag``); the address is never kept or logged, and neither is a
key or an ``Authorization`` header. Request bodies are read here, never by
a FastAPI model, so no validation error can echo what a client sent.

Limits (spec section 4): views 10 per 2 s per bot (5/s, burst 10) with one
open long-poll per bot and game (a newer one answers the older at once);
actions 5/s; ``/games/active`` one per 2 s; other bot calls 30/min; failed
authentication 20/min per address; registration 3 per 10 min and 10 per day
per network; public reads 60/min per address. A refused request gets 429
``rate_limited`` with ``Retry-After``.

Admin: ``/admin/pause`` and ``/admin/resume`` take the shared secret
``SHENGJI_LADDER_ADMIN_TOKEN`` as a Bearer token. Pause stops all tables
across restarts. Resume restores active games from their logs.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import math
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

from ..api import chat_filter
from ..api.accounts import RateLimiter, client_ip
from . import exposure, keys, ratings
from .config import LadderSettings, load
from .matchmaker import Matchmaker, NetworkFull, QueuePaused, engine_digest, house_id, table_config
from .people import TopPlayers
from .replays import Replayer
from .store import Bot, GameRow, LadderStore, NameTaken
from .summary import Summaries
from .table import Clock, DbRunner, LadderError, LadderTable, LoopClock, Runtime
from .view import SPEC_VERSION
from .watch import WATCHED, round_listing, watch_round

log = logging.getLogger(__name__)

BODY_MAX = 4 * 1024
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.\-]{2,31}")
DESCRIPTION_MAX = 280
RESERVED_NAMES = frozenset(("random", "heuristic", "standard", "r56", "house", "admin"))
REGISTRATIONS_PER_DAY = 10
DAY = 86400
TAG_SECRET_FILE = "ladder_tag_secret"
# a request tag is written to the store at most this often per bot and network
NOTE_EVERY_S = 60.0
# page views share one reading of the standings for this long, so a crawler
# costs the database no more than one visitor
STANDINGS_TTL_S = 30.0
# and after a failed reading none tries again for this long
STANDINGS_RETRY_S = 5.0


class ApiError(Exception):
    """A refusal in the spec's error shape: ``{"error": {code, message, rev}}``."""

    def __init__(self, status: int, code: str, message: str, *, extra: Mapping[str, object] | None = None,
                 retry_after: int | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = dict(extra or {})
        self.retry_after = retry_after

    def response(self) -> JSONResponse:
        body = {"code": self.code, "message": self.message, "rev": None, **self.extra}
        headers = {"Retry-After": str(self.retry_after)} if self.retry_after is not None else None
        return JSONResponse({"error": body}, status_code=self.status, headers=headers)


@dataclass
class Limits:
    view: RateLimiter
    action: RateLimiter
    active: RateLimiter
    other: RateLimiter
    auth_fail: RateLimiter
    register: RateLimiter
    public: RateLimiter

    @classmethod
    def make(cls) -> Limits:
        return cls(view=RateLimiter(10, 2.0), action=RateLimiter(5, 1.0), active=RateLimiter(1, 2.0),
                   other=RateLimiter(30, 60.0), auth_fail=RateLimiter(20, 60.0), register=RateLimiter(3, 600.0),
                   public=RateLimiter(60, 60.0))


def _retry_after(limiter: RateLimiter, key: str, now: float) -> int:
    hits = limiter._hits.get(key)
    return max(1, math.ceil(hits[0] + limiter.window - now)) if hits else 1


def _exhausted(limiter: RateLimiter, key: str, now: float) -> bool:
    """Whether ``key`` is at its limit; reading records nothing."""
    hits = limiter._hits.get(key)
    return bool(hits) and sum(1 for t in hits if t > now - limiter.window) >= limiter.limit


def _tag_secret(directory: Path) -> bytes:
    """The network tags' HMAC key kept beside the database, made once."""
    path = directory / TAG_SECRET_FILE
    directory.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_bytes()
    secret = os.urandom(32)
    with os.fdopen(fd, "wb") as f:
        f.write(secret)
    return secret


class Ladder:
    """The running ladder: its store, matchmaker, limits and long-polls."""

    def __init__(self, settings: LadderSettings, store: LadderStore, mm: Matchmaker, *, secret: bytes,
                 now: Callable[[], float]) -> None:
        self.settings = settings
        self.store = store
        self.mm = mm
        # None unless the settings turn replays on
        self.replayer: Replayer | None = None
        self.secret = secret
        self.now = now
        self.limits = Limits.make()
        self.summaries = Summaries()
        self.people = TopPlayers(now)
        self.polls: dict[tuple[str, str], asyncio.Event] = {}
        self._noted: dict[tuple[str, str], tuple[float, bool]] = {}
        self._swept = -math.inf
        # the last standings read (None before the first), and when to read again
        self._standings: list[dict[str, Any]] | None = None
        self._standings_due = -math.inf
        self._standings_lock = asyncio.Lock()

    def db[T](self, fn: Callable[[], T]) -> Awaitable[T]:
        return self.mm.runtime.db()(fn)

    def house_ids(self) -> list[str]:
        return [house_id(p) for p in self.mm.seated_policies()]

    async def standings(self) -> list[dict[str, Any]] | None:
        """The public board's entries for the web pages. One reading at a
        time: requests that find it due wait for the one under way and take
        its answer. A failed reading leaves the last good one standing, or
        None when there is none, and is not repeated for ``STANDINGS_RETRY_S``."""
        if self.now() < self._standings_due:
            return self._standings
        async with self._standings_lock:
            if self.now() < self._standings_due:
                return self._standings
            try:
                board = await self.db(partial(ratings.leaderboard, self.store, self.house_ids()))
            except Exception:
                log.exception("ladder standings unavailable")
                self._standings_due = self.now() + STANDINGS_RETRY_S
            else:
                self._standings = board["bots"]
                self._standings_due = self.now() + STANDINGS_TTL_S
            return self._standings

    # ------------------------------------------------------------ guards
    def limit(self, limiter: RateLimiter, key: str) -> None:
        t = self.now()
        if not limiter.allow(key, t):
            raise ApiError(429, "rate_limited", "too many requests",
                           retry_after=_retry_after(limiter, key, t))

    def tag(self, request: Request) -> str:
        return keys.ip_tag(client_ip(request), self.secret)

    def _failed_auth(self, request: Request, message: str) -> ApiError:
        ip = client_ip(request)
        t = self.now()
        if not self.limits.auth_fail.allow(ip, t):
            return ApiError(429, "rate_limited", "too many failed attempts",
                            retry_after=_retry_after(self.limits.auth_fail, ip, t))
        return ApiError(401, "unauthorized", message)

    async def bot(self, request: Request, *, heartbeat: bool = False) -> Bot:
        """The bot whose key the request carries; notes its network."""
        ip = client_ip(request)
        if _exhausted(self.limits.auth_fail, ip, self.now()):
            raise ApiError(429, "rate_limited", "too many failed attempts",
                           retry_after=_retry_after(self.limits.auth_fail, ip, self.now()))
        key = keys.bearer(request.headers.get("authorization"))
        bot = await self.db(partial(keys.lookup, self.store, key)) if key else None
        if bot is None:
            raise self._failed_auth(request, "a valid ladder key is required")
        if bot.status != "active":
            raise ApiError(401, "unauthorized", "this bot is not active")
        tag = self.tag(request)
        self._sweep_noted()
        now = self.now()
        # A status lookup must not throttle the first durable heartbeat.
        noted, live = self._noted.get((bot.id, tag), (-math.inf, False))
        if now - noted >= NOTE_EVERY_S or (heartbeat and not live):
            await self.db(partial(self.store.note_request, bot.id, tag, heartbeat=heartbeat))
            self._noted[(bot.id, tag)] = (now, heartbeat)
        # A concurrent join may have populated the queue during the write.
        await self.mm.seen(bot.id, tag, heartbeat=heartbeat)
        return bot

    def _sweep_noted(self) -> None:
        """Forget throttle entries past their ``NOTE_EVERY_S`` horizon, at
        most once per horizon, so the cache holds only the last minute."""
        now = self.now()
        if now - self._swept < NOTE_EVERY_S:
            return
        self._swept = now
        self._noted = {k: t for k, t in self._noted.items() if now - t[0] < NOTE_EVERY_S}

    def admin(self, request: Request) -> None:
        token = self.settings.admin_token
        scheme, _, given = (request.headers.get("authorization") or "").partition(" ")
        if not (token and scheme.lower() == "bearer"
                and hmac.compare_digest(given.strip().encode(), token.encode())):
            raise self._failed_auth(request, "the admin token is required")

    # ------------------------------------------------------------ tables
    async def seat(self, bot: Bot, game_id: str) -> tuple[LadderTable, int]:
        """The bot's table and seat for ``game_id``."""
        table = self.mm.table(game_id)
        if table is None:
            row = await self.db(partial(self.store.game, game_id))
            if row is None:
                raise ApiError(404, "not_found", "no such game")
            if bot.id not in row.seats:
                raise ApiError(403, "not_seated", "this bot is not seated in that game")
            if row.status == "active":
                raise ApiError(503, "ladder_paused", "the game is not running on this server")
            raise ApiError(410, "game_over", "the game is over")
        seat = next((s for s, info in enumerate(table.seats) if info.bot_id == bot.id and not info.house), None)
        if seat is None:
            raise ApiError(403, "not_seated", "this bot is not seated in that game")
        if self.mm.paused and table.status in ("active", "paused"):
            raise ApiError(503, "ladder_paused", "the ladder is paused")
        return table, seat

    async def poll(self, table: LadderTable, key: tuple[str, str], *, after: int, wait: float) -> bool:
        """Wait for ``table`` to pass ``after`` for at most ``wait`` seconds.
        A newer poll for the same key ends this one; returns False then."""
        older = self.polls.get(key)
        if older is not None:
            older.set()
        mine = self.polls[key] = asyncio.Event()
        changed = asyncio.ensure_future(table.wait_rev(after, wait))
        cut = asyncio.ensure_future(mine.wait())
        try:
            await asyncio.wait({changed, cut}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            changed.cancel()
            cut.cancel()
            if self.polls.get(key) is mine:
                del self.polls[key]
        return not mine.is_set()

    async def view(self, table: LadderTable, key: tuple[str, str], *, after: int | None, wait: float) -> None:
        """Hold a view request until there is something new to show: a rev
        past ``after``, and a table neither starting nor replaying."""
        clock = self.mm.clock
        end = clock.now() + wait
        while table.status == "active" and (table.replaying or table.game.round is None
                                            or (after is not None and table.rev <= after)):
            left = end - clock.now()
            if left <= 0 or not await self.poll(table, key, after=table.rev, wait=left):
                break
        if table.replaying or table.game.round is None:
            raise ApiError(503, "ladder_paused", "the table is starting; ask again", extra={"rev": table.rev})


LADDER: Ladder | None = None


def _svc() -> Ladder:
    if LADDER is None:
        raise ApiError(503, "ladder_disabled", "the ladder is off")
    return LADDER


async def startup(settings: LadderSettings | None = None, *, store: LadderStore | None = None,
                  clock: Clock | None = None, now: Callable[[], float] = time.time,
                  run_db: DbRunner | None = None) -> Ladder | None:
    """Start the ladder when it is on: resume every active game, then tick.
    Off, it does nothing at all. A test passes its own clocks and an
    inline ``run_db``."""
    global LADDER  # noqa: PLW0603 - one ladder per process, like server.rooms
    settings = settings if settings is not None else load()
    if not settings.enabled:
        LADDER = None
        return None
    store = store if store is not None else LadderStore(clock=now)
    clock = clock if clock is not None else LoopClock()
    secret = settings.tag_secret or await store.run(partial(_tag_secret, store.path.parent))
    mm = Matchmaker(settings, Runtime(store, clock, run_db), engine=await asyncio.to_thread(engine_digest), now=now)
    await mm.start()
    LADDER = Ladder(settings, store, mm, secret=secret, now=now)
    if settings.replays:
        LADDER.replayer = Replayer(mm.runtime, mm.worker)
        LADDER.replayer.start()
    return LADDER


def heed_rooms(ladder: Ladder | None, occupied: Callable[[], bool]) -> None:
    """Have the replays rest while ``occupied`` says people have a room open."""
    if ladder is not None and ladder.replayer is not None:
        ladder.replayer.occupied = occupied


async def shutdown() -> None:
    """Stop ticking and pause the running tables; their games stay active."""
    global LADDER
    ladder, LADDER = LADDER, None
    if ladder is not None:
        # a replay's decision in the worker ends only once ``mm.stop`` kills it
        if ladder.replayer is not None:
            ladder.replayer.cancel()
        await ladder.mm.stop()
        if ladder.replayer is not None:
            await ladder.replayer.stopped()


def health() -> dict[str, object]:
    """The ``/healthz`` ladder block: counts and switches, never an id."""
    if LADDER is None:
        return {"enabled": False}
    replays = {"replays": LADDER.replayer.health()} if LADDER.replayer is not None else {}
    return {"enabled": True, **LADDER.mm.health(), **replays}


# ------------------------------------------------------------- reading
async def _body(request: Request) -> object:
    """The request's JSON body, at most ``BODY_MAX`` bytes."""
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > BODY_MAX:
        raise ApiError(413, "body_too_large", f"the body is capped at {BODY_MAX} bytes")
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > BODY_MAX:
            raise ApiError(413, "body_too_large", f"the body is capped at {BODY_MAX} bytes")
    try:
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise ApiError(400, "bad_request", "the body is not JSON") from None


def _int_param(request: Request, name: str) -> int | None:
    raw = request.query_params.get(name)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        raise ApiError(400, "bad_request", f"{name} must be an integer") from None


def _wait_param(request: Request, cap: float) -> float:
    raw = request.query_params.get("wait")
    if raw is None:
        return cap
    try:
        wait = float(raw)
    except ValueError:
        raise ApiError(400, "bad_request", "wait must be a number of seconds") from None
    if not 0 <= wait <= cap:
        raise ApiError(400, "bad_request", f"wait must be 0 to {cap:g} seconds")
    return wait


def _name(body: Mapping[str, object]) -> str:
    name = body.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name.strip()):
        raise ApiError(400, "bad_request", "name: 3 to 32 letters, digits, spaces, '_', '.' or '-', "
                                           "starting with a letter or digit")
    name = name.strip()
    # "house" also starts every house bot's name ("House R56")
    if name.lower() in RESERVED_NAMES or name.lower().startswith("house") or chat_filter.contains(name):
        raise ApiError(400, "bad_request", "that name is not allowed", extra={"reason": "name_not_allowed"})
    return name


def _description(body: Mapping[str, object]) -> str:
    text = body.get("description", "")
    if not isinstance(text, str) or len(text) > DESCRIPTION_MAX:
        raise ApiError(400, "bad_request", f"description: text of at most {DESCRIPTION_MAX} characters")
    return chat_filter.mask(text.strip())


def _bot_json(bot: Bot) -> dict[str, object]:
    return {"id": bot.id, "name": bot.name, "description": bot.description, "status": bot.status,
            "created_at": bot.created_at}


def _table_error(table: LadderTable, exc: LadderError) -> ApiError:
    """A table's refusal in the API's codes."""
    extra = dict(exc.extra)
    rev = extra.pop("rev", table.rev)
    code, status = exc.code, exc.status
    if code == "paused":
        code = "ladder_paused"
    elif code == "forfeited":
        code = "not_your_turn"
        extra["reason"] = "forfeited"
    extra["rev"] = rev if isinstance(rev, int) else table.rev
    return ApiError(status, code, exc.message, extra=extra)


# --------------------------------------------------------------- routes
router = APIRouter(prefix="/api/ladder")


@router.post("/bots")
async def register(request: Request) -> JSONResponse:
    ladder = _svc()
    tag = ladder.tag(request)
    ladder.limit(ladder.limits.register, tag)
    body = await _body(request)
    if not isinstance(body, dict):
        raise ApiError(400, "bad_request", "the body must be an object with name and description")
    name, description = _name(body), _description(body)
    since = int(ladder.now()) - DAY
    if await ladder.db(partial(ladder.store.registrations_since, tag, since)) >= REGISTRATIONS_PER_DAY:
        raise ApiError(429, "rate_limited", "too many bots registered from this network today",
                       retry_after=3600)
    try:
        bot, key = await ladder.db(partial(keys.register, ladder.store, name=name, description=description,
                                           reg_tag=tag))
    except NameTaken:
        raise ApiError(400, "bad_request", "that name is taken", extra={"reason": "name_taken"}) from None
    return JSONResponse({"bot": {"id": bot.id, "name": bot.name}, "api_key": key}, status_code=201)


@router.post("/bots/{bot_id}/rotate-key")
async def rotate_key(bot_id: str, request: Request) -> dict[str, object]:
    ladder = _svc()
    bot = await ladder.bot(request)
    ladder.limit(ladder.limits.other, bot.id)
    if bot.id != bot_id:
        raise ApiError(403, "owner_required", "a bot's key rotates only with its own current key")
    try:
        new_key = await ladder.db(partial(keys.rotate, ladder.store, bot.id))
    except KeyError as exc:
        raise ApiError(401, "unauthorized", "this bot is not active") from exc
    return {"bot": {"id": bot.id, "name": bot.name}, "api_key": new_key}


def _placement(store: LadderStore, bot_id: str, house: Sequence[str] = ()) -> dict[str, Any]:
    # The published rank changes only on a fit. A builder can see a
    # finished game's progress immediately, even before the first fit.
    entry = ratings.standing(store, bot_id, house)
    rounds, partners = store.rated_exposure(bot_id)
    pinned = bot_id in ratings.ANCHORS
    needed = {"rounds": 0 if pinned else max(0, ratings.PROVISIONAL_ROUNDS - rounds),
              "partners": 0 if pinned else max(0, ratings.PROVISIONAL_PARTNERS - partners)}
    return {"standing": entry, "rank": entry["rank"] if entry else None,
            "rounds": rounds, "partners": partners, "placement_needed": needed,
            "placement_target": {"rounds": ratings.PROVISIONAL_ROUNDS, "partners": ratings.PROVISIONAL_PARTNERS},
            "page_url": f"https://playshengji.com/ladder/bots/{bot_id}"}


@router.get("/bots/me")
async def me(request: Request) -> dict[str, object]:
    ladder = _svc()
    bot = await ladder.bot(request)
    ladder.limit(ladder.limits.other, bot.id)
    forfeits, until = await ladder.db(partial(ladder.store.forfeits, bot.id))
    strikes = await ladder.db(partial(ladder.store.strike_count, bot.id, int(ladder.now()) - DAY))
    placement = await ladder.db(partial(_placement, ladder.store, bot.id, ladder.house_ids()))
    return {"bot": _bot_json(bot),
            **{k: placement[k] for k in ("page_url", "rank", "rounds", "partners", "placement_needed", "placement_target")},
            "queue": {"queued": bot.id in ladder.mm.queue, "paused": ladder.mm.paused or until is not None,
                      "position": ladder.mm.position(bot.id) if until is None else None},
            "games": [t.game_id for t, _ in ladder.mm.seated(bot.id)],
            "strikes_24h": strikes, "forfeits_24h": forfeits, "forfeit_cooldown_until": until}


def _profile(store: LadderStore, bot_id: str, engine: str | None, *, house: Sequence[str], vs: str | None) -> dict[str, Any]:
    bot = store.bot(bot_id)
    if bot is None or bot.status != "active":
        raise ApiError(404, "not_found", "no public bot with that id")
    return {"bot": {"id": bot.id, "name": bot.name, "house": bot.kind == "house"},
            **_placement(store, bot_id, house), "games": store.recent_games(bot_id, engine=engine),
            "record": store.record(bot_id), **store.met(bot_id, ratings.newest(store), vs),
            "benchmark": ratings.ANCHORS[ratings.BENCHMARK],
            "history": store.rating_history(bot_id)}


@router.get("/bots/{bot_id}")
async def profile(bot_id: str, request: Request, *, current_engine: bool = False, vs: str | None = None) -> dict[str, Any]:
    ladder = _svc()
    ladder.limit(ladder.limits.public, client_ip(request))
    engine = ladder.mm.engine if current_engine else None
    result = await ladder.db(partial(_profile, ladder.store, bot_id, engine, house=ladder.house_ids(), vs=vs))
    playing = [table.game_id for table in ladder.mm.tables.values() for seat, info in enumerate(table.seats)
               if table.status == "active" and info.bot_id == bot_id and seat not in table.forfeited]
    # a house bot can sit at several tables, and none of them is its page's one game
    result |= {"playing_now": bool(playing), "live_game": playing[0] if len(set(playing)) == 1 else None}
    return result


@router.get("/games/recent")
async def recent_games(request: Request, *, current_engine: bool = False) -> dict[str, Any]:
    ladder = _svc()
    ladder.limit(ladder.limits.public, client_ip(request))
    engine = ladder.mm.engine if current_engine else None
    return {"games": await ladder.db(partial(ladder.store.recent_games, engine=engine))}


@router.get("/games/live")
async def live_games(request: Request) -> dict[str, Any]:
    """The games being played, with nothing of the round in play but its
    number: a card shown now could reach a bot at the table."""
    ladder = _svc()
    ladder.limit(ladder.limits.public, client_ip(request))
    return {"games": [
        {"id": t.game_id, "round": t.rounds_done + 1, "levels": list(t.game.levels),
         "seats": [{"seat": i, "bot_id": s.bot_id, "name": s.name} for i, s in enumerate(t.seats)],
         **({"exhibition": True} if t.exhibition else {})}
        for t in ladder.mm.tables.values() if t.status == "active" and not t.replaying and not t.game.game_over]}


@router.post("/queue")
async def join_queue(request: Request) -> dict[str, object]:
    ladder = _svc()
    bot = await ladder.bot(request, heartbeat=True)
    ladder.limit(ladder.limits.other, bot.id)
    if ladder.mm.paused:
        raise ApiError(503, "ladder_paused", "the ladder is paused; no new games start")
    _, until = await ladder.db(partial(ladder.store.forfeits, bot.id))
    if until is not None:
        retry = max(1, until - int(ladder.now()))
        raise ApiError(409, "forfeit_cooldown", "queue paused after forfeits",
                       extra={"reason": "forfeit_cooldown", "retry_after": retry}, retry_after=retry)
    try:
        await ladder.mm.join(bot)
    except KeyError as exc:
        raise ApiError(401, "unauthorized", "this bot is not active") from exc
    except QueuePaused as exc:
        raise ApiError(503, "ladder_paused", "the ladder is paused") from exc
    except NetworkFull as exc:
        raise ApiError(429, "rate_limited", "network queue limit reached",
                       retry_after=max(1, math.ceil(ladder.mm.settings.seen_window_s))) from exc
    return {"queued": True}


@router.delete("/queue")
async def leave_queue(request: Request) -> dict[str, object]:
    ladder = _svc()
    bot = await ladder.bot(request)
    ladder.limit(ladder.limits.other, bot.id)
    await ladder.mm.leave(bot.id)
    return {"queued": False}


@router.get("/games/active")
async def active_games(request: Request) -> dict[str, object]:
    ladder = _svc()
    bot = await ladder.bot(request, heartbeat=True)
    if ladder.mm.paused:
        raise ApiError(503, "ladder_paused", "the ladder is paused")
    if ladder.mm.awaiting_recovery(bot.id):
        raise ApiError(503, "ladder_paused", "your game is awaiting server recovery")
    ladder.limit(ladder.limits.active, bot.id)
    games = []
    for table, seat in ladder.mm.seated(bot.id):
        games.append({"id": table.game_id, "status": table.status, "seat": seat, "rev": table.rev,
                      "to_act": table.remote_to_act(seat)})
    return {"games": games}


@router.get("/games/{game_id}/view")
async def game_view(game_id: str, request: Request) -> dict[str, Any]:
    ladder = _svc()
    bot = await ladder.bot(request, heartbeat=True)
    after = _int_param(request, "after_rev")
    wait = _wait_param(request, ladder.settings.long_poll_max_s)
    ladder.limit(ladder.limits.view, bot.id)
    table, seat = await ladder.seat(bot, game_id)
    await ladder.view(table, (bot.id, game_id), after=after, wait=wait if after is not None else 0.0)
    return await table.remote_view(seat)


@router.post("/games/{game_id}/action")
async def game_action(game_id: str, request: Request) -> dict[str, Any]:
    ladder = _svc()
    bot = await ladder.bot(request, heartbeat=True)
    body = await _body(request)
    ladder.limit(ladder.limits.action, bot.id)
    rev = body.get("rev") if isinstance(body, dict) else None
    if not isinstance(body, dict) or not isinstance(rev, int) or isinstance(rev, bool) or "action" not in body:
        raise ApiError(400, "bad_request", "the body must be {\"rev\": int, \"action\": {...}}")
    table, seat = await ladder.seat(bot, game_id)
    try:
        return await table.submit(seat, rev, body["action"])
    except LadderError as exc:
        raise _table_error(table, exc) from None


@router.get("/games/{game_id}/rounds")
async def round_list(game_id: str, request: Request) -> dict[str, Any]:
    ladder = _svc()
    ladder.limit(ladder.limits.public, client_ip(request))

    def listing() -> dict[str, Any]:
        row = ladder.store.game(game_id)
        if row is None or row.status not in WATCHED:
            raise ApiError(404, "not_found", "no replayable game with that id")
        names = [bot.name if (bot := ladder.store.bot(b)) else b for b in row.seats]
        result = row.result or {}
        gone = [names[seat] for seat in result.get("forfeited", [])]
        listed = round_listing(row, ladder.store.rounds(game_id))
        live = row.status == "active"
        return {"players": names, "winner_team": exposure.winner(result), **listed, "forfeited": gone, "live": live,
                "summary": None if live else ladder.summaries.read(ladder.store, game_id, listed["rounds"])}

    return await ladder.db(listing)


@router.get("/games/{game_id}/rounds/{number}")
async def round_replay(game_id: str, number: str, request: Request) -> dict[str, Any]:
    ladder = _svc()
    ladder.limit(ladder.limits.public, client_ip(request))
    if not re.fullmatch(r"[1-9][0-9]{0,8}", number):
        raise ApiError(400, "bad_request", "expected a positive round number")
    doc = await ladder.db(partial(watch_round, ladder.store, game_id, int(number)))
    if doc is None:
        raise ApiError(404, "not_found", "no replayable finished round with that id")
    return doc


@router.get("/games/{game_id}/replay")
async def replay(game_id: str, request: Request) -> dict[str, Any]:
    ladder = _svc()
    ladder.limit(ladder.limits.public, client_ip(request))
    row = await ladder.db(partial(ladder.store.game, game_id))
    if row is None or row.status != "finished":
        raise ApiError(404, "not_found", "no finished game with that id")
    return await ladder.db(partial(_replay, ladder.store, row))


def _replay(store: LadderStore, row: GameRow) -> dict[str, Any]:
    """An ended game in full: seats, configuration, result, every logged
    decision and round, and the seed secret that rebuilds each deal."""
    names = [b.name if (b := store.bot(i)) is not None else i for i in row.seats]
    house = [i.startswith("h_") for i in row.seats]
    actions = [{"seq": a.seq, "round_no": a.round_no, "seat": a.seat, "rev": a.rev, "kind": a.kind,
                "cards": list(a.cards), "played": list(a.played) if a.played is not None else None,
                "auto": a.auto, "at": a.at} for a in store.actions(row.id)]
    return {"spec": SPEC_VERSION,
            "game": {"id": row.id, "status": row.status, "engine": row.engine_digest, "config": row.config,
                     "seats": [{"seat": s, "bot_id": b, "name": names[s], "house": house[s]}
                               for s, b in enumerate(row.seats)],
                     "created_at": row.created_at, "ended_at": row.ended_at, "result": row.result,
                     "rated": row.rated},
            "seed_secret": row.seed_secret.hex(),
            "actions": actions,
            "rounds": [asdict(r) for r in store.rounds(row.id)]}


@router.get("/info")
async def info(request: Request) -> dict[str, Any]:
    ladder = _svc()
    ladder.limit(ladder.limits.public, client_ip(request))
    return {"spec": SPEC_VERSION, "engine_digest": ladder.mm.engine,
            "config": asdict(table_config(ladder.settings)),
            "long_poll_max_s": ladder.settings.long_poll_max_s, "body_max": BODY_MAX, "house": list(ladder.mm.house_policies()),
            "paused": ladder.mm.paused, "research": sorted(ladder.settings.research)}


@router.get("/leaderboard")
async def leaderboard(request: Request) -> dict[str, Any]:
    ladder = _svc()
    ladder.limit(ladder.limits.public, client_ip(request))
    board = await ladder.db(partial(ratings.leaderboard, ladder.store, ladder.house_ids()))
    return board | {"benchmark": ratings.ANCHORS[ratings.BENCHMARK], "top_players": await ladder.people.average()}


@router.post("/admin/bots/{bot_id}/ban")
async def ban(bot_id: str, request: Request) -> dict[str, object]:
    ladder = _svc()
    ladder.admin(request)
    body = await _body(request)
    reason = body.get("reason") if isinstance(body, dict) else None
    if not isinstance(reason, str) or reason not in {"collusion", "feeding", "farming", "automation", "abuse"}:
        raise ApiError(400, "bad_request", "a moderation reason code is required")
    try:
        count = await ladder.mm.ban(bot_id, reason)
    except KeyError as exc:
        raise ApiError(404, "not_found", "no remote bot with that id") from exc
    return {"banned": True, "voided": count}


@router.post("/admin/bots/{bot_id}/hidden")
async def hide(bot_id: str, request: Request) -> dict[str, object]:
    """Take a remote bot off the board, or put it back. Not a ban: it plays
    on, and its page, replays and every rating stay."""
    ladder = _svc()
    ladder.admin(request)
    body = await _body(request)
    hidden = body.get("hidden") if isinstance(body, dict) else None
    if not isinstance(hidden, bool):
        raise ApiError(400, "bad_request", "hidden must be true or false")
    try:
        await ladder.db(partial(ladder.store.set_hidden, bot_id, hidden=hidden))
    except KeyError as exc:
        raise ApiError(404, "not_found", "no remote bot with that id") from exc
    return {"hidden": hidden}


@router.post("/admin/pause")
async def admin_pause(request: Request) -> dict[str, object]:
    ladder = _svc()
    ladder.admin(request)
    await ladder.mm.set_paused(paused=True)
    return health()


@router.post("/admin/resume")
async def admin_resume(request: Request) -> dict[str, object]:
    ladder = _svc()
    ladder.admin(request)
    await ladder.mm.set_paused(paused=False)
    return health()


async def _refusal(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    return exc.response()


def register_ladder(app: FastAPI) -> None:
    app.include_router(router)
    app.add_exception_handler(ApiError, _refusal)
