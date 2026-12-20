"""The OPTIONAL admission rule of the pv-search bot (#676 A):
``admission_diversity``.

Torch-free: a stub predictor (fixed log-odds) and a stub evaluator (zeros) on
the real fixture round, the real legal enumeration and the real engine.

Witnesses: with the rule OFF the admitted indices are exactly the ranked
prefix and the record carries no rule keys; the production registry name
derived from the fly.toml env is unchanged when off and distinct when on; the
env recipe refuses anything but 0/1; the diversity cap admits at most two of
seven same-structure variants, back-fills with the next-best other structures,
fills K and records the skipped indices; the overlap rule skips a one-card
variant; the candidate-budget guard refuses a hook that over-admits.
"""
import copy
from collections import Counter
import random

import numpy as np
import pytest

from shengji.harvest.legal import enumerate_legal
from shengji.train import policy_value_search as module
from shengji.train import pv_search_policy as pv
from shengji.train.policy_value_search import PolicyValueBot, structure_key
from test_policy_world_search import state


def _pair_preservation_follow():
    """Complete double-deck allocation; seat1 is void in a legal trump lead."""
    from shengji.engine.cards import Ordering, make_deck
    from shengji.engine.round import Round, Trick
    deck = make_deck()
    follower = ['S6', 'S6', 'S8', 'D8', 'C2', 'C4', 'C4']
    for card in follower:
        deck.remove(card)
    ordering = Ordering('H', '7')
    for card in list(deck):
        if len(follower) == 25:
            break
        if ordering.eff_suit(card) != 'T':
            follower.append(card)
            deck.remove(card)
    lead = ['BJ', 'BJ', 'LJ']
    for card in lead:
        deck.remove(card)
    leader = lead + deck[:22]
    deck = deck[22:]
    rnd = Round('7', 0, random.Random(0))
    rnd.hands = [leader, follower, deck[:25], deck[25:50]]
    rnd.buried = deck[50:]
    rnd.phase, rnd.turn, rnd.trump_suit = 'play', 0, 'H'
    rnd.ordering, rnd.trick = ordering, Trick(0)
    assert len(rnd.buried) == 8
    assert Counter(sum(rnd.hands, []) + rnd.buried) == Counter(make_deck())
    rnd.play(0, lead)
    assert Counter(rnd.trick.plays[0].cards) == Counter(lead)
    assert rnd.turn == 1
    return rnd


def test_pair_preserving_legal_follow_can_be_suppressed_by_overlap(monkeypatch):
    """A mechanism witness, not proof of the historical M9 exclusion cause.

    Current diversity uses played structure/overlap, not remaining resources.
    Policy ranks here are constructed; no model or strength claim is made.
    """
    rnd = _pair_preservation_follow()
    bot = harness(admission_diversity=True)
    legal = enumerate_legal(rnd, 1, cap=4000)
    actions = list(legal.actions)
    anchor = ('C2', 'D8', 'S6')
    preserving = ('C2', 'D8', 'S8')
    keys = [tuple(sorted(a)) for a in actions]
    a, b = keys.index(anchor), keys.index(preserving)
    assert structure_key(rnd, actions[a]) == structure_key(rnd, actions[b])
    for index, remaining in [(a, 1), (b, 2)]:
        played = copy.deepcopy(rnd)
        played.play(1, list(actions[index]))
        assert Counter(played.hands[1])['S6'] == remaining
    ranked = [a, b] + [i for i in range(len(actions)) if i not in (a, b)]
    chosen = bot._admit_diverse(rnd, actions, ranked, a, k=8)
    assert len(chosen) == 8 and chosen[0] == a
    assert b not in chosen and b in bot._diversity_skipped
    # Raising the structure cap alone cannot rescue it: overlap is independent.
    bot.max_per_structure = 1000
    assert b not in bot._admit_diverse(rnd, actions, ranked, a, k=8)
    # Isolate the cause, without proposing removal of the overlap protection.
    bot.max_per_structure = 2
    monkeypatch.setattr(module, '_near_duplicate', lambda *args: False)
    assert bot._admit_diverse(rnd, actions, ranked, a, k=8)[:2] == [a, b]

PRODUCTION_NAME = "pv-search-491ee4bf-w64-k8-r4a09aef5-bury-hybrid-355958b4db25"
PRODUCTION_SHA = "491ee4bf81abe783d14f1e004d31ceda1ff2679bd2e14b60a5a9fa96b57c2670"
PRODUCTION_ENV = {   # fly.toml, release 36
    "SHENGJI_PV_CKPT": "/data/models/smv3out-491ee4bf.npz",
    "SHENGJI_PV_SHA256": PRODUCTION_SHA,
    "SHENGJI_PV_WORLDS": "64", "SHENGJI_PV_CANDIDATES": "8", "SHENGJI_PV_CAP": "4000",
    "SHENGJI_PV_BATCH_SIZE": "128", "SHENGJI_PV_SERVING_BUDGET_SECONDS": "3",
    "SHENGJI_PV_BURY_ARM": "hybrid", "SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS": "2",
}


class ZeroEvaluator:
    backend = "numpy"
    max_batch = 128

    def score(self, leaves, seat):
        return np.zeros(len(leaves))


def predict(X):
    return np.tile(np.arange(54, dtype=np.float64), (len(X), 1))


def legacy_admission(preferences, anchor_index, k):
    """A copy of the pre-rule selection (`PolicyValueBot.decide_play` before
    this change): anchor first, then the ranked preferences, K in all."""
    ranked = sorted(range(len(preferences)), key=lambda i: (-preferences[i], i))
    chosen = [anchor_index]
    chosen.extend(i for i in ranked if i != anchor_index)
    return chosen[:k]


def harness(**rules):
    return PolicyValueBot(predict, evaluator=ZeroEvaluator(), worlds=2, candidates=8,
                          cap=4000, seed=17, **rules)


def served(**rules):
    config = pv.PVSearchConfig(checkpoint_sha256="f" * 64, worlds=2, candidates=8,
                               cap=4000, batch_size=128, **rules)
    return pv.PVSearchBot(predict, evaluator=ZeroEvaluator(), version=2, config=config,
                          checkpoint="/dev/null", seed=17)


def crafted_preferences(bot, rnd, seat, top):
    """Monkeypatch-free: a ``scores`` that ranks the ``top`` legal indices first
    (in that order), every single last, everything else by enumeration order."""
    legal = enumerate_legal(rnd, seat, cap=bot.cap)

    def scores(rnd_, seat_, actions, worlds):
        assert [list(a) for a in actions[:len(legal.actions)]] == [list(a) for a in legal.actions]
        prefs = np.array([-float(i) for i in range(len(actions))])
        for rank, index in enumerate(top):
            prefs[index] = 1000.0 - rank
        for i, a in enumerate(actions):
            if len(a) == 1 and i not in top:
                prefs[i] = -1e6 - i
        return np.tile(prefs, (len(worlds), 1))
    bot.scores = scores
    return legal


# ------------------------------------------------------- (a) off == before

def test_rule_off_admits_exactly_the_legacy_prefix_and_no_rule_keys():
    rnd = state(); seat = rnd.turn
    bot = harness()
    assert bot.admission_diversity is False
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    record = bot.last_decision_record
    # the same preferences, the legacy selection
    legal = enumerate_legal(rnd, seat, cap=bot.cap, must_include=[module.HeuristicBot().decide_play(rnd, seat)])
    worlds, _ = PolicyValueBot(predict, evaluator=ZeroEvaluator(), worlds=2, seed=17)._worlds(rnd, seat)
    preferences = bot.scores(rnd, seat, list(legal.actions), worlds).mean(axis=0)
    anchor = record["admitted_indices"][0]
    assert record["admitted_indices"] == legacy_admission(preferences, anchor, 8)
    assert len(record["admitted_indices"]) == 8
    assert played == list(legal.actions[record["selected_index"]])
    assert "diversity_skipped" not in record
    # the served wrapper, same seed and package stub: same indices, no rule keys
    bot2 = served()
    assert bot2.decide_play(copy.deepcopy(rnd), seat) == played
    rec2 = bot2.last_decision_record
    assert rec2["admitted_indices"] == record["admitted_indices"]
    assert rec2["schema"] == pv.RECORD_SCHEMA
    assert "diversity_skipped" not in rec2


# ------------------------------------------------------- (d) registry names

@pytest.fixture
def production_package(monkeypatch):
    """The production package is not on disk here; its on-disk id check is the
    only thing `pv_registry_entries` needs from it."""
    import shengji.ai.cwv_policy as cwv
    monkeypatch.setattr(cwv, "checkpoint_id", lambda path: PRODUCTION_SHA[:8])


def names(env):
    return list(pv.pv_registry_entries(**pv.pv_env_recipe(env)))


def test_production_name_unchanged_when_off_and_distinct_when_on(production_package):
    assert names(PRODUCTION_ENV) == [PRODUCTION_NAME]
    assert names({**PRODUCTION_ENV, "SHENGJI_PV_ADMISSION_DIVERSITY": "0"}) == [PRODUCTION_NAME]
    div, = names({**PRODUCTION_ENV, "SHENGJI_PV_ADMISSION_DIVERSITY": "1"})
    assert div != PRODUCTION_NAME
    assert div.startswith("pv-search-491ee4bf-w64-k8-div-r") and "-bury-hybrid-" in div
    # the recipe payload with the rule off has no rule keys at all
    config = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, serving_budget_seconds=3.0)
    assert pv.recipe_digest(config) == "4a09aef5"
    assert not {"admission_diversity", "max_per_structure"} & set(pv.recipe_payload(config))
    on = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, serving_budget_seconds=3.0,
                           admission_diversity=True)
    assert pv.recipe_payload(on)["admission_diversity"] is True
    assert pv.recipe_payload(on)["max_per_structure"] == 2


@pytest.mark.parametrize("flag", ["SHENGJI_PV_ADMISSION_DIVERSITY"])
@pytest.mark.parametrize("bad", ["2", "true", "yes", "on", " 1"])
def test_env_recipe_refuses_anything_but_0_or_1(flag, bad):
    with pytest.raises(pv.PVSearchPolicyError, match="must be 0 or 1"):
        pv.pv_env_recipe({**PRODUCTION_ENV, flag: bad})
    assert "admission_diversity" not in pv.pv_env_recipe({**PRODUCTION_ENV, flag: ""})
    assert pv.pv_env_recipe({**PRODUCTION_ENV, flag: "1"})[pv.ADMISSION_RULES[flag[len("SHENGJI_PV_"):]]] is True


def test_non_bool_rule_flags_are_refused_everywhere():
    with pytest.raises(ValueError, match="must be a bool"):
        PolicyValueBot(predict, evaluator=ZeroEvaluator(), admission_diversity=1)
    with pytest.raises(pv.PVSearchPolicyError, match="must be a bool"):
        pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256="f" * 64, admission_diversity="1"))


# ------------------------------------------------------- (b) diversity

def test_diversity_caps_seven_variants_at_two_backfills_and_fills_k():
    rnd = state(); seat = rnd.turn
    bot = harness(admission_diversity=True)
    legal = enumerate_legal(rnd, seat, cap=bot.cap)
    key = ("C", 3, (("C", 0), ("C", 1)))         # single + pair in clubs: 12 variants
    variants = [i for i, a in enumerate(legal.actions) if structure_key(rnd, a) == key][:7]
    assert len(variants) == 7
    crafted_preferences(bot, rnd, seat, variants)
    bot.decide_play(copy.deepcopy(rnd), seat)
    record = bot.last_decision_record
    chosen = record["admitted_indices"]
    assert len(chosen) == 8 and len(set(chosen)) == 8
    actions = legal.actions
    anchor_key = structure_key(rnd, actions[chosen[0]])
    admitted_keys = Counter(structure_key(rnd, actions[i]) for i in chosen)
    assert admitted_keys[key] <= 2
    assert all(n <= 2 for k, n in admitted_keys.items())
    admitted_variants = [i for i in chosen if i in variants]
    skipped = record["diversity_skipped"]
    assert set(skipped) >= set(variants) - set(admitted_variants)
    assert len(set(variants) - set(admitted_variants)) >= 5
    # the back-fill is the next-best OTHER structures, never a single (ranked last)
    assert all(len(actions[i]) >= 2 for i in chosen[1:])
    # a skipped index is never admitted, and every skipped index outranks the
    # admitted non-variants it made room for
    assert not set(skipped) & set(chosen)
    assert record["value_evaluations"] == 2 * 8


def test_overlap_rule_skips_a_one_card_variant_but_backfills_when_k_is_short():
    rnd = state(); seat = rnd.turn
    bot = harness(admission_diversity=True)
    bot.candidates = 3
    actions = [["C3"], ["C10", "C3"], ["C10", "C5"], ["C3", "C3"], ["D2", "D2"]]
    ranked = [1, 2, 3, 4]
    chosen = bot._admit_diverse(rnd, actions, ranked, 0)
    # [C10,C5] shares one of two cards with the admitted [C10,C3]: skipped;
    # [C3,C3] shares one card with [C10,C3] (a different structure): skipped;
    # [D2,D2] fills the third slot
    assert chosen == [0, 1, 4]
    assert bot._diversity_skipped == [2, 3]
    bot.candidates = 4                     # one slot short: the best skipped backfills
    assert bot._admit_diverse(rnd, actions, ranked, 0) == [0, 1, 4, 2]
    assert bot._diversity_skipped == [3]
    assert module._near_duplicate(Counter(["C3"]), 1, [(1, Counter(["C5"]))]) is False


# ------------------------------------------------------- the served wrapper

def test_served_wrapper_carries_the_rules_and_records_them():
    rnd = state(); seat = rnd.turn
    bot = served(admission_diversity=True)
    assert bot.admission_diversity
    bot.decide_play(copy.deepcopy(rnd), seat)
    record = bot.last_decision_record
    assert record["schema"] == pv.RECORD_SCHEMA and record["work_complete"] is True
    assert "diversity_skipped" in record
    k = len(record["admitted_indices"])
    assert k == 8
    assert len(record["admitted"]) == k == len(record["value_means"]) == len(record["policy_log_odds_admitted"])
    assert record["value_evaluations"] == 2 * k
    assert all(0 <= i < record["actions"] for i in record["admitted_indices"])
    assert len(set(record["admitted_indices"])) == k


# ------------------------------------------------------- the harvest ballot


def test_missing_draw_cannot_backfill_a_diverse_production_ballot():
    """A masked missing draw must not fill the diversity quota by back-fill."""
    import random
    from shengji.harvest import trajectory
    from shengji.harvest.common import action_key

    rnd = state(); seat = rnd.turn
    actions = [["C10", "C10", "C3"], ["C3", "C3", "C5"],
               ["C10", "C10", "C5"]]
    missing = actions[2]
    assert len({structure_key(rnd, action) for action in actions}) == 1
    preferences = np.array([0.0, 10.0, -999.0])

    control = served(admission_diversity=True)
    control.candidates = 3
    expected = control._admission(rnd, seat, actions[:2], preferences[:2], 0, [])
    expected_ballot = [actions[:2][i] for i in expected]
    assert expected_ballot == actions[:2]

    bot = served(admission_diversity=True)
    bot.candidates = 3
    bot.__class__ = trajectory.pv_trajectory_class(type(bot))
    bot._trajectory_init(random.Random(1))
    bot._draw_keys = {action_key(missing)}
    bot._forced_draw_keys = {action_key(missing)}
    bot.LEGAL_CAP = 256
    assert bot._admission(rnd, seat, actions, preferences, 0, []) == [0, 1, 2]
    assert bot.last_production_ballot == expected_ballot
    assert bot.last_ballot == actions
    assert bot._diversity_skipped == []


# ------------------------------------------------------- the candidate budget

def test_a_hook_that_over_admits_is_refused():
    """The served candidate-budget guard bounds the PRODUCTION ballot: a hook
    that prices more than ``FORCED_EXTRA_SLOTS`` candidates beyond K is refused."""
    rnd = state(); seat = rnd.turn

    class Over(pv.PVSearchBot):
        def _admit(self, rnd_, seat_, actions_, preferences, anchor_index):
            base = super()._admit(rnd_, seat_, actions_, preferences, anchor_index)
            return base + [i for i in range(len(actions_)) if i not in base][:module.FORCED_EXTRA_SLOTS + 1]
    over = served()
    over.__class__ = Over
    with pytest.raises(pv.PVSearchPolicyError, match="candidate budget"):
        over.decide_play(copy.deepcopy(rnd), seat)


def _singleton_candidate(rnd, *, greedy=False, budget=None, evaluator=None):
    from shengji.eval.singleton_challenger import SingletonChallengerBot
    config = pv.PVSearchConfig(checkpoint_sha256='f' * 64, worlds=8, candidates=8,
                              cap=4000, batch_size=128, admission_diversity=True,
                              leaf_greedy_finish=greedy, serving_budget_seconds=budget)
    kwargs = dict(evaluator=evaluator or ZeroEvaluator(), version=2, config=config,
                  checkpoint='/dev/null', seed=17)
    candidate = SingletonChallengerBot(predict, **kwargs)
    control = pv.PVSearchBot(predict, **kwargs)
    control.decide_play(copy.deepcopy(rnd), rnd.turn)
    ballot = control.last_decision_record['admitted']
    actions = enumerate_legal(rnd, rnd.turn, cap=4000).actions
    played_cards = set(card for action in ballot for card in action)
    target = next((a for a in actions if len(a) == 1 and a[0] not in played_cards), None)
    return candidate, control, target


@pytest.mark.parametrize('greedy', [False, True])
def test_singleton_challenger_reaches_full_world_scoring_and_real_reducer(greedy):
    rnd = state(); seat = rnd.turn
    candidate, control, target = _singleton_candidate(rnd, greedy=greedy)
    original = Counter(rnd.hands[seat])

    class TargetEvaluator(ZeroEvaluator):
        def score(self, leaves, acting):
            return np.array([float(original - Counter(leaf.hands[seat]) == Counter(target))
                             for leaf in leaves])

    candidate.evaluator = TargetEvaluator()
    seen = []
    value_means = candidate._value_means
    def observe(root, actor, admitted, worlds, check_budget=None):
        seen.append((copy.deepcopy(admitted), len(worlds)))
        return value_means(root, actor, admitted, worlds, check_budget)
    candidate._value_means = observe
    before = copy.deepcopy(rnd.hands)
    played = candidate.decide_play(copy.deepcopy(rnd), seat)
    record = candidate.last_decision_record
    assert record['schema'] == pv.RECORD_SCHEMA and record['work_complete']
    assert record['singleton_challenger_applied']
    assert record['singleton_challenger_added'] == list(target)
    assert record['admitted'][:-1] == control.last_decision_record['admitted'][:-1]
    assert len(record['admitted']) == 8 and played == list(target)
    assert seen == [(record['admitted'], 8)]
    assert record['worlds'] == 8 and record['singleton_probe_worlds'] == 8
    assert record['singleton_probe_evaluations'] > 8 * 8
    assert candidate.sampler.rng.getstate() == control.sampler.rng.getstate()
    assert rnd.hands == before
    if greedy:
        assert record['leaf_greedy_finish_applied']


def test_singleton_probe_tie_and_follow_preserve_original_ballot():
    rnd = state()
    for follow in (False, True):
        if follow:
            rnd.play(rnd.turn, module.HeuristicBot().decide_play(rnd, rnd.turn))
        candidate, control, _ = _singleton_candidate(rnd)
        played = candidate.decide_play(copy.deepcopy(rnd), rnd.turn)
        record = candidate.last_decision_record
        assert not record['singleton_challenger_applied']
        assert record['admitted'] == control.last_decision_record['admitted']
        assert played == control.last_decision_record['played']
        if follow:
            assert 'singleton_probe_evaluations' not in record


def test_singleton_probe_deadline_restores_sampler_and_uses_served_fallback(monkeypatch):
    rnd = state(); seat = rnd.turn
    clock = [0.0]
    monkeypatch.setattr(pv.time, 'perf_counter', lambda: clock[0])
    candidate, _, _ = _singleton_candidate(rnd, budget=1.0)
    class SlowEvaluator(ZeroEvaluator):
        def score(self, leaves, acting):
            clock[0] += 2.0
            return super().score(leaves, acting)
    candidate.evaluator = SlowEvaluator()
    before = candidate.sampler.rng.getstate()
    played = candidate.decide_play(copy.deepcopy(rnd), seat)
    assert played == module.HeuristicBot().decide_play(rnd, seat)
    assert candidate.last_decision_record['schema'] == pv.FALLBACK_SCHEMA
    assert candidate.last_decision_record['reason'] == 'budget'
    assert candidate.sampler.rng.getstate() == before


def test_singleton_proposal_does_not_override_full_value_ranking():
    rnd = state(); seat = rnd.turn
    candidate, control, target = _singleton_candidate(rnd, greedy=True)
    original = Counter(rnd.hands[seat])
    phase = {'full': False}
    class DisagreeingEvaluator(ZeroEvaluator):
        def score(self, leaves, acting):
            sign = -1.0 if phase['full'] else 1.0
            return np.array([sign * (original - Counter(leaf.hands[seat]) == Counter(target))
                             for leaf in leaves])
    candidate.evaluator = DisagreeingEvaluator()
    value_means = candidate._value_means
    def full_pass(*args, **kwargs):
        phase['full'] = True
        return value_means(*args, **kwargs)
    candidate._value_means = full_pass
    action = candidate.decide_play(copy.deepcopy(rnd), seat)
    rec = candidate.last_decision_record
    assert rec['singleton_challenger_applied'] and list(target) in rec['admitted']
    assert action != list(target)
    assert rec['value_means'][-1] < max(rec['value_means'][:-1])


@pytest.mark.parametrize('bad', [float('nan'), float('inf')])
def test_singleton_probe_invalid_values_fail_closed(bad):
    rnd = state()
    candidate, _, _ = _singleton_candidate(rnd)
    class InvalidEvaluator(ZeroEvaluator):
        def score(self, leaves, seat):
            return np.full(len(leaves), bad)
    candidate.evaluator = InvalidEvaluator()
    with pytest.raises(ValueError, match='finite root-team'):
        candidate.decide_play(copy.deepcopy(rnd), rnd.turn)
