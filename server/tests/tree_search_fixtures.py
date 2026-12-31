"""Shared fixtures of the served value-leaf tests (`test_pv_leaf_greedy_finish` and its
neighbours): deterministic evaluators and small endgame roots."""
import zlib

import numpy as np

from shengji.ai.heuristic import HeuristicBot
from test_policy_world_search import state


class HashEvaluator:
    """Deterministic and world-dependent: a small pseudo-random value per leaf
    (so near-ties are common) plus the root team's banked points."""
    backend = "numpy"
    max_batch = 128

    def __init__(self, scale=0.04):
        self.scale = scale
        self.seen = []

    def score(self, leaves, seat):
        self.seen.extend(leaves)
        out = []
        for r in leaves:
            key = repr((r.hands, len(r.history), r.attacker_points, r.phase)).encode()
            sign = 1.0 if r.is_attacker(seat) else -1.0
            out.append(zlib.crc32(key) / 2 ** 32 * self.scale + sign * r.attacker_points * 1e-3)
        return np.array(out)


def endgame(cards_each):
    """The fixture round walked by the heuristic to the lead with ``cards_each``
    cards per hand.  Trump is spades / rank 2, the banker is seat 0.
    3 cards: seat 1 leads; hands [D2 S2 D2] [DQ D8 C2] [SQ SA C2] [HQ D5 H5].
    2 cards: seat 0 leads; hands [S2 D2] [DQ C2] [SA C2] [HQ H5]."""
    rnd = state()
    h = HeuristicBot()
    while not (len(rnd.hands[0]) == cards_each and not rnd.trick.plays):
        rnd.play(rnd.turn, h.decide_play(rnd, rnd.turn))
    return rnd


def plays_of(trick):
    return [(p.seat, p.cards) for p in trick.plays]


class TeamEvaluator:
    """``f(leaf)`` for the banker's team (seats 0 and 2 in the fixture), ``-f``
    for the other: the perspective is the ``seat`` argument, as in serving."""
    backend = "numpy"
    max_batch = 128

    def __init__(self, f):
        self.f = f
        self.calls = []

    def score(self, leaves, seat):
        self.calls.append((seat, len(leaves)))
        sign = -1.0 if leaves[0].is_attacker(seat) else 1.0
        return np.array([sign * self.f(leaf) for leaf in leaves])
