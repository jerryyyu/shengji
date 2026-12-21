"""Round eligibility shared by public game cards, placement and rating fits."""

import logging
import sqlite3


def forfeit_round(conn: sqlite3.Connection, gid: str, seats: list[int]) -> int | None:
    """First excluded round, or None if a strike cannot be verified."""
    stop: int | None = None
    for seat in seats:
        hit = conn.execute("""
            SELECT a.round_no FROM ladder_actions a
            JOIN ladder_rounds r ON r.game_id = a.game_id AND r.round_no = a.round_no
            WHERE a.game_id = ? AND a.seat = ? AND a.rev = (
                SELECT max(rev) FROM ladder_strikes WHERE game_id = ? AND seat = ?
            )
        """, (gid, seat, gid, seat)).fetchone()
        if hit is None:
            logging.getLogger(__name__).warning("skipping game with missing forfeit strike game=%s", gid)
            return None
        stop = hit["round_no"] if stop is None else min(stop, hit["round_no"])
    return stop


def count(conn: sqlite3.Connection, gid: str, stop: int | None) -> int:
    row = conn.execute("SELECT count(*) FROM ladder_rounds WHERE game_id = ? "
                       "AND (? IS NULL OR round_no < ?)", (gid, stop, stop)).fetchone()
    return int(row[0])
