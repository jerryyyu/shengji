"""What each bot has won: in all, against each opponent and beside each partner."""

import json
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from . import exposure, moderation

type Results = dict[str, dict[str, int | None]]
# how many of a bot's newest games its profile draws
FORM_GAMES = 100
# how many of its newest games with one other bot a comparison lists
MEETINGS = 10
# how many of its newest games its time per move is averaged over
TIMED_GAMES = 10
UNPLAYED: dict[str, int | None] = {"wins": 0, "losses": 0, "rounds_won": 0, "rounds_lost": 0, "last_played": None}


class Board:
    """Every bot's games and rounds won and last finished game, for the public board.
    Counted again only when a game finishes or is voided."""

    def __init__(self) -> None:
        self._read: tuple[tuple[int, int], Results] | None = None

    def read(self, conn: sqlite3.Connection) -> Results:
        conn.execute("BEGIN")      # one snapshot: the key and the games it stands for
        games = conn.execute("SELECT count(*) FROM ladder_games WHERE status = 'finished'").fetchone()[0]
        key = (int(games), moderation.generation(conn))
        read = self._read          # kept: another request may replace it before this one returns
        if read is None or read[0] != key:
            read = self._read = (key, _results(conn))
        return read[1]


def _results(conn: sqlite3.Connection) -> Results:
    """Wins and losses as ``exposure.record`` counts them, and the rounds a
    fit counts, of the games with the bot on one side. The last game is the
    last one finished, whether or not it counts."""
    out: Results = {}
    stops = {gid: stop for gid, _, stop in exposure.rated_games(conn)}
    for game in conn.execute("SELECT id, seats_json, result_json, rated, ended_at FROM ladder_games "
                             "WHERE status = 'finished' ORDER BY ended_at"):
        seats = json.loads(game["seats_json"])
        won = exposure.winner(exposure.finished_result(game) or {}) if game["rated"] else None
        rounds = _won(conn, game["id"], stops[game["id"]]) if game["id"] in stops else None
        for bot in set(seats):
            line = out.setdefault(bot, dict(UNPLAYED))
            line["last_played"] = game["ended_at"]
            teams = {seat % 2 for seat, other in enumerate(seats) if other == bot}
            if len(teams) != 1:
                continue
            [team] = teams
            add = {"wins": won == team, "losses": won == 1 - team}
            if rounds:
                add |= {"rounds_won": rounds[team], "rounds_lost": rounds[1 - team]}
            for key, n in add.items():
                line[key] = (line[key] or 0) + n
    return out


def _won(conn: sqlite3.Connection, gid: str, stop: int | None) -> tuple[int, int]:
    """The counted rounds each team won."""
    first, total = conn.execute("SELECT coalesce(sum(winner_team = 0), 0), count(*) FROM ladder_rounds "
                                "WHERE game_id = ? AND (? IS NULL OR round_no < ?)", (gid, stop, stop)).fetchone()
    return first, total - first


def _mean(pair: list[float | None]) -> float | None:
    known = [rating for rating in pair if rating is not None]
    return round(sum(known) / len(known), 1) if len(known) == len(pair) else None


@dataclass(frozen=True)
class _Game:
    """A rated game with the bot on one side: whether that side won (None
    after a forfeit), the rounds a fit counts and those the side won."""
    gid: str
    at: int
    won: bool | None
    rounds: int
    rounds_won: int
    partners: list[str]
    opponents: list[str]


def _games(conn: sqlite3.Connection, bot_id: str) -> Iterator[_Game]:
    """A game cut in its first round adds nothing. One with the bot on both
    sides is left out, as in its record."""
    results = {row["id"]: row for row in conn.execute("""
        SELECT id, result_json, ended_at FROM ladder_games WHERE status = 'finished' AND rated = 1
          AND EXISTS (SELECT 1 FROM json_each(seats_json) WHERE value = ?)
    """, (bot_id,))}
    for gid, seats, stop in exposure.rated_games(conn, bot_id):
        teams = {seat % 2 for seat, bot in enumerate(seats) if bot == bot_id}
        if gid not in results or len(teams) != 1:
            continue
        [team] = teams
        rounds = _won(conn, gid, stop)
        if any(rounds):
            victor = exposure.winner(exposure.finished_result(results[gid]) or {})
            yield _Game(gid, results[gid]["ended_at"], None if victor is None else victor == team, sum(rounds),
                        rounds[team], [bot for bot in seats[team::2] if bot != bot_id], seats[1 - team::2])


def _thinking(conn: sqlite3.Connection, bot_id: str, games: list[_Game]) -> dict[str, int] | None:
    """How long the bot takes over a card play, as the server sees it: from
    asking to the answer, the network included. A timed-out play has no time
    of its own, and a house bot has none at all."""
    total = plays = 0
    for game in games:
        spent, n = conn.execute("""
            SELECT coalesce(sum(a.latency_ms), 0), count(a.latency_ms) FROM ladder_actions a
            JOIN ladder_games g ON g.id = a.game_id
            WHERE a.game_id = ? AND a.kind = 'play' AND a.latency_ms IS NOT NULL
              AND json_extract(g.seats_json, '$[' || a.seat || ']') = ?
        """, (game.gid, bot_id)).fetchone()
        total, plays = total + spent, plays + n
    return {"mean_ms": round(total / plays), "plays": plays} if plays else None


def _meetings(games: list[_Game], bot_id: str, other: str, *, names: dict[str, str]) -> list[dict[str, Any]]:
    """The bot's newest decided games with the other on either side, newest
    first, each with the name in its partner's seat, its own when it held both."""
    both = [game for game in games if game.won is not None and other in game.opponents + game.partners]
    return [{"id": game.gid, "at": game.at, "won": game.won,
             "partner": names.get((game.partners or [bot_id])[0], bot_id)} for game in both[:-MEETINGS - 1:-1]]


def met(conn: sqlite3.Connection, bot_id: str, ratings: dict[str, float], *, versus: str | None = None) -> dict[str, Any]:
    """The other bots of the bot's rated games, most games first. A forfeited
    game adds its rounds without a win or a loss, a house bot in both opposing
    seats is one opponent, and the bot is never its own partner. ``form`` is
    its newest games won or lost, oldest first, with the mean rating
    of the two opponents as of the newest fit. ``thinking`` is its time per
    play over the newest of them. ``meetings``, only with ``versus``, is its
    newest games with that bot."""
    games = sorted(_games(conn, bot_id), key=lambda game: (game.at, game.gid))
    names = dict(conn.execute("SELECT id, name FROM ladder_bots"))

    def lines(side: Callable[[_Game], list[str]]) -> list[dict[str, Any]]:
        out: dict[str, dict[str, int]] = {}
        for game in games:
            for bot in set(side(game)):
                line = out.setdefault(bot, dict.fromkeys(("games", "wins", "losses", "rounds", "rounds_won"), 0))
                for key, n in (("games", 1), ("wins", game.won is True), ("losses", game.won is False),
                               ("rounds", game.rounds), ("rounds_won", game.rounds_won)):
                    line[key] += n
        order = sorted(out.items(), key=lambda x: (-x[1]["games"], -x[1]["rounds"], x[0]))
        return [{"id": bot, "name": names.get(bot, bot), "rating": ratings.get(bot), **line} for bot, line in order]

    form = [{"id": game.gid, "at": game.at, "won": game.won,
             "opponents_rating": _mean([ratings.get(bot) for bot in game.opponents])}
            for game in games if game.won is not None]
    meetings = {} if versus is None else {"meetings": _meetings(games, bot_id, versus, names=names)}
    return {"form": form[-FORM_GAMES:], "opponents": lines(lambda game: game.opponents),
            "partners_met": lines(lambda game: game.partners),
            "thinking": _thinking(conn, bot_id, games[-TIMED_GAMES:]), **meetings}
