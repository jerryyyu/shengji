"""Private daily point-card, pair, timing and activity review on a ladder database snapshot.

Run python -m shengji.ladder.point_audit DATABASE --day YYYY-MM-DD.
The window is the UTC day of game completion. Output goes to private stdout.
Banker pins count potential conflicts with a nonbanker’s belief inputs,
not observed model decisions. The denominator includes every validated round.
A review flag is descriptive. Forced follows, skill and deal mix can all
move the rate, so the report cannot establish intent or impose sanctions.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

from ..engine.cards import points
from .activity_audit import activity
from .matchmaker import engine_digest
from .pair_audit import PairAudit
from .store import DAY_SECONDS, ActionRow, GameRow, _action, _game, _round
from .table import AUTO_HOUSE, AUTO_NONE, STRIKE_KIND
from .timing_audit import PlayClock, TimingAudit
from .watch import replay_round

# Review thresholds are deliberately explicit and provisional.
AUTO_KINDS = {**STRIKE_KIND, AUTO_HOUSE: "house"}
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


@dataclass
class BankerPins:
    rounds: int = 0
    banker_calls: int = 0
    conflict_rounds: int = 0
    missing_copies: int = 0

    def record(self, banker: int, events: list[dict[str, Any]]) -> None:
        self.rounds += 1
        # Memory pins only the final declaration. A buried twin is harmless
        # if the banker can still play every copy the declaration promised.
        call = next((e for e in reversed(events) if e["e"] == "declare"), None)
        if call is None or call["seat"] != banker:
            return
        self.banker_calls += 1
        played = Counter(c for e in events if e["e"] == "play" and e["seat"] == banker for c in e["cards"])
        missing = Counter(call["cards"]) - played
        if missing:
            self.conflict_rounds += 1
            self.missing_copies += missing.total()

    def add(self, other: BankerPins) -> None:
        self.rounds += other.rounds
        self.banker_calls += other.banker_calls
        self.conflict_rounds += other.conflict_rounds
        self.missing_copies += other.missing_copies


@dataclass
class GameSample:
    bot_ids: list[str]
    seats: list[Sample]
    winners: list[int]
    pins: BankerPins = field(default_factory=BankerPins)
    clocks: list[PlayClock] = field(default_factory=lambda: [PlayClock() for _ in range(4)])
    automatic: set[tuple[str, str]] = field(default_factory=set)


def _sample(conn: sqlite3.Connection, game: GameRow) -> GameSample | None:
    rounds = [_round(r) for r in conn.execute(
        "SELECT * FROM ladder_rounds WHERE game_id = ? ORDER BY round_no", (game.id,))]
    if not rounds or len(rounds) != (game.result or {}).get("rounds"):
        return None
    sample = GameSample(game.seats, [Sample() for _ in range(4)], [r.winner_team for r in rounds])
    deadline = game.config.get("action_deadline_s")
    deadline_ms = deadline * 1000.0 if isinstance(deadline, (int, float)) else 0.0
    for number, row in enumerate(rounds, 1):
        if row.round_no != number:
            return None
        actions = [_action(r) for r in conn.execute(
            "SELECT * FROM ladder_actions WHERE game_id = ? AND round_no = ? ORDER BY seq", (game.id, number))]
        if any(a.seat not in range(4) or (a.auto != AUTO_NONE and a.auto not in AUTO_KINDS) for a in actions):
            return None
        doc = replay_round(game, rounds, actions, number=number, names=[""] * 4)
        if doc is None or not _record_plays(sample, actions, doc["events"]):
            return None
        sample.pins.record(row.banker, doc["events"])
        for action in actions:
            sample.clocks[action.seat].record(action, deadline_ms)
            if action.auto != AUTO_NONE:
                sample.automatic.add((game.seats[action.seat], AUTO_KINDS[action.auto]))
    return sample


def _record_plays(sample: GameSample, actions: list[ActionRow], events: list[dict[str, Any]]) -> bool:
    # The replay emits tricks in play order with any downgraded throws resolved.
    plays = iter(a for a in actions if a.kind == "play")
    for event in events:
        if event["e"] != "trick":
            continue
        for play in event["plays"]:
            seat = play["seat"]
            logged = next(plays, None)
            if logged is None or logged.seat != seat:
                return False
            if logged.auto == AUTO_NONE:
                sample.seats[seat].record(play["cards"], lost=seat % 2 != event["winner"] % 2)
    return next(plays, None) is None


def _skip(game: GameRow, engine: str) -> str | None:
    if game.engine_digest != engine:
        return "other_engine"
    if not game.rated or (game.result or {}).get("forfeited"):
        return "unrated_or_forfeit"
    return None


def review(house: Sample, players: dict[str, Sample]) -> dict[str, Any]:
    """Compare loss of scoring cards versus plain cards with House Random alone."""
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


def _aggregate(policies: dict[str, str], game: GameSample, *,
               houses: dict[str, Sample], players: dict[str, Sample]) -> None:
    for bot, sample in zip(game.bot_ids, game.seats, strict=True):
        target = houses.setdefault(policies[bot], Sample()) if bot in policies else players.setdefault(bot, Sample())
        target.add(sample)
    for bot in set(game.bot_ids).intersection(players):
        players[bot].games += 1
    for policy in {policies[b] for b in game.bot_ids if b in policies}:
        houses[policy].games += 1


def _record_activity(timing: TimingAudit, automatic: dict[str, Counter[str]], *,
                     kinds: dict[str, str], game: GameSample) -> None:
    for bot, kind in game.automatic:
        automatic.setdefault(bot, Counter())[kind] += 1
    for bot, clock in zip(game.bot_ids, game.clocks, strict=True):
        if kinds[bot] == "remote":
            timing.add(bot, clock)


def report(path: Path, day: date) -> dict[str, Any]:
    start = int(datetime.combine(day, time.min, tzinfo=UTC).timestamp())
    engine = engine_digest()
    automatic: dict[str, Counter[str]] = {}
    pins = BankerPins()
    pairs = PairAudit()
    timing = TimingAudit()
    houses: dict[str, Sample] = {}
    players: dict[str, Sample] = {}
    counts: Counter[str] = Counter()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        kinds = dict(conn.execute("SELECT id, kind FROM ladder_bots"))
        policies = dict(conn.execute("SELECT id, house_policy FROM ladder_bots WHERE kind = 'house'"))
        for game in map(_game, conn.execute(
            "SELECT * FROM ladder_games WHERE status = 'finished' AND ended_at >= ? AND ended_at < ?",
            (start, start + DAY_SECONDS),
        )):
            if skip := _skip(game, engine):
                counts[skip] += 1
                continue
            if len(game.seats) != 4 or any(b not in kinds for b in game.seats):
                counts["invalid"] += 1
                continue
            validated = _sample(conn, game)
            if validated is None:
                counts["invalid"] += 1
                continue
            counts["included"] += 1
            _record_activity(timing, automatic, kinds=kinds, game=validated)
            pins.add(validated.pins)
            pairs.add(game.seats, kinds, validated.winners)
            _aggregate(policies, validated, houses=houses, players=players)
        return {"day_utc": day.isoformat(), "engine": engine, "games": dict(counts),
                "banker_pins": asdict(pins),
                "activity": activity(conn, start), "timing": timing.report(),
                "pairs": pairs.report(), "automatic_games": automatic, "baseline": "random",
                "house_excess_by_policy": {k: v.excess() for k, v in houses.items()},
                **review(houses.get("random", Sample()), players)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--day", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    print(json.dumps(report(args.database, args.day), sort_keys=True))
