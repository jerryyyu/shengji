"""Ladder actions: their schema, the legal block a seat is shown, and the
deterministic move played for a seat that does not answer in time.

Everything here is a pure function of a ``Round`` and one seat; nothing reads
a clock, a socket or a store.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any, Literal

from ..engine.cards import Ordering, make_deck, points
from ..engine.round import HAND_SIZE, KITTY_SIZE, Round
from ..harvest.legal import enumerate_legal

LEGAL_CAP = 256
CARD_CODES = frozenset(make_deck())
DECK_COUNTS = Counter(make_deck())
ActionType = Literal["declare", "pass", "bury", "play"]
DecisionType = Literal["declare", "bury", "play"]
ACTION_TYPES: tuple[ActionType, ...] = ("declare", "pass", "bury", "play")
# the most cards one action can carry: a lead of a whole hand plus the kitty
MAX_CARDS = HAND_SIZE + KITTY_SIZE
# a declaration shows one trump-rank card or a pair
MAX_DECLARE = 2


class BadAction(ValueError):
    """An action that fails the schema, before the engine sees it."""


@dataclass(frozen=True)
class Action:
    type: ActionType
    cards: tuple[str, ...] = ()


def _cards(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise BadAction("cards must be a list of card codes")
    if not 0 < len(value) <= MAX_CARDS:
        raise BadAction(f"cards must hold 1 to {MAX_CARDS} codes")
    out: list[str] = []
    for code in value:
        if not isinstance(code, str) or code not in CARD_CODES:
            raise BadAction(f"unknown card code: {code!r}")
        out.append(code)
    over = [c for c, n in Counter(out).items() if n > DECK_COUNTS[c]]
    if over:
        raise BadAction(f"more copies than the deck holds: {sorted(over)}")
    return tuple(out)


def decode(action: object) -> Action:
    """Check one submitted action's shape; the engine judges its legality.

    ``pass`` carries no cards, ``bury`` exactly the kitty's size and
    ``declare`` one or two; unknown keys are refused so a typo is not
    silently ignored.
    """
    if not isinstance(action, dict):
        raise BadAction("action must be an object")
    kind = action.get("type")
    if kind not in ACTION_TYPES:
        raise BadAction(f"type must be one of {', '.join(ACTION_TYPES)}")
    allowed = {"type"} if kind == "pass" else {"type", "cards"}
    extra = sorted(str(k) for k in action if k not in allowed)
    if extra:
        raise BadAction(f"unexpected keys: {extra}")
    if kind == "pass":
        return Action("pass")
    cards = _cards(action.get("cards"))
    if kind == "bury" and len(cards) != KITTY_SIZE:
        raise BadAction(f"bury takes exactly {KITTY_SIZE} cards")
    if kind == "declare" and len(cards) > MAX_DECLARE:
        raise BadAction("declare takes one or two cards")
    return Action(kind, cards)


def legal_block(rnd: Round, seat: int) -> dict[str, Any]:
    """The capped legal list for the seat to play: every listed action is
    legal, ``count`` is the exact total (None when too many to count) and
    ``complete`` says whether the list holds them all."""
    legal = enumerate_legal(rnd, seat, cap=LEGAL_CAP)
    return {"kind": legal.kind, "actions": legal.actions,
            "count": legal.count, "complete": legal.complete}


def _strength(ordering: Ordering, code: str) -> tuple[bool, int, str]:
    """Low to high: plain cards before trumps, then by level; the code
    breaks ties so the order is total."""
    return (ordering.is_trump(code), ordering.level(code), code)


def autoplay(rnd: Round, seat: int, decision: DecisionType) -> Action:
    """The move made for a seat whose deadline passed: pass a declaration,
    bury the lowest non-point cards first, and play the lowest listed legal
    set (fewest cards, then the lowest top card). Deterministic, so a
    replay of the action log reproduces it."""
    if decision == "declare":
        return Action("pass")
    ordering = rnd.ordering
    assert ordering is not None
    if decision == "bury":
        ranked = sorted(rnd.hands[seat], key=lambda c: (points(c) > 0, *_strength(ordering, c)))
        return Action("bury", tuple(ranked[:KITTY_SIZE]))
    actions = enumerate_legal(rnd, seat, cap=LEGAL_CAP).actions

    def low(action: list[str]) -> tuple[int, list[tuple[bool, int, str]]]:
        return (len(action), sorted((_strength(ordering, c) for c in action), reverse=True))

    return Action("play", tuple(min(actions, key=low)))
