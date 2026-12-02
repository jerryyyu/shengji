"""Bounds on what one client address, and everyone together, may hold.

One small machine serves every table, so sockets, rooms and code lookups are
bounded per client address (``accounts.client_ip``) and in total. The
per-address limits are set for a household or a shared network with several
players at once; they only bite on scripted traffic. Each limit reads its
environment variable once, at import.
"""
from __future__ import annotations

import os
import time
from collections import OrderedDict

from . import accounts


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


# Open sockets per client address, and on the whole server.
SOCKETS_PER_IP = _env_int("SHENGJI_SOCKETS_PER_IP", 40)
MAX_SOCKETS = _env_int("SHENGJI_MAX_SOCKETS", 3000)
# Live rooms ``create_room`` opened per client address, and live rooms of
# every kind (created or started from the queue) on the whole server.
ROOMS_PER_IP = _env_int("SHENGJI_ROOMS_PER_IP", 12)
MAX_ROOMS = _env_int("SHENGJI_MAX_ROOMS", 300)
# The ``server_busy`` refusal's text, for a room the cap keeps from opening.
BUSY_MESSAGE = "The server is full right now. Try again in a few minutes."

# ``create_room`` per client address per window.
CREATE_LIMIT = (_env_int("SHENGJI_CREATES_PER_IP", 30), 600.0)
# Code lookups (``peek_room``, ``join_room``) per client address per window,
# and lookups of a code that names nothing, which is what a sweep of the
# code space mostly makes.
LOOKUP_LIMIT = (_env_int("SHENGJI_LOOKUPS_PER_IP", 120), 60.0)
MISS_LIMIT = (_env_int("SHENGJI_MISSES_PER_IP", 30), 600.0)
# Queue starts (which can open a table with bots) per client address.
QUEUE_START_LIMIT = (_env_int("SHENGJI_QUEUE_STARTS_PER_IP", 60), 600.0)
# Room chat per sender, matching the waiting table's table_chat limit:
# every line is appended to the room log on the shared data volume.
ROOM_CHAT_LIMIT = (_env_int("SHENGJI_ROOM_CHATS_PER_MIN", 30), 60.0)
# Largest WebSocket message the server reads; every client message is a few
# hundred bytes (telemetry batches stop at 2 KiB).
WS_MAX_BYTES = 64 * 1024
# Largest HTTP request body the server reads. The largest legitimate one is
# an App Store notification or receipt (a JWS of at most 64 KiB in a small
# JSON wrapper); a path that reads its own body under its own cap (the
# Nearby log upload) is exempt from this one.
HTTP_BODY_MAX = 256 * 1024
# Guest device keys remembered (each names a guest queue id); the least
# recently seen is forgotten first.
MAX_GUEST_IDS = _env_int("SHENGJI_MAX_GUEST_IDS", 50_000)


class ServerBusy(Exception):
    """A room the whole-server cap refused before anything was built."""


def clock() -> float:
    """The limits' one clock, so tests advance time instead of sleeping."""
    return time.monotonic()


class SocketGate:
    """Open sockets per address and in total."""

    def __init__(self) -> None:
        self.open: dict[str, int] = {}
        self.total = 0

    def acquire(self, ip: str) -> bool:
        if self.total >= MAX_SOCKETS or self.open.get(ip, 0) >= SOCKETS_PER_IP:
            return False
        self.open[ip] = self.open.get(ip, 0) + 1
        self.total += 1
        return True

    def release(self, ip: str) -> None:
        n = self.open.get(ip, 0) - 1
        if n > 0:
            self.open[ip] = n
        else:
            self.open.pop(ip, None)
        self.total = max(0, self.total - 1)

    def reset(self) -> None:
        self.open.clear()
        self.total = 0


SOCKETS = SocketGate()
CREATES = accounts.RateLimiter(*CREATE_LIMIT)
LOOKUPS = accounts.RateLimiter(*LOOKUP_LIMIT)
MISSES = accounts.RateLimiter(*MISS_LIMIT)
QUEUE_STARTS = accounts.RateLimiter(*QUEUE_START_LIMIT)
ROOM_CHATS = accounts.RateLimiter(*ROOM_CHAT_LIMIT)


def allow(limiter: accounts.RateLimiter, ip: str) -> bool:
    return limiter.allow(ip, clock())


def misses_left(ip: str) -> bool:
    """Whether ``ip`` may still look up codes: its misses in the window are
    under the limit. Reading it records nothing."""
    q = MISSES._hits.get(ip)
    if not q:
        return True
    t = clock()
    return sum(1 for s in q if s > t - MISSES.window) < MISSES.limit


def record_miss(ip: str) -> None:
    MISSES.allow(ip, clock())


class GuestIds:
    """Device key -> guest queue id (-1, -2, ... in order of first use),
    holding at most ``MAX_GUEST_IDS`` keys: the least recently seen goes
    first, and a forgotten device that comes back gets a new id."""

    def __init__(self) -> None:
        self._ids: OrderedDict[str, int] = OrderedDict()
        self._next = 1

    def get(self, device: str | None, default: int | None = None) -> int | None:
        qid = self._ids.get(device) if device is not None else None
        if qid is None:
            return default
        self._ids.move_to_end(device)
        return qid

    def id_for(self, device: str) -> int:
        qid = self.get(device)
        if qid is None:
            qid = self._ids[device] = -self._next
            self._next += 1
            while len(self._ids) > MAX_GUEST_IDS:
                self._ids.popitem(last=False)
        return qid

    def __contains__(self, device: object) -> bool:
        return device in self._ids

    def __len__(self) -> int:
        return len(self._ids)

    def clear(self) -> None:
        self._ids.clear()
        self._next = 1


def reset() -> None:
    """Forget every count (tests)."""
    SOCKETS.reset()
    for limiter in (CREATES, LOOKUPS, MISSES, QUEUE_STARTS, ROOM_CHATS):
        limiter.reset()


_TOO_LARGE_BODY = b'{"detail":"body_too_large"}'


class BodyLimit:
    """Pure ASGI: an HTTP request whose body is over ``max_bytes`` gets a 413
    before any endpoint holds it. A declared ``Content-Length`` over the cap
    is refused unread; a streamed body stops at the first chunk past it, the
    endpoint sees the client gone and its answer is replaced by the 413.
    WebSockets and the ``exempt`` paths pass through untouched."""

    def __init__(self, inner, max_bytes: int = HTTP_BODY_MAX,
                 exempt: frozenset[str] = frozenset()):
        self.inner = inner
        self.max_bytes = max_bytes
        self.exempt = exempt

    async def _refuse(self, send_) -> None:
        await send_({"type": "http.response.start", "status": 413,
                     "headers": [(b"content-type", b"application/json"),
                                 (b"content-length", str(len(_TOO_LARGE_BODY)).encode()),
                                 (b"connection", b"close")]})
        await send_({"type": "http.response.body", "body": _TOO_LARGE_BODY})

    async def __call__(self, scope, receive, send_):
        if scope["type"] != "http" or scope.get("path") in self.exempt:
            await self.inner(scope, receive, send_)
            return
        for k, v in scope.get("headers", []):
            if k.lower() == b"content-length":
                try:
                    declared = int(v)
                except ValueError:
                    continue
                if declared > self.max_bytes:
                    await self._refuse(send_)
                    return
        received = 0
        over = False
        started = False

        async def capped_receive():
            nonlocal received, over
            if over:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    over = True
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message):
            nonlocal started
            if over and not started:
                return
            if message["type"] == "http.response.start":
                started = True
            await send_(message)

        try:
            await self.inner(scope, capped_receive, guarded_send)
        except Exception:
            if not over:
                raise
        if over and not started:
            await self._refuse(send_)
