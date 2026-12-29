"""Round eligibility shared by public game cards, placement and rating fits."""

import json
import logging
import sqlite3
from collections.abc import Iterable
from typing import Any

from . import moderation

type Tally = dict[str, tuple[int, frozenset[str]]]
type Games = Iterable[tuple[str, list[str], int | None]]
NONE: tuple[int, frozenset[str]] = (0, frozenset())
# SQL: 1 for a game of two opponents from one network, which is never rated.
# The matchmaker writes the mark in the game's configuration before it starts.
EXHIBITION = "(CASE WHEN json_valid(config_json) THEN json_extract(config_json, '$.exhibition') END IS 1)"


def forfeit_round(conn: sqlite3.Connection, gid: str, seats: list[int]) -> int | None:
    """First excluded round, or None if a strike cannot be verified. The game
    may have ended in the middle of it, so it need not be a recorded round."""
    stop: int | None = None
    for seat in seats:
        hit = conn.execute("""
            SELECT a.round_no FROM ladder_actions a
            WHERE a.game_id = ? AND a.seat = ? AND a.rev = (
                SELECT max(rev) FROM ladder_strikes WHERE game_id = ? AND seat = ?
            )
        """, (gid, seat, gid, seat)).fetchone()
        if hit is None:
            logging.getLogger(__name__).warning("skipping game with missing forfeit strike game=%s", gid)
            return None
        stop = hit["round_no"] if stop is None else min(stop, hit["round_no"])
    return stop


def _running(conn: sqlite3.Connection) -> Games:
    """The running games, each cut at the round a seat struck out in, as it
    will be once finished. A seat is known to have struck out from its first
    move autoplayed for a forfeit (``auto`` 3, table.AUTO_FORFEIT). A house
    substitution (``auto`` 4, table.AUTO_HOUSE) excludes the entire game,
    including rounds before the substitution and mid-deal refusals. An
    exhibition never counts."""
    for g in conn.execute(f"""
        SELECT g.id, g.seats_json FROM ladder_games g
        WHERE g.status = 'active' AND NOT {EXHIBITION} AND NOT EXISTS (
            SELECT 1 FROM ladder_actions a WHERE a.game_id = g.id AND a.auto = 4
        )
    """):
        stop = conn.execute("""
            SELECT min(a.round_no)
            FROM (SELECT seat, max(rev) AS rev FROM ladder_strikes WHERE game_id = ? GROUP BY seat) s
            JOIN ladder_actions a ON a.game_id = ? AND a.seat = s.seat AND a.rev = s.rev
            WHERE EXISTS (SELECT 1 FROM ladder_actions f WHERE f.game_id = a.game_id AND f.seat = s.seat AND f.auto = 3)
        """, (g["id"], g["id"])).fetchone()[0]
        yield g["id"], json.loads(g["seats_json"]), stop


def finished_result(row: sqlite3.Row) -> dict[str, Any] | None:
    """Use the same forfeit seats for refits, placement and queue admission."""
    try:
        result = json.loads(row["result_json"] if row["result_json"] is not None else "{}")
    except (ValueError, RecursionError):
        result = None
    if isinstance(result, dict):
        seats = result.get("forfeited", [])
        if (isinstance(seats, list) and len(seats) <= 4
                and all(type(seat) is int and 0 <= seat < 4 for seat in seats)
                and len(set(seats)) == len(seats)):
            return result
    logging.getLogger(__name__).warning("skipping invalid ladder result game=%s", row["id"])
    return None


def rated_games(conn: sqlite3.Connection, bot_id: str | None = None) -> Games:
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
        stop: int | None = None
        result = finished_result(game)
        if result is None:
            continue
        if result.get("forfeited"):
            stop = forfeit_round(conn, gid, result["forfeited"])
            if stop is None:
                continue
        yield gid, seats, stop


def winner(result: dict[str, Any]) -> int | None:
    """The team that won the game. A forfeited game has none, though some
    stored results name one because play went on after the forfeit."""
    team = result.get("winner_team")
    return team if team in (0, 1) and not result.get("forfeited") else None


def record(conn: sqlite3.Connection, bot_id: str) -> dict[str, int]:
    """Rated games won and lost. A forfeited game has no winner, and a bot
    seated on both sides neither won nor lost."""
    out = {"wins": 0, "losses": 0}
    for game in conn.execute("""
        SELECT id, seats_json, result_json FROM ladder_games
        WHERE status = 'finished' AND rated = 1
          AND EXISTS (SELECT 1 FROM json_each(seats_json) WHERE value = ?)
    """, (bot_id,)):
        won = winner(finished_result(game) or {})
        teams = {seat % 2 for seat, bot in enumerate(json.loads(game["seats_json"])) if bot == bot_id}
        if won is not None and len(teams) == 1:
            out["wins" if won in teams else "losses"] += 1
    return out


def count(conn: sqlite3.Connection, gid: str, stop: int | None) -> int:
    row = conn.execute("SELECT count(*) FROM ladder_rounds WHERE game_id = ? "
                       "AND (? IS NULL OR round_no < ?)", (gid, stop, stop)).fetchone()
    return int(row[0])


def exhibited(conn: sqlite3.Connection, bot_id: str) -> bool:
    """Whether the bot has played no counted round since its last exhibition.
    A game left unrated, or cut by a forfeit in its first round, does not
    make room for another."""
    last = conn.execute(f"""
        SELECT ended_at, rowid AS row FROM ladder_games
        WHERE status = 'finished' AND {EXHIBITION}
          AND EXISTS (SELECT 1 FROM json_each(seats_json) WHERE value = ?)
        ORDER BY ended_at DESC, rowid DESC LIMIT 1
    """, (bot_id,)).fetchone()
    if last is None:
        return False
    since = {row["id"] for row in conn.execute("""
        SELECT id FROM ladder_games WHERE status = 'finished' AND rated = 1 AND (ended_at, rowid) > (?, ?)
    """, (last["ended_at"], last["row"]))}
    return not any(gid in since and count(conn, gid, stop) for gid, _, stop in rated_games(conn, bot_id))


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

    def read(self, conn: sqlite3.Connection) -> dict[str, tuple[int, int]]:
        conn.execute("BEGIN")      # one snapshot: a game is finished or running, never both or neither
        games = conn.execute("SELECT count(*) FROM ladder_games WHERE status = 'finished' AND rated = 1").fetchone()[0]
        key = (int(games), moderation.generation(conn))
        finished = self._finished
        if finished is None or finished[0] != key:
            finished = self._finished = (key, tally(conn, rated_games(conn)))
        running = tally(conn, _running(conn))
        out: dict[str, tuple[int, int]] = {}
        for bot in finished[1].keys() | running.keys():
            done, now = finished[1].get(bot, NONE), running.get(bot, NONE)
            out[bot] = done[0] + now[0], len(done[1] | now[1])
        return out
