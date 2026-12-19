"""The ladder's own SQLite file: bots, their keys, games, the action log,
round results, strikes, rating fits and per-day request tags.

It is kept apart from the accounts database so a ladder migration never
touches a player's data. As in ``api.accounts.Store``: WAL, a fresh
connection per call, a ``SCHEMA`` list of versions, and ``run`` to move one
call off the event loop.

Two things never enter this file: an API key (only its SHA-256, from
``keys.key_hash``) and an IP address (only ``keys.ip_tag``, a truncated
HMAC of the /24 or /48 network). Registration is anonymous, so a bot's
owner is known only by those tags.
"""
from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..api.accounts import data_dir

# request tags are kept this long, enough for the audit's lookback
REQ_META_DAYS = 30
DAY_SECONDS = 86400
_HASH_RE = re.compile(r"[0-9a-f]{64}")
_TAG_RE = re.compile(r"[0-9a-f]{16}")

_V1 = """
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS ladder_bots (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    house_policy TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    want_games INTEGER NOT NULL DEFAULT 0,
    reg_tag TEXT,
    created_at INTEGER NOT NULL,
    last_seen_at INTEGER
);
CREATE INDEX IF NOT EXISTS ladder_bots_reg_tag ON ladder_bots(reg_tag);
CREATE TABLE IF NOT EXISTS ladder_keys (
    key_hash TEXT PRIMARY KEY,
    bot_id TEXT NOT NULL REFERENCES ladder_bots(id),
    created_at INTEGER NOT NULL,
    revoked_at INTEGER
);
CREATE INDEX IF NOT EXISTS ladder_keys_bot ON ladder_keys(bot_id);
CREATE TABLE IF NOT EXISTS ladder_req_meta (
    bot_id TEXT NOT NULL REFERENCES ladder_bots(id),
    day INTEGER NOT NULL,
    ip_tag TEXT NOT NULL,
    n INTEGER NOT NULL,
    PRIMARY KEY (bot_id, day, ip_tag)
);
CREATE INDEX IF NOT EXISTS ladder_req_meta_tag ON ladder_req_meta(ip_tag, day);
CREATE TABLE IF NOT EXISTS ladder_games (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    seed_secret BLOB NOT NULL,
    config_json TEXT NOT NULL,
    seats_json TEXT NOT NULL,
    engine_digest TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    ended_at INTEGER,
    result_json TEXT,
    rated INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ladder_games_status ON ladder_games(status);
CREATE TABLE IF NOT EXISTS ladder_actions (
    game_id TEXT NOT NULL REFERENCES ladder_games(id),
    seq INTEGER NOT NULL,
    round_no INTEGER NOT NULL,
    seat INTEGER NOT NULL,
    rev INTEGER NOT NULL,
    kind TEXT NOT NULL,
    cards_json TEXT NOT NULL,
    played_json TEXT,
    auto INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER,
    at INTEGER NOT NULL,
    PRIMARY KEY (game_id, seq)
);
CREATE TABLE IF NOT EXISTS ladder_rounds (
    game_id TEXT NOT NULL REFERENCES ladder_games(id),
    round_no INTEGER NOT NULL,
    banker INTEGER NOT NULL,
    banker_declared INTEGER NOT NULL,
    trump TEXT NOT NULL,
    attacker_points INTEGER NOT NULL,
    kitty_points INTEGER NOT NULL,
    winner_team INTEGER NOT NULL,
    level_change INTEGER NOT NULL,
    PRIMARY KEY (game_id, round_no)
);
CREATE TABLE IF NOT EXISTS ladder_strikes (
    id INTEGER PRIMARY KEY,
    game_id TEXT NOT NULL REFERENCES ladder_games(id),
    bot_id TEXT NOT NULL,
    seat INTEGER NOT NULL,
    rev INTEGER NOT NULL,
    kind TEXT NOT NULL,
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ladder_strikes_game ON ladder_strikes(game_id);
CREATE INDEX IF NOT EXISTS ladder_strikes_bot ON ladder_strikes(bot_id, at);
CREATE TABLE IF NOT EXISTS ladder_fits (
    id INTEGER PRIMARY KEY,
    at INTEGER NOT NULL,
    n_rounds INTEGER NOT NULL,
    gauge TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ladder_ratings (
    fit_id INTEGER NOT NULL REFERENCES ladder_fits(id),
    bot_id TEXT NOT NULL,
    rating REAL NOT NULL,
    se REAL NOT NULL,
    rounds INTEGER NOT NULL,
    partners INTEGER NOT NULL,
    provisional INTEGER NOT NULL,
    PRIMARY KEY (fit_id, bot_id)
);
"""

# Entry i brings the database to version i + 1: SQL statements separated by
# ';', or a callable taking the connection. Every statement is idempotent, so
# a run whose version row was lost re-runs without effect.
def _migrate_v2(conn: sqlite3.Connection) -> None:
    """``req_rev``: the rev a seat submitted its action at, which during the
    live deal can be older than the rev it was logged at; a resumed table
    answers a resent request from it."""
    present = {row[1] for row in conn.execute("PRAGMA table_info(ladder_actions)")}
    if "req_rev" not in present:
        conn.execute("ALTER TABLE ladder_actions ADD COLUMN req_rev INTEGER")


def _snapshot(conn: sqlite3.Connection, fit_id: int) -> None:
    """Keep the last published fit per bot and UTC day. Fit IDs order
    publications even when two fits share a timestamp."""
    conn.execute("""
        INSERT INTO ladder_daily(bot_id, day, fit_id, at, rating, rounds, provisional)
        SELECT r.bot_id, f.at / ?, f.id, f.at, r.rating, r.rounds, r.provisional
        FROM ladder_ratings r JOIN ladder_fits f ON f.id = r.fit_id WHERE f.id = ?
        ON CONFLICT(bot_id, day) DO UPDATE SET
            fit_id = excluded.fit_id, at = excluded.at, rating = excluded.rating,
            rounds = excluded.rounds, provisional = excluded.provisional
        WHERE excluded.fit_id > ladder_daily.fit_id
    """, (DAY_SECONDS, fit_id))


def _migrate_v4(conn: sqlite3.Connection) -> None:
    # A point outlives the fit that produced it, so fit_id is not a foreign key.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ladder_daily (
            bot_id TEXT NOT NULL,
            day INTEGER NOT NULL,
            fit_id INTEGER NOT NULL,
            at INTEGER NOT NULL,
            rating REAL NOT NULL,
            rounds INTEGER NOT NULL,
            provisional INTEGER NOT NULL,
            PRIMARY KEY (bot_id, day)
        )
    """)
    for (fit_id,) in conn.execute("SELECT id FROM ladder_fits ORDER BY id"):
        _snapshot(conn, fit_id)


SCHEMA: list[str | Callable[[sqlite3.Connection], None]] = [
    # version 1
    _V1,
    # version 2: the submitted rev of each action
    _migrate_v2,
    "CREATE INDEX IF NOT EXISTS ladder_recent ON ladder_games(status, ended_at DESC, id DESC)",
    _migrate_v4,
]


def _apply(conn: sqlite3.Connection, step: str | Callable[[sqlite3.Connection], None]) -> None:
    if callable(step):
        step(conn)
        return
    for statement in filter(None, (s.strip() for s in step.split(";"))):
        conn.execute(statement)


def ladder_db_path() -> Path:
    return data_dir() / "ladder.db"


class RecordConflict(ValueError):
    """A write that would change a settled record: a finished game, a
    recorded round, or the log of an ended game. Voiding or correcting one
    is a separate, explicit step."""


class NameTaken(ValueError):
    """Another bot already holds the name, compared without case."""


@dataclass(frozen=True)
class Bot:
    id: str
    name: str
    description: str
    kind: str
    house_policy: str | None
    status: str
    want_games: int
    reg_tag: str | None
    created_at: int
    last_seen_at: int | None


@dataclass(frozen=True)
class GameRow:
    id: str
    status: str
    seed_secret: bytes
    config: dict[str, Any]
    seats: list[str]
    engine_digest: str
    created_at: int
    ended_at: int | None
    result: dict[str, Any] | None
    rated: bool


@dataclass(frozen=True)
class GameSpec:
    """What a new game row is made from."""
    game_id: str
    seed_secret: bytes
    config: dict[str, Any]
    seats: list[str]
    engine_digest: str


@dataclass(frozen=True)
class ActionRow:
    """One accepted decision. ``auto`` is 0 for a seat's own answer and
    names the reason otherwise (``table.AUTO_*``); ``played`` differs from
    ``cards`` only for a throw the engine downgraded."""
    game_id: str
    seq: int
    round_no: int
    seat: int
    rev: int
    kind: str
    cards: tuple[str, ...]
    played: tuple[str, ...] | None = None
    auto: int = 0
    latency_ms: int | None = None
    at: int = 0
    req_rev: int | None = None


@dataclass(frozen=True)
class StrikeRow:
    game_id: str
    bot_id: str
    seat: int
    rev: int
    kind: str
    at: int = 0


@dataclass(frozen=True)
class RoundRow:
    game_id: str
    round_no: int
    banker: int
    banker_declared: bool
    trump: str
    attacker_points: int
    kitty_points: int
    winner_team: int
    level_change: int


@dataclass(frozen=True)
class FitRow:
    id: int
    at: int
    n_rounds: int
    gauge: str


@dataclass(frozen=True)
class RatingRow:
    bot_id: str
    rating: float
    se: float
    rounds: int
    partners: int
    provisional: bool


def _check_hash(key_hash: str) -> None:
    if not _HASH_RE.fullmatch(key_hash):
        raise ValueError("a key hash is 64 lowercase hex characters")


def _check_tag(tag: str) -> None:
    """Refuse anything but a ``keys.ip_tag``, so a raw address can never be
    stored by mistake. The message never repeats the value."""
    if not _TAG_RE.fullmatch(tag):
        raise ValueError("an ip tag is 16 lowercase hex characters")


def _bot(row: sqlite3.Row) -> Bot:
    return Bot(id=row["id"], name=row["name"], description=row["description"], kind=row["kind"],
               house_policy=row["house_policy"], status=row["status"],
               want_games=int(row["want_games"]), reg_tag=row["reg_tag"],
               created_at=int(row["created_at"]), last_seen_at=row["last_seen_at"])


def _game(row: sqlite3.Row) -> GameRow:
    result = row["result_json"]
    return GameRow(id=row["id"], status=row["status"], seed_secret=bytes(row["seed_secret"]),
                   config=json.loads(row["config_json"]), seats=json.loads(row["seats_json"]),
                   engine_digest=row["engine_digest"], created_at=int(row["created_at"]),
                   ended_at=row["ended_at"], result=json.loads(result) if result is not None else None,
                   rated=bool(row["rated"]))


def _action(row: sqlite3.Row) -> ActionRow:
    played = row["played_json"]
    return ActionRow(game_id=row["game_id"], seq=int(row["seq"]), round_no=int(row["round_no"]),
                     seat=int(row["seat"]), rev=int(row["rev"]), kind=row["kind"],
                     cards=tuple(json.loads(row["cards_json"])),
                     played=tuple(json.loads(played)) if played is not None else None,
                     auto=int(row["auto"]), latency_ms=row["latency_ms"], at=int(row["at"]),
                     req_rev=row["req_rev"])


def _rated_games(conn: sqlite3.Connection, bot_id: str | None = None
                 ) -> Iterator[tuple[str, list[str], dict[int, list[str]]]]:
    """A forfeited seat takes no further strikes. Its last strike identifies
    the boundary even when the last action of a round triggered it."""
    games = conn.execute("""
        SELECT id, seats_json, result_json FROM ladder_games
        WHERE status = 'finished' AND rated = 1
          AND (? IS NULL OR EXISTS (SELECT 1 FROM json_each(seats_json) WHERE value = ?))
        ORDER BY id
    """, (bot_id, bot_id))
    for game in games:
        gid = game["id"]
        seats = json.loads(game["seats_json"])
        losses: dict[int, list[str]] = {}
        for seat in json.loads(game["result_json"] or "{}").get("forfeited", []):
            hit = conn.execute("""
                SELECT a.round_no FROM ladder_actions a
                JOIN ladder_rounds r ON r.game_id = a.game_id AND r.round_no = a.round_no
                WHERE a.game_id = ? AND a.seat = ? AND a.rev = (
                    SELECT max(rev) FROM ladder_strikes WHERE game_id = ? AND seat = ?
                )
            """, (gid, seat, gid, seat)).fetchone()
            if hit is None:
                raise RecordConflict("forfeit has no matching strike action and round")
            losses.setdefault(hit["round_no"], []).append(seats[seat])
        yield gid, seats, losses


def _round(row: sqlite3.Row) -> RoundRow:
    return RoundRow(game_id=row["game_id"], round_no=int(row["round_no"]), banker=int(row["banker"]),
                    banker_declared=bool(row["banker_declared"]), trump=row["trump"],
                    attacker_points=int(row["attacker_points"]), kitty_points=int(row["kitty_points"]),
                    winner_team=int(row["winner_team"]), level_change=int(row["level_change"]))


class LadderStore:
    """The ladder database. Every public method is synchronous and opens
    its own connection; ``run`` moves one onto a worker thread."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time) -> None:
        self._path = Path(path) if path is not None else None
        self._clock = clock
        self._ready = False
        self._lock = threading.Lock()

    def _now(self) -> int:
        return int(self._clock())

    @property
    def path(self) -> Path:
        return self._path if self._path is not None else ladder_db_path()

    def _connect(self) -> sqlite3.Connection:
        path = self.path
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    @staticmethod
    def _stored_version(conn: sqlite3.Connection) -> int:
        has = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'").fetchone()
        if not has:
            return 0
        row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
        return int(row["v"] or 0)

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            conn.execute("BEGIN IMMEDIATE")
            try:
                for i in range(self._stored_version(conn), len(SCHEMA)):
                    _apply(conn, SCHEMA[i])
                    conn.execute("DELETE FROM schema_version")
                    conn.execute("INSERT INTO schema_version(version) VALUES (?)", (i + 1,))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            self._ready = True

    def _open(self) -> sqlite3.Connection:
        conn = self._connect()
        try:
            self._ensure_schema(conn)
        except BaseException:
            conn.close()
            raise
        return conn

    def _write[T](self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """Run ``fn`` in one immediate transaction."""
        with closing(self._open()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                out = fn(conn)
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
            return out

    def schema_version(self) -> int:
        with closing(self._open()) as conn:
            return self._stored_version(conn)

    async def run[T](self, fn: Callable[[], T]) -> T:
        """``fn`` on a worker thread; bind arguments with a lambda or
        ``functools.partial``."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, fn)

    # ------------------------------------------------------------ bots
    def create_bot(self, *, bot_id: str, name: str, description: str, reg_tag: str, key_hash: str) -> Bot:
        """A remote bot and its first key, together or not at all."""
        _check_tag(reg_tag)
        _check_hash(key_hash)
        t = self._now()

        def write(conn: sqlite3.Connection) -> None:
            try:
                conn.execute("INSERT INTO ladder_bots(id, name, description, kind, reg_tag, created_at) "
                             "VALUES (?, ?, ?, 'remote', ?, ?)", (bot_id, name, description, reg_tag, t))
            except sqlite3.IntegrityError as exc:
                if conn.execute("SELECT 1 FROM ladder_bots WHERE name = ?", (name,)).fetchone():
                    raise NameTaken("that name is taken") from None
                raise ValueError("bot id already exists") from exc
            conn.execute("INSERT INTO ladder_keys(key_hash, bot_id, created_at) VALUES (?, ?, ?)",
                         (key_hash, bot_id, t))

        self._write(write)
        bot = self.bot(bot_id)
        assert bot is not None
        return bot

    def ensure_house_bot(self, *, bot_id: str, name: str, policy: str) -> Bot:
        """A house bot's row, created once; it has no key and no tag."""
        with closing(self._open()) as conn:
            conn.execute("INSERT OR IGNORE INTO ladder_bots(id, name, kind, house_policy, created_at) "
                         "VALUES (?, ?, 'house', ?, ?)", (bot_id, name, policy, self._now()))
        bot = self.bot(bot_id)
        assert bot is not None
        return bot

    def bot(self, bot_id: str) -> Bot | None:
        with closing(self._open()) as conn:
            row = conn.execute("SELECT * FROM ladder_bots WHERE id = ?", (bot_id,)).fetchone()
        return _bot(row) if row is not None else None

    def set_status(self, bot_id: str, status: str) -> None:
        with closing(self._open()) as conn:
            conn.execute("UPDATE ladder_bots SET status = ? WHERE id = ?", (status, bot_id))

    def set_want_games(self, bot_id: str, want_games: int) -> None:
        with closing(self._open()) as conn:
            conn.execute("UPDATE ladder_bots SET want_games = ? WHERE id = ?", (want_games, bot_id))

    def queued_bots(self) -> list[Bot]:
        """Active remote bots that asked for games, oldest first: the
        matchmaker's queue after a restart."""
        with closing(self._open()) as conn:
            rows = conn.execute("SELECT * FROM ladder_bots WHERE kind = 'remote' AND status = 'active' "
                                "AND want_games > 0 ORDER BY created_at, id").fetchall()
        return [_bot(r) for r in rows]

    def registrations_since(self, reg_tag: str, since: int) -> int:
        """Bots registered from the network ``reg_tag`` at or after ``since``."""
        _check_tag(reg_tag)
        with closing(self._open()) as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM ladder_bots WHERE reg_tag = ? AND created_at >= ?",
                               (reg_tag, since)).fetchone()
        return int(row["n"])

    def strike_count(self, bot_id: str, since: int) -> int:
        with closing(self._open()) as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM ladder_strikes WHERE bot_id = ? AND at >= ?",
                               (bot_id, since)).fetchone()
        return int(row["n"])

    # ------------------------------------------------------------ keys
    def bot_for_key_hash(self, key_hash: str) -> Bot | None:
        """The bot an unrevoked key belongs to, or None."""
        with closing(self._open()) as conn:
            row = conn.execute(
                "SELECT b.* FROM ladder_keys k JOIN ladder_bots b ON b.id = k.bot_id "
                "WHERE k.key_hash = ? AND k.revoked_at IS NULL", (key_hash,)).fetchone()
        return _bot(row) if row is not None else None

    def rotate_key(self, bot_id: str, key_hash: str) -> None:
        """Revoke every key of the bot and add the new one, in one step: no
        moment exists where the old key still works beside the new."""
        _check_hash(key_hash)
        t = self._now()

        def write(conn: sqlite3.Connection) -> None:
            if not conn.execute("SELECT 1 FROM ladder_bots WHERE id = ?", (bot_id,)).fetchone():
                raise KeyError("no such bot")
            conn.execute("UPDATE ladder_keys SET revoked_at = ? WHERE bot_id = ? AND revoked_at IS NULL",
                         (t, bot_id))
            conn.execute("INSERT INTO ladder_keys(key_hash, bot_id, created_at) VALUES (?, ?, ?)",
                         (key_hash, bot_id, t))

        self._write(write)

    def revoke_keys(self, bot_id: str) -> None:
        with closing(self._open()) as conn:
            conn.execute("UPDATE ladder_keys SET revoked_at = ? WHERE bot_id = ? AND revoked_at IS NULL",
                         (self._now(), bot_id))

    # ------------------------------------------------- request tags
    def note_request(self, bot_id: str, ip_tag: str) -> None:
        """Count one request from the network ``ip_tag`` on today's row."""
        _check_tag(ip_tag)
        t = self._now()

        def write(conn: sqlite3.Connection) -> None:
            conn.execute("INSERT INTO ladder_req_meta(bot_id, day, ip_tag, n) VALUES (?, ?, ?, 1) "
                         "ON CONFLICT(bot_id, day, ip_tag) DO UPDATE SET n = n + 1",
                         (bot_id, t // DAY_SECONDS, ip_tag))
            conn.execute("UPDATE ladder_bots SET last_seen_at = ? WHERE id = ?", (t, bot_id))

        self._write(write)

    def owner_tags(self, bot_id: str) -> frozenset[str]:
        """The networks that stand for a bot's owner: the one it registered
        from and every one it sent a request from in the kept window."""
        since = self._now() // DAY_SECONDS - REQ_META_DAYS
        with closing(self._open()) as conn:
            reg = conn.execute("SELECT reg_tag FROM ladder_bots WHERE id = ?", (bot_id,)).fetchone()
            rows = conn.execute("SELECT DISTINCT ip_tag FROM ladder_req_meta WHERE bot_id = ? AND day >= ?",
                                (bot_id, since)).fetchall()
        tags = {r["ip_tag"] for r in rows}
        if reg is not None and reg["reg_tag"] is not None:
            tags.add(reg["reg_tag"])
        return frozenset(tags)

    def owner_tag_days(self, bot_id: str) -> tuple[str | None, dict[str, int]]:
        """A bot's registration tag, and each request tag in the kept window
        with the last day it was seen: what ``owner_tags`` unions, with
        the days a live matchmaker needs to expire them on the same policy."""
        since = self._now() // DAY_SECONDS - REQ_META_DAYS
        with closing(self._open()) as conn:
            reg = conn.execute("SELECT reg_tag FROM ladder_bots WHERE id = ?", (bot_id,)).fetchone()
            rows = conn.execute("SELECT ip_tag, MAX(day) AS day FROM ladder_req_meta WHERE bot_id = ? AND day >= ? "
                                "GROUP BY ip_tag", (bot_id, since)).fetchall()
        return (reg["reg_tag"] if reg is not None else None), {r["ip_tag"]: int(r["day"]) for r in rows}

    def prune_req_meta(self) -> int:
        cutoff = self._now() // DAY_SECONDS - REQ_META_DAYS
        with closing(self._open()) as conn:
            return conn.execute("DELETE FROM ladder_req_meta WHERE day < ?", (cutoff,)).rowcount

    # ----------------------------------------------------------- games
    def create_game(self, *, game_id: str, seed_secret: bytes, config: Mapping[str, Any],
                    seats: Iterable[str], engine_digest: str) -> GameRow:
        return self._insert_game(GameSpec(game_id, seed_secret, dict(config), list(seats), engine_digest), "active")

    def create_pending_game(self, spec: GameSpec) -> GameRow:
        """A game row held ``pending`` until ``admit_game``: never resumed,
        logged or rated while pending."""
        return self._insert_game(spec, "pending")

    def _insert_game(self, spec: GameSpec, status: str) -> GameRow:
        with closing(self._open()) as conn:
            conn.execute("INSERT INTO ladder_games(id, status, seed_secret, config_json, seats_json, "
                         "engine_digest, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (spec.game_id, status, spec.seed_secret, json.dumps(spec.config, sort_keys=True),
                          json.dumps(spec.seats), spec.engine_digest, self._now()))
        game = self.game(spec.game_id)
        assert game is not None
        return game

    def game(self, game_id: str) -> GameRow | None:
        with closing(self._open()) as conn:
            row = conn.execute("SELECT * FROM ladder_games WHERE id = ?", (game_id,)).fetchone()
        return _game(row) if row is not None else None

    def recent_games(self, bot_id: str | None = None) -> list[dict[str, Any]]:
        """Public game cards. Filter before limiting, including each game
        once even when a house bot filled more than one seat."""
        with closing(self._open()) as conn:
            rows = conn.execute("""
                SELECT id, ended_at, rated, seats_json, result_json FROM ladder_games
                WHERE status = 'finished'
                  AND (? IS NULL OR EXISTS (SELECT 1 FROM json_each(seats_json) WHERE value = ?))
                ORDER BY ended_at DESC, id DESC LIMIT 20
            """, (bot_id, bot_id)).fetchall()
            games: list[dict[str, Any]] = []
            for row in rows:
                result = json.loads(row["result_json"] or "{}")
                seats = json.loads(row["seats_json"])
                games.append({"id": row["id"], "ended_at": row["ended_at"], "rated": bool(row["rated"]),
                              "winner_team": result.get("winner_team"), "rounds": result.get("rounds"),
                              "seats": seats})
            ids = {seat for game in games for seat in game["seats"]}
            names = dict(conn.execute("SELECT id, name FROM ladder_bots WHERE id IN (SELECT value FROM json_each(?))",
                                      (json.dumps(sorted(ids)),)))
        for game in games:
            game["seats"] = [{"seat": i, "bot_id": seat, "name": names.get(seat, seat)}
                             for i, seat in enumerate(game["seats"])]
        return games

    def games_with_status(self, status: str) -> list[GameRow]:
        with closing(self._open()) as conn:
            rows = conn.execute("SELECT * FROM ladder_games WHERE status = ? ORDER BY created_at, id",
                                (status,)).fetchall()
        return [_game(r) for r in rows]

    def admit_game(self, game_id: str) -> None:
        """Make a ``pending`` game ``active``; anything else raises
        ``RecordConflict`` and changes nothing."""
        def write(conn: sqlite3.Connection) -> None:
            if conn.execute("UPDATE ladder_games SET status = 'active' WHERE id = ? AND status = 'pending'",
                            (game_id,)).rowcount != 1:
                raise RecordConflict("only a pending game can be admitted")

        self._write(write)

    def void_pending(self, game_id: str | None = None, reason: str = "not_admitted") -> int:
        """Void one ``pending`` game, or every one: unrated, never resumed.
        Returns how many rows changed."""
        result = json.dumps({"refused": reason}, sort_keys=True)
        sql = "UPDATE ladder_games SET status = 'void', result_json = ?, rated = 0, ended_at = ? WHERE status = 'pending'"
        args: tuple[Any, ...] = (result, self._now())
        if game_id is not None:
            sql += " AND id = ?"
            args += (game_id,)
        with closing(self._open()) as conn:
            return conn.execute(sql, args).rowcount

    def finish_game(self, game_id: str, *, status: str, result: Mapping[str, Any] | None, rated: bool) -> None:
        """Move an ``active`` game to a terminal status. Repeating the same
        terminal facts (a resumed game finishing again) is a no-op; any
        other change to an ended game raises ``RecordConflict``."""
        if status == "active":
            raise ValueError("finish_game takes a terminal status")
        result_json = json.dumps(dict(result), sort_keys=True) if result is not None else None

        def write(conn: sqlite3.Connection) -> None:
            row = conn.execute("SELECT status, result_json, rated FROM ladder_games WHERE id = ?",
                               (game_id,)).fetchone()
            if row is None:
                raise KeyError("no such game")
            if row["status"] != "active":
                if (row["status"], row["result_json"], bool(row["rated"])) == (status, result_json, rated):
                    return
                raise RecordConflict("the game has already ended with other facts")
            conn.execute("UPDATE ladder_games SET status = ?, result_json = ?, rated = ?, ended_at = ? WHERE id = ?",
                         (status, result_json, int(rated), self._now(), game_id))

        self._write(write)

    def append_action(self, action: ActionRow, strike: StrikeRow | None = None) -> None:
        """One accepted decision, and the strike it carries, in one
        transaction, only while the game is ``active``. ``seq`` must be the
        next in the game's log, and a strike must name the action's game,
        seat and rev and the bot holding that seat; otherwise it raises and
        writes nothing."""
        def write(conn: sqlite3.Connection) -> None:
            game = conn.execute("SELECT status, seats_json FROM ladder_games WHERE id = ?",
                                (action.game_id,)).fetchone()
            if game is None:
                raise KeyError("no such game")
            if game["status"] != "active":
                raise RecordConflict("the game has ended; its log is closed")
            seats = json.loads(game["seats_json"])
            if not 0 <= action.seat < len(seats):
                raise ValueError("the action's seat is not at this table")
            if strike is not None and ((strike.game_id, strike.seat, strike.rev) != (action.game_id, action.seat,
                                                                                    action.rev)
                                       or strike.bot_id != seats[action.seat]):
                raise ValueError("the strike does not belong to this action's game, seat, rev and bot")
            last = conn.execute("SELECT MAX(seq) AS s FROM ladder_actions WHERE game_id = ?",
                                (action.game_id,)).fetchone()["s"]
            expected = 0 if last is None else int(last) + 1
            if action.seq != expected:
                raise ValueError(f"action seq {action.seq} is not the next ({expected})")
            conn.execute(
                "INSERT INTO ladder_actions(game_id, seq, round_no, seat, rev, kind, cards_json, played_json, "
                "auto, latency_ms, at, req_rev) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (action.game_id, action.seq, action.round_no, action.seat, action.rev, action.kind,
                 json.dumps(list(action.cards)),
                 json.dumps(list(action.played)) if action.played is not None else None,
                 action.auto, action.latency_ms, action.at or self._now(), action.req_rev))
            if strike is not None:
                conn.execute("INSERT INTO ladder_strikes(game_id, bot_id, seat, rev, kind, at) "
                             "VALUES (?, ?, ?, ?, ?, ?)",
                             (strike.game_id, strike.bot_id, strike.seat, strike.rev, strike.kind,
                              strike.at or self._now()))

        self._write(write)

    def actions(self, game_id: str) -> list[ActionRow]:
        with closing(self._open()) as conn:
            rows = conn.execute("SELECT * FROM ladder_actions WHERE game_id = ? ORDER BY seq",
                                (game_id,)).fetchall()
        return [_action(r) for r in rows]

    def strikes(self, game_id: str) -> list[StrikeRow]:
        with closing(self._open()) as conn:
            rows = conn.execute("SELECT * FROM ladder_strikes WHERE game_id = ? ORDER BY id",
                                (game_id,)).fetchall()
        return [StrikeRow(game_id=r["game_id"], bot_id=r["bot_id"], seat=int(r["seat"]), rev=int(r["rev"]),
                          kind=r["kind"], at=int(r["at"])) for r in rows]

    def record_round(self, row: RoundRow) -> None:
        """A finished round of an ``active`` game. Recording the same round
        again (a resumed game replaying its log) is a no-op; a round already
        recorded with other facts raises ``RecordConflict``."""
        values = (row.banker, int(row.banker_declared), row.trump, row.attacker_points, row.kitty_points,
                  row.winner_team, row.level_change)

        def write(conn: sqlite3.Connection) -> None:
            old = conn.execute("SELECT banker, banker_declared, trump, attacker_points, kitty_points, winner_team, "
                               "level_change FROM ladder_rounds WHERE game_id = ? AND round_no = ?",
                               (row.game_id, row.round_no)).fetchone()
            if old is not None:
                if tuple(old) == values:
                    return
                raise RecordConflict("the round is already recorded with other facts")
            game = conn.execute("SELECT status FROM ladder_games WHERE id = ?", (row.game_id,)).fetchone()
            if game is None:
                raise KeyError("no such game")
            if game["status"] != "active":
                raise RecordConflict("the game has ended; its rounds are closed")
            conn.execute(
                "INSERT INTO ladder_rounds(game_id, round_no, banker, banker_declared, trump, attacker_points, "
                "kitty_points, winner_team, level_change) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (row.game_id, row.round_no, *values))

        self._write(write)

    def rounds(self, game_id: str) -> list[RoundRow]:
        with closing(self._open()) as conn:
            rows = conn.execute("SELECT * FROM ladder_rounds WHERE game_id = ? ORDER BY round_no",
                                (game_id,)).fetchall()
        return [_round(r) for r in rows]

    # --------------------------------------------------------- ratings
    def rated_exposure(self, bot_id: str) -> tuple[int, int]:
        """Count shared rounds and isolated losses without loading round payloads."""
        played = 0
        partners: set[str] = set()
        with closing(self._open()) as conn:
            for gid, seats, losses in _rated_games(conn, bot_id):
                stop = min(losses, default=None)
                n = conn.execute("SELECT count(*) FROM ladder_rounds WHERE game_id = ? "
                                 "AND (? IS NULL OR round_no < ?)", (gid, stop, stop)).fetchone()[0]
                played += n + sum(bots.count(bot_id) for bots in losses.values())
                if n:
                    partners.update(seats[(i + 2) % 4] for i, seat in enumerate(seats) if seat == bot_id)
        partners.discard(bot_id)
        return played, len(partners)

    def rated_rounds(self) -> list[tuple[list[str], RoundRow]]:
        """Four seats for a played round, one for an isolated forfeit loss."""
        observations: list[tuple[list[str], RoundRow]] = []
        with closing(self._open()) as conn:
            for gid, seats, losses in _rated_games(conn):
                stop = min(losses, default=None)
                shared = conn.execute("SELECT * FROM ladder_rounds WHERE game_id = ? "
                                      "AND (? IS NULL OR round_no < ?) ORDER BY round_no", (gid, stop, stop))
                observations.extend((seats, _round(row)) for row in shared)
                for n, losers in sorted(losses.items()):
                    row = conn.execute("SELECT * FROM ladder_rounds WHERE game_id = ? AND round_no = ?",
                                       (gid, n)).fetchone()
                    observations.extend(([loser], _round(row)) for loser in losers)
        return observations

    def save_fit(self, *, n_rounds: int, gauge: str, rows: Iterable[RatingRow], keep: int) -> int:
        """A fit and its ratings in one transaction, so a reader sees all of
        it or none; only the newest ``keep`` fits are kept."""
        t = self._now()

        def write(conn: sqlite3.Connection) -> int:
            fit_id = conn.execute("INSERT INTO ladder_fits(at, n_rounds, gauge) VALUES (?, ?, ?)",
                                  (t, n_rounds, gauge)).lastrowid
            assert fit_id is not None
            conn.executemany("INSERT INTO ladder_ratings(fit_id, bot_id, rating, se, rounds, partners, provisional) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?)",
                             [(fit_id, r.bot_id, r.rating, r.se, r.rounds, r.partners, int(r.provisional))
                              for r in rows])
            _snapshot(conn, fit_id)
            old = "SELECT id FROM ladder_fits ORDER BY id DESC LIMIT -1 OFFSET ?"
            conn.execute(f"DELETE FROM ladder_ratings WHERE fit_id IN ({old})", (keep,))
            conn.execute(f"DELETE FROM ladder_fits WHERE id IN ({old})", (keep,))
            return fit_id

        return self._write(write)

    def rating_history(self, bot_id: str) -> list[dict[str, Any]]:
        """Public chart points in time order, with gaps on days without a fit."""
        with closing(self._open()) as conn:
            rows = conn.execute("SELECT at, rating, rounds, provisional FROM ladder_daily "
                                "WHERE bot_id = ? ORDER BY day", (bot_id,))
            return [{"at": r["at"], "rating": round(r["rating"], 1), "rounds": r["rounds"],
                     "provisional": bool(r["provisional"])} for r in rows]

    def latest_fit(self) -> FitRow | None:
        with closing(self._open()) as conn:
            row = conn.execute("SELECT * FROM ladder_fits ORDER BY id DESC LIMIT 1").fetchone()
        return FitRow(id=int(row["id"]), at=int(row["at"]), n_rounds=int(row["n_rounds"]),
                      gauge=row["gauge"]) if row is not None else None

    def fit_ratings(self, fit_id: int) -> list[tuple[RatingRow, Bot]]:
        """A fit's ratings with each bot's row; a rating whose bot has no
        row is left out."""
        with closing(self._open()) as conn:
            rows = conn.execute("SELECT r.rating, r.se, r.rounds, r.partners, r.provisional, b.* FROM ladder_ratings r "
                                "JOIN ladder_bots b ON b.id = r.bot_id WHERE r.fit_id = ? ORDER BY r.bot_id",
                                (fit_id,)).fetchall()
        return [(RatingRow(bot_id=r["id"], rating=float(r["rating"]), se=float(r["se"]), rounds=int(r["rounds"]),
                           partners=int(r["partners"]), provisional=bool(r["provisional"])), _bot(r))
                for r in rows]
