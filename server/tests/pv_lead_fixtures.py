"""Shared pv-search test fixtures: release 38's served rules, env and name, a
state-only points evaluator, the served wrapper with stub models, a seeded
heuristic self-play round and the shared fixture round's first wide follow."""
import random

import numpy as np

from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.harvest.legal import enumerate_legal
from shengji.train import policy_value_search as module
from shengji.train import pv_search_policy as pv
from test_policy_world_search import state
from test_pv_admission_rules import PRODUCTION_ENV, predict

#: release 38's four rules, as served
RELEASE38_RULES = {"admission_diversity": True, "refusal_constraints": True,
                   "tiebreak_points": True, "lead_anchor": True}
RELEASE38_ENV = {**PRODUCTION_ENV, "SHENGJI_PV_ADMISSION_DIVERSITY": "1",
                 "SHENGJI_PV_REFUSAL_CONSTRAINTS": "1", "SHENGJI_PV_TIEBREAK_POINTS": "1",
                 "SHENGJI_PV_LEAD_ANCHOR": "1"}
RELEASE38_NAME = "pv-search-491ee4bf-w64-k8-div-rc-tb-la-r7092480e-bury-hybrid-5517ddbd7457"


class PointsEvaluator:
    """Deterministic and state-only: the resolved trick's points signed for the
    root team, plus a small term in the number of cards the root seat put down."""
    backend = "numpy"
    max_batch = 128

    def score(self, leaves, seat):
        out = []
        for leaf in leaves:
            trick = leaf.last_trick
            ours = leaf.is_attacker(trick.winner) == leaf.is_attacker(seat)
            mine = next((p.cards for p in trick.plays if p.seat == seat), [])
            out.append((trick.points if ours else -trick.points) / 40.0 + 0.001 * len(mine))
        return np.asarray(out, dtype=np.float64)


def served(evaluator, worlds=8, seed=17, **rules):
    config = pv.PVSearchConfig(checkpoint_sha256="f" * 64, worlds=worlds, candidates=8,
                               cap=4000, batch_size=128, **rules)
    return pv.PVSearchBot(predict, evaluator=evaluator, version=2, config=config,
                          checkpoint="/dev/null", seed=seed)


def _fresh_round(seed):
    rnd = Game(random.Random(seed)).start_round()
    h = HeuristicBot()
    while rnd.phase == 'deal':
        seat, _, _ = rnd.deal_next()
        c = h.decide_declare(rnd, seat)
        if c:
            rnd.declare(seat, c)
    for seat in range(4):
        c = h.decide_declare(rnd, seat, final=True)
        if c:
            rnd.declare(seat, c)
    rnd.finalize_declare()
    rnd.bury(rnd.banker, h.decide_bury(rnd, rnd.banker))
    return rnd


def _strip(record):
    return {k: v for k, v in record.items() if k != "seconds"}


def follow_position():
    """The fixture round walked by the heuristic to the first FOLLOW with at
    least nine legal actions, some of them multi-card (the first trick's
    fourth seat: 18 actions)."""
    rnd = state()
    h = module.HeuristicBot()
    while True:
        rnd.play(rnd.turn, h.decide_play(rnd, rnd.turn))
        legal = enumerate_legal(rnd, rnd.turn, cap=4000)
        if not module.leading(rnd) and len(legal.actions) >= 9 \
                and any(len(a) >= 2 for a in legal.actions):
            assert rnd.trick.plays
            return rnd
