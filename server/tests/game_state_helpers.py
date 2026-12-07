"""Shared game-state construction helpers for tests."""

import random

from shengji.ai.heuristic import HeuristicBot
from shengji.ai.smart import SmartBot
from shengji.engine.game import Game
from shengji.engine.round import Round


def state_after(seed: int, plies: int):
    """Build a fresh complete-world round after up to ``plies`` SmartBot plays.

    Each call owns its seeded RNG, bots, hands and history. Never cache the
    returned mutable round or share it across tests.
    """
    game = Game(random.Random(seed))
    rnd = game.start_round()
    bots = [SmartBot() for _ in range(4)]
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        cards = bots[seat].decide_declare(rnd, seat)
        if cards:
            rnd.declare(seat, cards)
    for seat in range(4):
        cards = bots[seat].decide_declare(rnd, seat, final=True)
        if cards:
            rnd.declare(seat, cards)
    rnd.finalize_declare()
    rnd.bury(rnd.banker, bots[rnd.banker].decide_bury(rnd, rnd.banker))
    for _ in range(plies):
        if rnd.phase != "play":
            break
        seat = rnd.turn
        rnd.play(seat, bots[seat].decide_play(rnd, seat))
    return rnd


def play_state(seed: int = 431) -> Round:
    """A fresh round at its first play: HeuristicBot declares, finalises and buries."""
    game = Game(random.Random(seed))
    rnd = game.start_round()
    policy = HeuristicBot()
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        cards = policy.decide_declare(rnd, seat)
        if cards:
            rnd.declare(seat, cards)
    for seat in range(4):
        cards = policy.decide_declare(rnd, seat, final=True)
        if cards:
            rnd.declare(seat, cards)
    rnd.finalize_declare()
    rnd.bury(rnd.banker, policy.decide_bury(rnd, rnd.banker))
    return rnd


def round_signature(rnd: Round) -> tuple[object, ...]:
    """Everything a search must leave unchanged on the round it was handed."""
    return (rnd.phase, rnd.turn, rnd.attacker_points,
            tuple(tuple(h) for h in rnd.hands), tuple(rnd.buried),
            tuple(tuple((p.seat, tuple(p.cards)) for p in t.plays)
                  for t in rnd.history),
            None if rnd.trick is None else
            tuple((p.seat, tuple(p.cards)) for p in rnd.trick.plays))
