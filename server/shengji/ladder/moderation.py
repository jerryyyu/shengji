"""Private operator decisions. Game logs stay available for audit."""
from __future__ import annotations

import sqlite3


class StaleFit(Exception):
    """The set of eligible games changed while this fit was running."""


def generation(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM ladder_bans").fetchone()[0])


def ban(conn: sqlite3.Connection, bot_id: str, reason: str, *, now: int) -> int:
    """Called in one write transaction. Retrying preserves the first decision."""
    prior = conn.execute("SELECT voided FROM ladder_bans WHERE bot_id = ?", (bot_id,)).fetchone()
    if prior:
        return int(prior[0])
    if not conn.execute("UPDATE ladder_bots SET status = 'banned', want_games = 0 "
                        "WHERE id = ? AND kind = 'remote'", (bot_id,)).rowcount:
        raise KeyError("no remote bot")
    conn.execute("UPDATE ladder_keys SET revoked_at = ? WHERE bot_id = ? AND revoked_at IS NULL",
                 (now, bot_id))
    # A fit is shared across opponents. Hide affected publications, including
    # daily points that outlive their source fit, until clean results replace them.
    first = conn.execute("""
        SELECT min(ended_at) FROM ladder_games
        WHERE status = 'finished' AND rated = 1
          AND EXISTS (SELECT 1 FROM json_each(seats_json) WHERE value = ?)
    """, (bot_id,)).fetchone()[0]
    count = conn.execute("""
        UPDATE ladder_games SET status = 'void', rated = 0, ended_at = coalesce(ended_at, ?)
        WHERE status != 'void' AND EXISTS (SELECT 1 FROM json_each(seats_json) WHERE value = ?)
    """, (now, bot_id)).rowcount
    conn.execute("""
        INSERT INTO ladder_bans(bot_id, at, reason, voided, affected_since, through_fit)
        SELECT ?, ?, ?, ?, ?, coalesce(max(id), 0) FROM ladder_fits
    """, (bot_id, now, reason, count, first))
    return count


def set_hidden(conn: sqlite3.Connection, bot_id: str, *, hidden: bool, now: int) -> None:
    """Keep a remote bot off the board, or list it again; nothing else changes."""
    if conn.execute("SELECT 1 FROM ladder_bots WHERE id = ? AND kind = 'remote'", (bot_id,)).fetchone() is None:
        raise KeyError("no remote bot")
    if hidden:
        conn.execute("INSERT OR IGNORE INTO ladder_hidden(bot_id, at) VALUES (?, ?)", (bot_id, now))
    else:
        conn.execute("DELETE FROM ladder_hidden WHERE bot_id = ?", (bot_id,))
