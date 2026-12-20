"""Finished online rounds per account (``users.online_rounds``), ranked and
casual, which the leaderboard's "new" label reads (``ratings.PROVISIONAL_ROUNDS``).

Each account is credited once per round key (``accounts.RoundFinish.key``):
``round_credits`` holds the keys already credited, so a round that two
writers record (a ranked round's rating and saved-game writes) counts once.
Callers hold the transaction.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable


def credit(conn: sqlite3.Connection, key: str, user_ids: Iterable[int]) -> None:
    """Credit each existing account in ``user_ids`` one round for ``key``,
    unless it already has that key."""
    for uid in sorted(user_ids):
        if conn.execute("INSERT OR IGNORE INTO round_credits(user_id, round_key) SELECT id, ? FROM users WHERE id = ?",
                        (key, uid)).rowcount:
            conn.execute("UPDATE users SET online_rounds = online_rounds + 1 WHERE id = ?", (uid,))


def migrate(conn: sqlite3.Connection, et_day: Callable[[float], int]) -> None:
    """Add the count and the credited keys. The first count is the finishes
    the stored history proves: rated rounds played out (``rating_events`` not
    abandoned), plus one round for each play day on which the account played
    none of them out. A seat link alone proves no finish, so casual rounds
    played before this migration are undercounted, never overcounted. A
    re-run never lowers a count."""
    if "online_rounds" not in {r[1] for r in conn.execute("PRAGMA table_info(users)")}:
        conn.execute("ALTER TABLE users ADD COLUMN online_rounds INTEGER NOT NULL DEFAULT 0")
    conn.execute("""CREATE TABLE IF NOT EXISTS round_credits (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        round_key TEXT NOT NULL,
        PRIMARY KEY (user_id, round_key)) WITHOUT ROWID""")
    conn.create_function("et_day", 1, et_day, deterministic=True)
    conn.execute("""
        WITH rated AS (SELECT user_id, et_day(created_at) AS day, COUNT(*) AS n
                       FROM rating_events WHERE abandoned = 0 GROUP BY user_id, day),
             proven AS (SELECT user_id, SUM(n) AS n FROM rated GROUP BY user_id
                        UNION ALL
                        SELECT d.user_id, COUNT(*) FROM play_days d
                        WHERE NOT EXISTS (SELECT 1 FROM rated r WHERE r.user_id = d.user_id AND r.day = d.day)
                        GROUP BY d.user_id)
        UPDATE users SET online_rounds = MAX(online_rounds,
            (SELECT COALESCE(SUM(n), 0) FROM proven WHERE proven.user_id = users.id))""")


def merge(conn: sqlite3.Connection, device_id: int, target_id: int) -> None:
    """Add ``device_id``'s count to ``target_id``'s, less the rounds both
    were credited for, and move its keys to ``target_id``."""
    conn.execute(
        """UPDATE users SET online_rounds = online_rounds
               + (SELECT online_rounds FROM users WHERE id = ?)
               - (SELECT COUNT(*) FROM round_credits d JOIN round_credits t ON t.round_key = d.round_key
                  WHERE d.user_id = ? AND t.user_id = ?)
           WHERE id = ?""", (device_id, device_id, target_id, target_id))
    conn.execute("UPDATE OR IGNORE round_credits SET user_id = ? WHERE user_id = ?", (target_id, device_id))
