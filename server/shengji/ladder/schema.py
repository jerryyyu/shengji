"""Ordered ladder migrations and the daily snapshot shared by backfill and publication."""

import sqlite3
from collections.abc import Callable
from typing import Any

DAY_SECONDS = 86400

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


def snapshot(conn: sqlite3.Connection, fit_id: int) -> None:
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


def daily(conn: sqlite3.Connection, bot_id: str) -> list[dict[str, Any]]:
    """Public chart points in time order, with gaps on days without a fit."""
    rows = conn.execute("SELECT at, rating, rounds, provisional FROM ladder_daily "
                        "WHERE bot_id = ? AND NOT EXISTS (SELECT 1 FROM ladder_bans "
                        "WHERE ladder_daily.at >= affected_since AND fit_id <= through_fit) "
                        "ORDER BY day", (bot_id,))
    return [{"at": r["at"], "rating": round(r["rating"], 1), "rounds": r["rounds"],
             "provisional": bool(r["provisional"])} for r in rows]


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
        snapshot(conn, fit_id)


SCHEMA: list[str | Callable[[sqlite3.Connection], None]] = [
    # version 1
    _V1,
    # version 2: the submitted rev of each action
    _migrate_v2,
    "CREATE INDEX IF NOT EXISTS ladder_recent ON ladder_games(status, ended_at DESC, id DESC)",
    _migrate_v4,
    """CREATE TABLE IF NOT EXISTS ladder_controls (
        id INTEGER PRIMARY KEY, changed_at INTEGER NOT NULL,
        paused INTEGER NOT NULL CHECK(paused IN (0, 1)))""",
    """CREATE TABLE IF NOT EXISTS ladder_bans (
        bot_id TEXT PRIMARY KEY REFERENCES ladder_bots(id), at INTEGER NOT NULL,
        reason TEXT NOT NULL, voided INTEGER NOT NULL, affected_since INTEGER,
        through_fit INTEGER NOT NULL)""",
    "CREATE TABLE IF NOT EXISTS ladder_hidden (bot_id TEXT PRIMARY KEY REFERENCES ladder_bots(id), at INTEGER NOT NULL)",
    """CREATE TABLE IF NOT EXISTS ladder_replays (
        game_id TEXT NOT NULL REFERENCES ladder_games(id), round_no INTEGER NOT NULL,
        banker INTEGER NOT NULL, winner_team INTEGER NOT NULL, level_change INTEGER NOT NULL,
        PRIMARY KEY (game_id, round_no))""",
]


def apply_step(conn: sqlite3.Connection, step: str | Callable[[sqlite3.Connection], None]) -> None:
    if callable(step):
        step(conn)
        return
    for statement in filter(None, (s.strip() for s in step.split(";"))):
        conn.execute(statement)
