from pathlib import Path
import random
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import price_ufmr as price


ACTIONS = [("H2", "S3", "S4"), price.PLAYED, ("H2", "S3", "S5"),
           ("H2", "S3", "S6"), ("H2", "S3", "S7"), ("H2", "S3", "S8"),
           ("H2", "S3", "S9"), ("H2", "S3", "S10"),
           *price.OMITTED.values()]
MODEL_IDS = {"value": "same-model", "prior": "same-model", "belief": "same-belief"}
SEED_A = 13


def fixture_ballots():
    indices = {"served": tuple(range(8)), "ruff": (*range(7), 8), "rank_ruff": (*range(7), 9)}
    return {name: price.Ballot(picks, tuple(price.card_key(ACTIONS[i]) for i in picks))
            for name, picks in indices.items()}


class StubConsumer:
    def __init__(self, fault=None):
        self.sampler = SimpleNamespace(rng=random.Random(99))
        self.fault = fault
        self.world_seeds = []
        self.admissions = []
        self.priced = []

    def _worlds(self, root, seat, check_budget):
        seed = self.sampler.rng.getrandbits(63)
        self.world_seeds.append(seed)
        self._last_sampling = {
            "belief_seed": seed, "belief_snapshot": "recorded-public-root",
            "sample_attempts": 64, "belief_proposed": 64,
            **{key: 0 for key in price.DRAW_COUNTS[2:]},
        }
        return [(seed, index) for index in range(price.WORLDS)], 64

    def _admission(self, root, seat, actions, preferences, anchor, worlds, check_budget):
        self.admissions.append((anchor, list(worlds)))
        return list(range(8))

    def _value_means(self, root, seat, actions, worlds, check_budget):
        self.priced.append((list(actions), list(worlds)))
        indices = [ACTIONS.index(action) for action in actions]
        return [float(i) / 4 if i >= 8 else -float(i != 1) for i in indices], 4

    def decide_play(self, root, seat):
        worlds, _ = self._worlds(root, seat, None)
        if self.fault == "short":
            worlds.pop()
        if self.fault == "extra_draw":
            self._worlds(root, seat, None)
        chosen = self._admission(root, seat, ACTIONS, None, 0, worlds, None)
        if self.fault == "reordered":
            worlds.reverse()
        values, _ = self._value_means(root, seat, [ACTIONS[i] for i in chosen], worlds, None)
        winner = chosen[values.index(max(values))]
        self.last_decision_record = {
            "schema": price.RECORD_SCHEMA, "work_complete": True, "policy": "served",
            "model_ids": MODEL_IDS, "value_evaluations": 512, "worlds": len(worlds),
            "world_draws_by_stage": {"base": 1, "lead_confirm": 0, "adaptive_worlds": 0},
            "leaf_greedy_finish_applied": True, "leaf_greedy_deadline_fired": False,
            "leaf_greedy_uncached_leaves": 0, "exact_lead_status": "ineligible",
            "admitted_indices": chosen, "admitted": [ACTIONS[i] for i in chosen],
            "selected_index": winner, "value_means": values,
            **{key: 0 for key in price.NO_FALLBACK}, **self._last_sampling,
        }
        if self.fault == "other_policy":
            self.last_decision_record["policy"] = "different"
        if self.fault == "model":
            self.last_decision_record["model_ids"] = {"value": "different"}
        if self.fault == "cut":
            self.last_decision_record["leaf_greedy_deadline_fired"] = True
        if self.fault == "nonfinite":
            values[-1] = float("nan")
        if self.fault == "fallback":
            self.last_decision_record["belief_fallback"] = 1
        return ACTIONS[winner]


def test_two_seeds_share_worlds_and_keep_anchor_width_and_comparator():
    bot = StubConsumer()
    root = object()
    ballots = fixture_ballots()
    bot.decide_play(root, price.SEAT)
    logged = dict(bot.last_decision_record, belief_seed=SEED_A)
    bot.world_seeds.clear()
    bot.admissions.clear()
    bot.priced.clear()

    old_rng = bot.sampler.rng
    first = price._price_seed(root, bot, "served", MODEL_IDS, ballots, SEED_A, logged=logged)
    fresh = price._price_seed(root, bot, "served", MODEL_IDS, ballots, price.FRESH_PROPOSAL_SEED)
    assert bot.sampler.rng is old_rng
    assert bot.world_seeds == [SEED_A, price.FRESH_PROPOSAL_SEED]
    assert bot.admissions == [
        (0, [(seed, index) for index in range(64)])
        for seed in bot.world_seeds for _ in range(3)
    ]
    assert [tuple(price.card_key(action) for action in actions) for actions, _ in bot.priced] == [
        ballot.cards for _ in bot.world_seeds for ballot in ballots.values()
    ]
    for result in (first, fresh):
        assert result["ballots"]["served"]["selected"] == price.PLAYED
        assert result["ballots"]["ruff"]["delta_vs_played"] == 2.0
        assert result["ballots"]["rank_ruff"]["delta_vs_played"] == 2.25


@pytest.mark.parametrize(("fault", "message"), [
    ("short", "single shared world batch"),
    ("extra_draw", "secondary world draw"),
    ("reordered", "fixed ballot and shared worlds"),
    ("other_policy", "pricing policy"),
    ("model", "model identity"),
    ("cut", "complete R55 greedy"),
    ("nonfinite", "finite price"),
    ("fallback", "no draw fallbacks"),
])
def test_invalid_pricing_refuses(fault, message):
    bot = StubConsumer(fault)
    with pytest.raises(ValueError, match=message):
        price._price_seed(object(), bot, "served", MODEL_IDS, fixture_ballots(), SEED_A)
