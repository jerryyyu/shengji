"""What each seat took in a finished game, and the moments worth opening.

Read from the action log without playing it again: a trick's winner is the
seat that leads the next one, so only a round's last trick is compared."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from typing import Any

from ..engine.cards import Ordering, total_points
from ..engine.combos import decompose
from ..engine.legal import beats, uniform_suit
from .store import ActionRow, LadderStore

SEATS = 4
WIN_POINTS = 80
type Play = tuple[int, list[str]]


@dataclass(frozen=True)
class _Trick:
    round_no: int
    no: int
    winner: int
    points: int


def _winner(plays: list[Play], order: Ordering) -> int:
    """The seat whose cards take a trick, as ``Round`` resolves it."""
    winner, lead = plays[0]
    suit = uniform_suit(lead, order)
    if suit is None:
        raise ValueError("a lead of mixed suits")
    top = decompose(lead, order).top_level()
    for seat, cards in plays[1:]:
        won, level = beats(cards, lead, suit, top, order)
        if won:
            winner, top, suit = seat, level, order.eff_suit(cards[0])
    return winner


def _tricks(actions: list[ActionRow], round_no: int, order: Ordering) -> list[_Trick]:
    plays = [(a.seat, list(a.played or a.cards)) for a in actions if a.kind == "play"]
    if not plays or len(plays) % SEATS:
        raise ValueError("a finished round holds whole tricks")
    tricks = [plays[i:i + SEATS] for i in range(0, len(plays), SEATS)]
    winners = [later[0][0] for later in tricks[1:]] + [_winner(tricks[-1], order)]
    return [_Trick(round_no, no, winner, sum(total_points(cards) for _, cards in trick))
            for no, (trick, winner) in enumerate(zip(tricks, winners, strict=True), 1)]


def _summary(actions: list[ActionRow], rounds: list[dict[str, Any]], points: list[int]) -> dict[str, Any]:
    by_round: dict[int, list[ActionRow]] = {}
    for action in actions:
        by_round.setdefault(action.round_no, []).append(action)
    tricks = [trick for r in rounds for trick in _tricks(
        by_round.get(r["round"], []), r["round"],
        Ordering(None if r["trump"] == "NT" else r["trump"], r["trump_rank"]))]
    biggest = max(tricks, key=lambda trick: trick.points)
    moments: list[dict[str, Any]] = []
    gain = max(rounds, key=lambda r: r["level_change"])
    if gain["level_change"] > 0:
        moments.append({"kind": "gain", "round": gain["round"], "team": gain["winner_team"],
                        "levels": gain["level_change"]})
    if biggest.points > 0:
        moments.append({"kind": "trick", "round": biggest.round_no, "trick": biggest.no,
                        "seat": biggest.winner, "points": biggest.points})
    close = min(range(len(rounds)), key=lambda i: abs(points[i] - WIN_POINTS))
    moments.append({"kind": "close", "round": rounds[close]["round"], "team": rounds[close]["winner_team"],
                    "points": points[close]})
    return {"seats": [{"tricks": sum(t.winner == seat for t in tricks),
                       "points": sum(t.points for t in tricks if t.winner == seat)} for seat in range(SEATS)],
            "moments": moments}


class Summaries:
    """Summaries of finished games, whose logs never change. The most recent
    ones asked for are kept."""

    def __init__(self, keep: int = 64) -> None:
        self._keep = keep
        self._kept: OrderedDict[str, dict[str, Any] | None] = OrderedDict()
        self._lock = Lock()

    def read(self, store: LadderStore, game_id: str, rounds: list[dict[str, Any]]) -> dict[str, Any] | None:
        """None when the log cannot be summed up: no finished round, or a
        round this engine's rules cannot read."""
        with self._lock:
            if game_id in self._kept:
                self._kept.move_to_end(game_id)
                return self._kept[game_id]
        try:
            points = [r.attacker_points for r in store.rounds(game_id)]
            summary = _summary(store.actions(game_id), rounds, points) if rounds else None
        except (AssertionError, KeyError, ValueError):
            summary = None
        with self._lock:
            self._kept[game_id] = summary
            if len(self._kept) > self._keep:
                self._kept.popitem(last=False)
        return summary
