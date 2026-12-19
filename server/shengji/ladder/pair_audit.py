"""Private review of repeated opponents and partners in validated games.

Both opponents get exposure to each loss. Shares therefore describe each
opponent separately and do not form a distribution. Matchmaking, strength
and a small player pool can explain a flag without deliberate coordination.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from itertools import combinations
from typing import Any

MIN_GAMES = 5
MIN_ROUNDS = 20
MIN_WIN_PERCENT = 75
LOSS_SHARE_PERCENT = 60
LIFT_PP = 20


@dataclass
class Record:
    games: int = 0
    rounds: int = 0
    wins: int = 0

    def add(self, rounds: int, wins: int) -> None:
        self.games += 1
        self.rounds += rounds
        self.wins += wins

    def enough(self) -> bool:
        return self.games >= MIN_GAMES and self.rounds >= MIN_ROUNDS

    def apart(self, joint: Record) -> Record:
        return Record(self.games - joint.games, self.rounds - joint.rounds, self.wins - joint.wins)


class PairAudit:
    def __init__(self) -> None:
        self.total: dict[str, Record] = defaultdict(Record)
        self.against: dict[tuple[str, str], Record] = defaultdict(Record)
        self.together: dict[tuple[str, str], Record] = defaultdict(Record)
        self.ambiguous = 0

    def add(self, seats: list[str], kinds: dict[str, str], winners: list[int]) -> None:
        remote = [(i % 2, bot) for i, bot in enumerate(seats) if kinds[bot] != "house"]
        if len({bot for _, bot in remote}) != len(remote):
            self.ambiguous += 1
            return
        n = len(winners)
        wins = [winners.count(0), winners.count(1)]
        for side, bot in remote:
            self.total[bot].add(n, wins[side])
        for (side, a), (other, b) in combinations(remote, 2):
            if side == other:
                self.together[min(a, b), max(a, b)].add(n, wins[side])
            else:
                self.against[a, b].add(n, wins[other])
                self.against[b, a].add(n, wins[side])

    def report(self) -> dict[str, Any]:
        farming = []
        partners = []
        for (bot, opponent), losses in sorted(self.against.items()):
            total = self.total[bot]
            all_losses = total.rounds - total.wins
            if (losses.enough() and losses.wins * 100 >= MIN_WIN_PERCENT * losses.rounds
                    and losses.wins * 100 >= LOSS_SHARE_PERCENT * all_losses):
                farming.append({"bot": bot, "opponent": opponent, "games": losses.games,
                                "rounds": losses.rounds, "losses": losses.wins, "all_losses": all_losses})
        for (a, b), joint in sorted(self.together.items()):
            if not joint.enough() or joint.wins * 100 < MIN_WIN_PERCENT * joint.rounds:
                continue
            apart = [self.total[bot].apart(joint) for bot in (a, b)]
            if all(r.enough() and 100 * (joint.wins * r.rounds - r.wins * joint.rounds)
                   >= LIFT_PP * joint.rounds * r.rounds for r in apart):
                partners.append({"bots": [a, b], "joint": asdict(joint), "apart": [asdict(r) for r in apart]})
        return {"min_games": MIN_GAMES, "min_rounds": MIN_ROUNDS, "min_win_percent": MIN_WIN_PERCENT,
                "loss_share_percent": LOSS_SHARE_PERCENT, "lift_pp": LIFT_PP, "ambiguous_games": self.ambiguous,
                "opponent_directions": len(self.against), "partnerships": len(self.together),
                "farming_review_only": farming, "partners_review_only": partners}
