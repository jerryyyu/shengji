"""The engine-derived part of one seat's table frame.

``round_core`` reads only a ``Game`` and its current ``Round``: the seat's own
hand, the public round state and the scored result. A server room adds its
players, clocks, ratings and joiners around it (``server.state_for``); any
other table, with its own fields, can reuse it unchanged, so what a seat may
see of the engine is decided in one place.

Cards leave in whatever form the caller's ``CardForm`` gives: card ids for a
room, whose clients refer to cards by handle, or the plain engine codes.
"""
from __future__ import annotations

from typing import Any, Protocol

from ..engine import combos
from ..engine.cards import Ordering
from ..engine.declare_fast import declare_options
from ..engine.game import Game
from ..engine.round import KITTY_SIZE, Round, Trick


class CardForm(Protocol):
    """How the seat's own cards appear in the frame."""

    def hand(self, codes: list[str]) -> list[Any]:
        """The seat's whole hand, in display order."""
        ...

    def option(self, codes: list[str]) -> list[Any]:
        """One declaration the seat may make, drawn from its hand."""
        ...


class PlainCards:
    """Engine codes, unchanged."""

    def hand(self, codes: list[str]) -> list[Any]:
        return list(codes)

    def option(self, codes: list[str]) -> list[Any]:
        return list(codes)


PLAIN = PlainCards()


def play_shape(cards: list[str], ordering: Ordering | None) -> str:
    """What the play is, decided by the engine: "single" | "pair" |
    "tractor" | "throw".

    A client cannot decide it from the cards alone: two pairs are a tractor
    only when consecutive in one effective suit, and consecutiveness depends
    on the trump ordering, where trump-rank cards and jokers sit outside their
    printed ranks.
    """
    if len(cards) == 1:
        return "single"
    # no cards, no trump order yet, or more than one effective suit: a throw
    if not cards or ordering is None or len({ordering.eff_suit(c) for c in cards}) > 1:
        return "throw"
    dec = combos.decompose(list(cards), ordering)
    # more than one component (e.g. 55 + 99) is not a run
    comp = dec.components[0] if len(dec.components) == 1 else None
    if comp is not None and comp.pair_len == 1 and comp.size == 2:
        return "pair"
    if comp is not None and comp.pair_len >= 2:
        return "tractor"
    return "throw"


def trick_json(t: Trick | None, ordering: Ordering | None = None) -> dict[str, Any] | None:
    if t is None:
        return None
    d: dict[str, Any] = {
        "leader": t.leader,
        "plays": [{"seat": p.seat, "cards": p.cards,
                   "shape": play_shape(p.cards, ordering)}
                  for p in t.plays]}
    if t.winner is not None:
        d["winner"] = t.winner
        d["points"] = t.points
    return d


def round_core(game: Game, rnd: Round, seat: int, *,
               card: CardForm = PLAIN) -> dict[str, Any]:
    """The engine fields of ``seat``'s frame, in frame order.

    The hand is built before the declaration options, so a ``CardForm`` that
    hands out ids sees the hand first.
    """
    phase = rnd.phase if not game.game_over else "game_over"
    hand = card.hand(rnd.sorted_hand(seat))
    trump = None
    if rnd.ordering is not None:
        trump = {"suit": "NT" if rnd.trump_is_nt else rnd.trump_suit,
                 "rank": rnd.trump_rank,
                 "declarer": rnd.declaration["seat"] if rnd.declaration else None}
    result = game.result
    return {
        "phase": phase,
        "hand": hand,
        "levels": list(game.levels),
        "games_won": list(game.games_won),
        "banker": rnd.banker,
        "trump": trump,
        "turn": rnd.turn,
        "declare_options": [card.option(opt) for opt in declare_options(rnd, seat)],
        "passed": sorted(rnd.passed),
        "current_declaration": (
            {"seat": rnd.declaration["seat"], "cards": rnd.declaration["cards"]}
            if rnd.declaration else None),
        "trick": trick_json(rnd.trick, rnd.ordering),
        "last_trick": trick_json(rnd.last_trick, rnd.ordering),
        # tricks resolved this round: two tricks can look alike in
        # last_trick, and a reconnect skips some
        "tricks_done": len(rnd.history),
        "attacker_points": rnd.attacker_points,
        "kitty_count": KITTY_SIZE,
        "round_result": ({
            "attacker_points": result.attacker_points,
            "kitty_points": result.kitty_points,
            "kitty_cards": result.kitty_cards,
            "winner_team": result.winner_team,
            "level_change": result.level_change,
            "next_banker": result.next_banker,
            "new_levels": list(result.new_levels),
            "game_over": result.game_over,
            "games_won": list(result.games_won),
            "point_scored": result.point_scored,
        } if result else None),
        "message": rnd.message,
        "notice": rnd.notice,
    }
