"""Small independent declaration samples expressed as post-bury banker features."""

import random

import numpy as np

from shengji.ai.belief_numpy import decision_inputs
from shengji.engine.round import Round
from shengji.train.value_declare import PASS, decision_rng, declare_outcome_position, declare_world_sampler

from .distill_student import ballot_features

WORLD_COUNTS = (4, 8)
FEATURE_SEED = 0x52543555


def _public_round(view):
    rnd = Round(view["trump_rank"], view["banker"], random.Random(FEATURE_SEED))
    seat = view["seat"]
    rnd.hands = [[None] * count for count in view["hand_sizes"]]
    rnd.hands[seat] = list(view["hand"])
    rnd.declaration = view["declaration"]
    rnd.declarations = list(view["declarations"])
    rnd.passed = set(view["passed"])
    return rnd


def ballot_with_worlds(trunk, view, candidates, *, worlds, before_world=None):
    """Use only the actor snapshot to generate shared worlds for every candidate."""
    if worlds not in WORLD_COUNTS:
        raise ValueError("few-world declaration expects K=4 or K=8")
    actor_features = ballot_features(trunk, view, candidates)
    rnd = _public_round(view)
    seat = view["seat"]
    rng = decision_rng(FEATURE_SEED, rnd, seat)
    draw = declare_world_sampler(rnd, seat)
    options = [None if row["cards"] == PASS else row["cards"].split() for row in candidates]
    banker_inputs = []
    for _ in range(worlds):
        if before_world is not None:
            before_world()
        hands, kitty = draw(rng)
        for option in options:
            position = declare_outcome_position(rnd, seat, hands, kitty, option, first_trick=False)
            banker_inputs.append(decision_inputs(position, position.banker))
    if before_world is not None:
        before_world()
    q, g = trunk.first_lead_card_states(banker_inputs)
    summary = np.concatenate((g, q.mean(axis=1)), axis=1)
    pooled = summary.reshape(worlds, len(options), -1).mean(axis=0)
    return np.asarray(np.concatenate((actor_features, pooled), axis=1), dtype=np.float32)
