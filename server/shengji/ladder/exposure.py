"""Round eligibility shared by public game cards, placement and rating fits."""

import json
import logging
import sqlite3
from collections.abc import Callable, Iterable

from . import moderation

type Tally = dict[str, tuple[int, frozenset[str]]]
type Games = Iterable[tuple[str, list[str], int | None]]
NONE: tuple[int, frozenset[str]] = (0, frozenset())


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


def tally(conn: sqlite3.Connection, games: Games) -> Tally:
    """Each bot's rounds and partners over ``games``. A bot seated twice
    counts a round once, as a fit does, and is not its own partner."""
    out: Tally = {}
    for gid, seats, stop in games:
        n = count(conn, gid, stop)
        for bot in set(seats) if n else ():
            rounds, partners = out.get(bot, NONE)
            mates = {seats[(i + 2) % 4] for i, seat in enumerate(seats) if seat == bot}
            out[bot] = rounds + n, partners | (mates - {bot})
    return out


class Live:
    """Every bot's eligible rounds and distinct partners, the rounds of
    running games included. The finished games are counted again only when one
    finishes or is voided, so a public read stays cheap."""

    def __init__(self) -> None:
        # (finished rated games, moderation generation) and what they add up to
        self._finished: tuple[tuple[int, int], Tally] | None = None

    def read(self, conn: sqlite3.Connection, rated: Callable[[sqlite3.Connection], Games]) -> dict[str, tuple[int, int]]:
        conn.execute("BEGIN")      # one snapshot: a game is finished or running, never both or neither
        games = conn.execute("SELECT count(*) FROM ladder_games WHERE status = 'finished' AND rated = 1").fetchone()[0]
        key = (int(games), moderation.generation(conn))
        finished = self._finished
        if finished is None or finished[0] != key:
            finished = self._finished = (key, tally(conn, rated(conn)))
        active = conn.execute("SELECT id, seats_json FROM ladder_games WHERE status = 'active'").fetchall()
        running = tally(conn, ((g["id"], json.loads(g["seats_json"]), None) for g in active))
        out: dict[str, tuple[int, int]] = {}
        for bot in finished[1].keys() | running.keys():
            done, now = finished[1].get(bot, NONE), running.get(bot, NONE)
            out[bot] = done[0] + now[0], len(done[1] | now[1])
        return out
