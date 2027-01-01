"""The greedy-finish helpers of `train.pv_tree_search` that serving keeps.

`depth_override` (the paired gate `pv_reroot` applies) is tested here; the
fixtures below (`HashEvaluator`, `TeamEvaluator`, `endgame`, `plays_of`) are
shared with the served value-leaf tests (`test_pv_leaf_greedy_finish` and its
neighbours).
"""
import math
import zlib

import numpy as np
import pytest

from shengji.ai.heuristic import HeuristicBot
from shengji.train import pv_tree_search as tree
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


def test_depth_override_counts_depth_evidence_only():
    d = np.array([[0.0, 0.2], [0.0, 0.25], [0.0, 0.15]])
    y = d[:, 1] - d[:, 0]
    out = tree.depth_override(d, 1, 0, 1.0)
    assert out["delta"] == pytest.approx(y.mean())
    assert out["se"] == pytest.approx(y.std(ddof=1) / math.sqrt(3))
    assert out["z"] == pytest.approx(out["delta"] / out["se"]) and out["override"] is True
    assert tree.depth_override(d, 1, 0, 100.0)["override"] is False       # z below zmin
    # the boundary is inclusive: z >= zmin
    assert tree.depth_override(d, 1, 0, out["z"])["override"] is True
    # depth against the rival never overrides, whatever zmin
    for zmin in (0.0, 1.0):
        back = tree.depth_override(d, 0, 1, zmin)
        assert back["delta"] < 0 and back["z"] < 0 and back["override"] is False
    # |V| = 1: the sd is undefined, no override even at zmin 0
    for zmin in (0.0, 1.0):
        one = tree.depth_override(d[:1], 1, 0, zmin)
        assert one["se"] == math.inf and one["z"] == 0.0 and one["override"] is False
        assert one["delta"] == pytest.approx(0.2)
    # the same positive difference in every world: sd 0, z infinite, override
    const = tree.depth_override([[0.0, 0.125], [0.0, 0.125], [0.0, 0.125]], 1, 0, 2.0)
    assert const["se"] == 0.0 and const["z"] == math.inf and const["override"] is True
    # no difference at all: nothing to justify an override, even at zmin 0
    none = tree.depth_override([[0.3, 0.3], [0.1, 0.1]], 1, 0, 0.0)
    assert none["delta"] == 0.0 and none["z"] == 0.0 and none["override"] is False
    # zmin = 0: any positive depth mean over >= 2 worlds
    weak = tree.depth_override([[0.0, 2.1], [0.0, -1.9]], 1, 0, 0.0)
    assert weak["delta"] == pytest.approx(0.1) and 0 < weak["z"] < 1 and weak["override"] is True
    assert tree.depth_override([[0.0, 2.1], [0.0, -1.9]], 1, 0, 1.0)["override"] is False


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
