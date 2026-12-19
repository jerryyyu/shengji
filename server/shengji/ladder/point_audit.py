"""Private daily point-card, pair and activity review on a ladder database snapshot.

Run python -m shengji.ladder.point_audit DATABASE --day YYYY-MM-DD.
The window is the UTC day of game completion. Output goes to private stdout.
A review flag is descriptive. Forced follows, skill and deal mix can all
move the rate, so the report cannot establish intent or impose sanctions.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

from ..engine.cards import points
from .activity_audit import activity
from .matchmaker import engine_digest
from .pair_audit import PairAudit
from .store import DAY_SECONDS, GameRow, _action, _game, _round
from .table import AUTO_NONE
from .watch import replay_round

# Review thresholds are deliberately explicit and provisional.
MIN_GAMES = 5
MIN_CARDS = 50
EXCESS = 0.20


@dataclass
class Sample:
    games: int = 0
    scoring: int = 0
    lost_scoring: int = 0
    plain: int = 0
    lost_plain: int = 0

    def record(self, cards: list[str], *, lost: bool) -> None:
        scoring = sum(points(card) > 0 for card in cards)
        plain = len(cards) - scoring
        self.scoring += scoring
        self.plain += plain
        if lost:
            self.lost_scoring += scoring
            self.lost_plain += plain

    def add(self, other: Sample) -> None:
        self.scoring += other.scoring
        self.lost_scoring += other.lost_scoring
        self.plain += other.plain
        self.lost_plain += other.lost_plain

    def excess(self) -> float | None:
        if self.games < MIN_GAMES or min(self.scoring, self.plain) < MIN_CARDS:
            return None
        return self.lost_scoring / self.scoring - self.lost_plain / self.plain


def _sample(conn: sqlite3.Connection, game: GameRow) -> tuple[list[Sample], list[int]] | None:
    rounds = [_round(r) for r in conn.execute(
        "SELECT * FROM ladder_rounds WHERE game_id = ? ORDER BY round_no", (game.id,))]
    if not rounds or len(rounds) != (game.result or {}).get("rounds"):
        return None
    seats = [Sample() for _ in range(4)]
    for number, row in enumerate(rounds, 1):
        if row.round_no != number:
            return None
        actions = [_action(r) for r in conn.execute(
            "SELECT * FROM ladder_actions WHERE game_id = ? AND round_no = ? ORDER BY seq", (game.id, number))]
        doc = replay_round(game, rounds, actions, number=number, names=[""] * 4)
        if doc is None:
            return None
        for event in doc["events"]:
            if event["e"] != "trick":
                continue
            for play in event["plays"]:
                seat = play["seat"]
                seats[seat].record(play["cards"], lost=seat % 2 != event["winner"] % 2)
    return seats, [row.winner_team for row in rounds]


def _skip(conn: sqlite3.Connection, game: GameRow, engine: str) -> str | None:
    if game.engine_digest != engine:
        return "other_engine"
    if not game.rated or (game.result or {}).get("forfeited"):
        return "unrated_or_forfeit"
    if conn.execute("SELECT 1 FROM ladder_actions WHERE game_id = ? AND auto != ? LIMIT 1",
                    (game.id, AUTO_NONE)).fetchone():
        return "automatic"
    return None


def review(house: Sample, players: dict[str, Sample]) -> dict[str, Any]:
    """Compare loss of scoring cards versus plain cards with the house difference."""
    baseline = house.excess()
    flags = []
    eligible = 0
    for bot_id, sample in sorted(players.items()):
        excess = sample.excess()
        if excess is None or baseline is None:
            continue
        eligible += 1
        if round(excess - baseline, 12) >= EXCESS:
            flags.append({"bot_id": bot_id, **asdict(sample), "above_house": round(excess - baseline, 4)})
    return {"house": asdict(house), "house_excess": baseline, "bots": len(players), "compared": eligible,
            "review_only": flags, "min_games": MIN_GAMES, "min_cards_per_group": MIN_CARDS, "threshold": EXCESS}


def _aggregate(seats: list[str], kinds: dict[str, str], samples: list[Sample], *,
               house: Sample, players: dict[str, Sample]) -> None:
    for bot, sample in zip(seats, samples, strict=True):
        target = house if kinds[bot] == "house" else players.setdefault(bot, Sample())
        target.add(sample)
    for bot in set(seats).intersection(players):
        players[bot].games += 1
    house.games += int(any(kinds[b] == "house" for b in seats))


def report(path: Path, day: date) -> dict[str, Any]:
    start = int(datetime.combine(day, time.min, tzinfo=UTC).timestamp())
    engine = engine_digest()
    pairs = PairAudit()
    house = Sample()
    players: dict[str, Sample] = {}
    counts: Counter[str] = Counter()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        kinds = dict(conn.execute("SELECT id, kind FROM ladder_bots"))
        for row in conn.execute(
            "SELECT * FROM ladder_games WHERE status = 'finished' AND ended_at >= ? AND ended_at < ?",
            (start, start + DAY_SECONDS),
        ):
            game = _game(row)
            skip = _skip(conn, game, engine)
            if skip:
                counts[skip] += 1
                continue
            if len(game.seats) != 4 or any(b not in kinds for b in game.seats):
                counts["invalid"] += 1
                continue
            validated = _sample(conn, game)
            if validated is None:
                counts["invalid"] += 1
                continue
            samples, winners = validated
            pairs.add(game.seats, kinds, winners)
            counts["included"] += 1
            _aggregate(game.seats, kinds, samples, house=house, players=players)
        return {"day_utc": day.isoformat(), "engine": engine, "games": dict(counts),
                "activity": activity(conn, start), "pairs": pairs.report(), **review(house, players)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--day", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    print(json.dumps(report(args.database, args.day), sort_keys=True))
