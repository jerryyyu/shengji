"""The OPTIONAL paired lookahead tree on the pv-search bot ("PUCT v2", #436):
`train.pv_tree_search` / `train.pv_tree_config`, ``SHENGJI_PV_TREE_SIMS``.

Torch-free but for the last section: stub predictors and evaluators on real
rounds, the real legal enumeration, the real sampler and the real engine; the
last section runs the registered bot on a tiny real joint package (skipped
without torch).

Witnesses: (a) names -- unset, every served name (release 36, combo, release
38) is byte-identical and the served classes are built; set, ``-ts<S>`` and a
new digest; (b) IDENTITY -- with ``sims=0`` and release 38's rules the tree bot
plays the mode-off bot's action in every state of several whole deals, with an
equal record and sampler stream, and with ``sims>0`` its PV pass is the
mode-off bot's; (c) contender set edge cases; (d) the significance gate; (e)
pairing by world; (f) the lookahead on a hand-built position, terminal leaves;
(g) the budget skip and abort, the error path; (h) telemetry scalars survive
the screen trace filter; (i) determinism; (j) the real package.
"""
import copy
import json
import math
from collections import Counter
import pickle
import random
import zlib

import numpy as np
import pytest

from shengji.ai.cwv_policy import afterstate
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.combos import decompose
from shengji.engine.game import Game
from shengji.harvest.legal import enumerate_legal
from shengji.train import pv_search_policy as pv
from shengji.train import pv_tree_search as tree
from shengji.train.policy_prior import CARD_INDEX
from shengji.train.pv_tree_config import (PVTreeConfig, PVTreeConfigError, TREE_DEFAULTS,
                                          tree_env, tree_token)
from test_policy_world_search import state
from test_pv_admission_rules import (PRODUCTION_ENV, PRODUCTION_NAME, PRODUCTION_SHA,
                                     predict, production_package)  # noqa: F401  (fixture)

COMBO_NAME = "pv-search-491ee4bf-w64-k8-div-rc-tb-rfb4dfc7c-bury-hybrid-9dba7b43087f"
RELEASE38_NAME = "pv-search-491ee4bf-w64-k8-div-rc-tb-la-r7092480e-bury-hybrid-5517ddbd7457"
COMBO_ENV = {**PRODUCTION_ENV, "SHENGJI_PV_ADMISSION_DIVERSITY": "1",
             "SHENGJI_PV_REFUSAL_CONSTRAINTS": "1", "SHENGJI_PV_TIEBREAK_POINTS": "1"}
RELEASE38_ENV = {**COMBO_ENV, "SHENGJI_PV_LEAD_ANCHOR": "1"}
RELEASE38_RULES = dict(admission_diversity=True, refusal_constraints=True,
                       tiebreak_points=True, lead_anchor=True)
SIMS = "SHENGJI_PV_TREE_SIMS"
CONTS = ("trick", "trick-next-heuristic", "policy", "trick-greedy")
TREE_KEYS = {"tree_sims", "tree_applied", "tree_skipped", "tree_skipped_budget",
             "tree_contenders", "tree_worlds", "tree_evaluations", "tree_pv_action",
             "tree_selected_q_index", "tree_pv_tiebreak", "tree_pv_cards_json",
             "tree_action", "tree_changed_action",
             "tree_override", "tree_override_blocked", "tree_depth_delta", "tree_depth_se",
             "tree_depth_z", "tree_mean_abs_d",
             "tree_max_abs_d", "tree_policy_rows", "tree_forced_plays",
             "tree_multi_leads", "tree_cont", "tree_d_nonzero", "tree_reply_plays",
             "tree_reply_evaluations", "tree_reply_differs_heuristic",
             "tree_reply_differs_policy",
             "tree_terminal_leaves", "tree_value_batches", "tree_seconds"}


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


def predict_x(X):
    """A policy that depends on its input row (so the acting seat's own
    perspective and world matter), deterministic."""
    X = np.asarray(X, dtype=np.float64)
    weights = np.sin(np.arange(54)[:, None] * 0.37 + np.arange(X.shape[1])[None, :] * 0.011)
    return X @ weights.T


def bot_of(tree_config=None, *, evaluator=None, worlds=4, seed=17, budget=None,
           policy=predict, **rules):
    config = pv.PVSearchConfig(checkpoint_sha256="f" * 64, worlds=worlds, candidates=8,
                               cap=4000, batch_size=128, serving_budget_seconds=budget,
                               tree=tree_config, **rules)
    cls = pv.PVSearchBot if tree_config is None else tree.PVTreeSearchBot
    return cls(policy, evaluator=HashEvaluator() if evaluator is None else evaluator,
               version=2, config=config, checkpoint="/dev/null", seed=seed)


def deal(seed):
    rnd = Game(random.Random(seed)).start_round()
    h = HeuristicBot()
    while rnd.phase == "deal":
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


def walk(rnd, plays):
    h = HeuristicBot()
    for _ in range(plays):
        rnd.play(rnd.turn, h.decide_play(rnd, rnd.turn))
    return rnd


def craft(bot, matrix_fn, lookahead_fn=None):
    """Replace the PV pass's scores (and optionally the lookahead) by crafted
    matrices; everything else -- admission, worlds, selection, record -- runs."""
    def score_leaves(rnd, seat, actions, worlds, check_budget=None, capture=None):
        matrix = np.asarray(matrix_fn(actions, worlds), dtype=np.float64)
        assert matrix.shape == (len(worlds), len(actions))
        bot._crafted_actions = [list(a) for a in actions]
        if capture is not None:
            capture[:] = matrix
        return matrix.sum(axis=0), 1
    bot._score_leaves = score_leaves
    if lookahead_fn is not None:
        def lookahead(rnd, seat, actions, worlds, gate=None):
            values = np.asarray(lookahead_fn(actions, worlds), dtype=np.float64)
            assert values.shape == (len(worlds), len(actions))
            return values, {"tree_policy_rows": 0, "tree_forced_plays": 0,
                            "tree_multi_leads": 0,
                            "tree_terminal_leaves": 0, "tree_value_batches": 1}
        bot._tree_lookahead = lookahead


def flat(means):
    """A PV matrix with the given column means and NO world variance."""
    return lambda actions, worlds: np.tile(np.asarray(means[:len(actions)], dtype=np.float64),
                                           (len(worlds), 1))


def zero_depth(bot):
    """Replace the lookahead by serving's own leaf (heuristic finish, same
    evaluator): the lookahead value IS v0, so every depth correction is 0."""
    def lookahead(rnd, seat, actions, worlds, gate=None):
        leaves = [bot._leaf(rnd, seat, hands, buried, action, index)
                  for index, (hands, buried) in enumerate(worlds) for action in actions]
        values = np.asarray(bot.evaluator.score(leaves, seat), dtype=np.float64)
        return values.reshape(len(worlds), len(actions)), {}
    bot._tree_lookahead = lookahead
    return bot


def strip(record):
    return {k: v for k, v in record.items()
            if not k.startswith("tree_") and k not in ("seconds",)}


# ------------------------------------------------------------- (a) names, recipe

def names(env):
    return list(pv.pv_registry_entries(**pv.pv_env_recipe(env)))


def test_unset_every_served_name_is_unchanged_and_set_adds_the_token(production_package):
    assert names(PRODUCTION_ENV) == [PRODUCTION_NAME]
    assert names(COMBO_ENV) == [COMBO_NAME]
    assert names(RELEASE38_ENV) == [RELEASE38_NAME]
    assert names({**RELEASE38_ENV, SIMS: ""}) == [RELEASE38_NAME]
    assert "tree" not in pv.pv_env_recipe(RELEASE38_ENV)
    base = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA)
    assert base.tree is None and "tree" not in pv.recipe_payload(base)
    seen = {RELEASE38_NAME}
    for sims in ("0", "64", "128"):
        name, = names({**RELEASE38_ENV, SIMS: sims})
        assert name.startswith(f"pv-search-491ee4bf-w64-k8-div-rc-tb-la-ts{sims}-r")
        assert "-bury-hybrid-" in name and name not in seen
        seen.add(name)
    name, = names({**PRODUCTION_ENV, SIMS: "64"})
    assert name.startswith("pv-search-491ee4bf-w64-k8-ts64-r") and name != PRODUCTION_NAME
    # the optional knobs move the digest; non-default eps / zmin also show in the name
    default, = names({**RELEASE38_ENV, SIMS: "64"})
    z2, = names({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_ZMIN": "2"})
    z0, = names({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_ZMIN": "0"})
    e1, = names({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_EPS": "0.1"})
    bf, = names({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_BUDGET_FRACTION": "0.4"})
    assert "-ts64-tz2-r" in z2 and "-ts64-tz0-r" in z0 and "-ts64-te0.1-r" in e1
    assert len({default, z2, z0, e1, bf}) == 5
    # the continuation: ``trick`` is the default (no token); the others are named
    nh, = names({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_CONT": "trick-next-heuristic"})
    po, = names({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_CONT": "policy",
                 "SHENGJI_PV_TREE_ZMIN": "2"})
    tr, = names({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_CONT": "trick"})
    assert "-ts64-tcnh-r" in nh and "-ts64-tcp-tz2-r" in po and tr == default
    gr, = names({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_CONT": "trick-greedy"})
    g2, = names({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_CONT": "trick-greedy",
                 "SHENGJI_PV_TREE_REPLIES": "2", "SHENGJI_PV_TREE_ZMIN": "2"})
    g4, = names({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_CONT": "trick-greedy",
                 "SHENGJI_PV_TREE_REPLIES": "4"})
    assert "-ts64-tcg-r" in gr and "-ts64-tcg-tr2-tz2-r" in g2 and g4 == gr
    assert len({default, nh, po, gr, g2}) == 5
    assert PVTreeConfig(sims=1).cont == "trick" == TREE_DEFAULTS["cont"]
    same, = names({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_ZMIN": "1.0",
                   "SHENGJI_PV_TREE_EPS": "0.05"})
    assert same == default


def test_recipe_payload_carries_every_tree_field_only_when_on():
    config = pv.PVSearchConfig(checkpoint_sha256="f" * 64, tree=PVTreeConfig(sims=64))
    payload = pv.recipe_payload(config)
    assert payload["tree"] == {"sims": 64, "eps": 0.05, "zmin": 1.0, "max_contenders": 4,
                               "cont": "trick", "reply_candidates": 4,
                               "budget_fraction": 0.5,
                               "budget_stop_fraction": 0.8, "gate": "selection-on-q-depth-z",
                               "schema": "pv-tree-recipe-v4"}
    off = pv.PVSearchConfig(checkpoint_sha256="f" * 64)
    assert pv.recipe_digest(config) != pv.recipe_digest(off)
    assert tree_token(None) == "" and tree_token(PVTreeConfig(sims=7)) == "-ts7"
    with pytest.raises(pv.PVSearchPolicyError):
        pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256="f" * 64, tree={"sims": 1}))


@pytest.mark.parametrize("env", [
    {SIMS: "-1"}, {SIMS: "1.5"}, {SIMS: "x"}, {SIMS: "5000"},
    {SIMS: "8", "SHENGJI_PV_TREE_EPS": "-0.1"}, {SIMS: "8", "SHENGJI_PV_TREE_EPS": "nan"},
    {SIMS: "8", "SHENGJI_PV_TREE_ZMIN": "-1"}, {SIMS: "8", "SHENGJI_PV_TREE_ZMIN": "x"},
    {SIMS: "8", "SHENGJI_PV_TREE_BUDGET_FRACTION": "0"},
    {SIMS: "8", "SHENGJI_PV_TREE_BUDGET_FRACTION": "0.9"},     # above the stop fraction
    {"SHENGJI_PV_TREE_EPS": "0.1"}, {"SHENGJI_PV_TREE_ZMIN": "2"},   # a knob without SIMS
    {"SHENGJI_PV_TREE_CONT": "policy"},
    {SIMS: "8", "SHENGJI_PV_TREE_CONT": "tricks"}, {SIMS: "8", "SHENGJI_PV_TREE_CONT": "Policy"},
    {"SHENGJI_PV_TREE_REPLIES": "4"}, {SIMS: "8", "SHENGJI_PV_TREE_REPLIES": "0"},
    {SIMS: "8", "SHENGJI_PV_TREE_REPLIES": "x"}, {SIMS: "8", "SHENGJI_PV_TREE_REPLIES": "17"},
])
def test_env_refuses_bad_tree_recipes(env):
    with pytest.raises(PVTreeConfigError):
        pv.pv_env_recipe({**PRODUCTION_ENV, **env})


def test_env_parses_the_tree_recipe_and_the_classes_follow():
    recipe = pv.pv_env_recipe({**RELEASE38_ENV, SIMS: "64", "SHENGJI_PV_TREE_ZMIN": "2",
                               "SHENGJI_PV_TREE_EPS": "0.1"})
    assert recipe["tree"] == PVTreeConfig(sims=64, eps=0.1, zmin=2.0)
    assert tree_env({}) is None and tree_env({SIMS: "0"}) == PVTreeConfig(sims=0)
    assert TREE_DEFAULTS["eps"] == 0.05 and TREE_DEFAULTS["zmin"] == 1.0
    assert tree.tree_bot_class(pv.PVSearchBot) is tree.PVTreeSearchBot
    assert tree.tree_bot_class(pv.PVSearchBuryBot) is tree.PVTreeSearchBuryBot
    assert issubclass(tree.PVTreeSearchBuryBot, pv.PVSearchBuryBot)
    with pytest.raises(pv.PVSearchPolicyError):
        tree.tree_bot_class(pv.PVSearchBot, bot_factory=pv.PVSearchBot)
    with pytest.raises(pv.PVSearchPolicyError):       # the tree class refuses a tree-less recipe
        tree.PVTreeSearchBot(predict, evaluator=HashEvaluator(), version=2, checkpoint="/dev/null",
                             config=pv.PVSearchConfig(checkpoint_sha256="f" * 64, worlds=2)
                             ).decide_play(state(), state().turn)


# ------------------------------------------------------------- (b) identity

@pytest.mark.parametrize("rules", [RELEASE38_RULES, {},
                                   {**RELEASE38_RULES, "lead_tiebreak_prior": True}],
                         ids=["release38", "release36", "release38+lp"])
def test_sims0_plays_the_mode_off_action_in_every_state_of_whole_deals(rules):
    """The differential witness: three bots per seat (mode off, sims=0, sims=64)
    with the same seed decide every state of whole deals.  sims=0: the same
    action, the same record (tree fields aside) and the same sampler stream.
    sims=64: the same PV pass (ballot, means) and ``tree_pv_action`` = the
    mode-off selection, so the tree only ever moves OFF a known PV decision."""
    deals = range(71001, 71007) if rules == RELEASE38_RULES else range(71001, 71004)
    states = silent_applied = 0
    applied, changed = Counter(), Counter()
    skipped = {cont: Counter() for cont in CONTS}
    for deal_seed in deals:
        rnd = deal(deal_seed)
        rng = random.Random(deal_seed)
        h = HeuristicBot()
        kw = dict(worlds=4, budget=1e9, **rules)
        off = [bot_of(seed=100 + s, **kw) for s in range(4)]
        ts0 = [bot_of(PVTreeConfig(sims=0), seed=100 + s, **kw) for s in range(4)]
        modes = {cont: [bot_of(PVTreeConfig(sims=64, zmin=0.0, cont=cont), seed=100 + s, **kw)
                        for s in range(4)] for cont in CONTS}
        silent = [zero_depth(bot_of(PVTreeConfig(sims=64, zmin=0.0), seed=100 + s, **kw))
                  for s in range(4)]
        while rnd.phase == "play":
            seat = rnd.turn
            last = len(rnd.trick.plays) == 3
            a_off = off[seat].decide_play(copy.deepcopy(rnd), seat)
            a_0 = ts0[seat].decide_play(copy.deepcopy(rnd), seat)
            r_off, r_0 = off[seat].last_decision_record, ts0[seat].last_decision_record
            assert r_off["schema"] == r_0["schema"] == pv.RECORD_SCHEMA
            assert a_0 == a_off
            assert strip(r_0) == strip(r_off)
            assert r_0["tree_skipped"] == "sims0" and r_0["tree_applied"] is False
            assert r_0["tree_action"] == r_0["tree_pv_action"]
            assert r_0["admitted_indices"][r_0["tree_pv_action"]] == r_off["selected_index"]
            state_off = off[seat].sampler.rng.getstate()
            assert ts0[seat].sampler.rng.getstate() == state_off
            # sims=64 with a lookahead that says nothing (d = 0): the tree runs and
            # the played action is the mode-off one, in every state
            a_s = silent[seat].decide_play(copy.deepcopy(rnd), seat)
            r_s = silent[seat].last_decision_record
            assert a_s == a_off and strip(r_s) == strip(r_off)
            assert r_s["tree_d_nonzero"] == 0 and r_s["tree_changed_action"] is False
            assert r_s["tree_selected_q_index"] == r_s["tree_pv_action"] == r_s["tree_action"]
            assert silent[seat].sampler.rng.getstate() == state_off
            silent_applied += r_s["tree_applied"]
            # sims=64, every continuation: the PV pass is untouched and the PV
            # decision is the mode-off one
            for cont, bots in modes.items():
                a_64 = bots[seat].decide_play(copy.deepcopy(rnd), seat)
                r_64 = bots[seat].last_decision_record
                assert r_64["schema"] == pv.RECORD_SCHEMA and r_64["tree_cont"] == cont
                assert ("lead_tiebreak_leading" in r_64) == bool(rules.get("lead_tiebreak_prior"))
                assert bots[seat].sampler.rng.getstate() == state_off
                for key in ("admitted_indices", "value_means", "worlds", "sample_attempts",
                            "value_batches", "value_evaluations"):
                    assert r_64[key] == r_off[key], key
                assert r_64["admitted_indices"][r_64["tree_pv_action"]] == r_off["selected_index"]
                assert (a_64 != a_off) == r_64["tree_changed_action"]
                assert r_64["played"] == r_64["admitted"][r_64["tree_action"]] == a_64
                assert r_64["tree_skipped"] in ("", "single", "last-seat", "refused")
                # ``trick`` has nothing to look ahead when the root seat plays last
                if cont in ("trick", "trick-greedy") and last:
                    assert not r_64["tree_applied"] and a_64 == a_off
                    assert r_64["tree_skipped"] in ("single", "last-seat")
                if cont == "trick-greedy" and r_64["tree_applied"]:
                    assert r_64["tree_reply_plays"] >= r_64["tree_evaluations"]
                    assert r_64["tree_reply_differs_heuristic"] <= r_64["tree_reply_plays"]
                elif cont != "trick-greedy":
                    assert r_64["tree_reply_plays"] == r_64["tree_reply_evaluations"] == 0
                if cont != "trick-next-heuristic":
                    assert r_64["tree_skipped"] != "refused"     # only a heuristic throw can be
                if cont == "policy" and r_64["tree_applied"]:
                    assert r_64["tree_multi_leads"] <= r_64["tree_evaluations"]
                applied[cont] += r_64["tree_applied"]
                changed[cont] += r_64["tree_changed_action"]
                skipped[cont][r_64["tree_skipped"]] += 1
            states += 1
            rnd.play(seat, a_off if rng.random() < 0.7 else h.decide_play(rnd, seat))
    assert states >= (400 if rules == RELEASE38_RULES else 200), states
    for cont in CONTS:                                 # every mode was really exercised
        assert applied[cont] > states // 10 and changed[cont] > 0, (cont, applied, changed)
    assert skipped["trick"]["last-seat"] > 0 and skipped["policy"]["last-seat"] == 0
    assert silent_applied > states // 10


# ------------------------------------------------------------- (c) contender set

def test_contender_set_edges():
    f = tree.contender_set
    assert f([0.3], 0, 0.05, 4) == [0]                                   # K = 1
    assert f([0.5, 0.3, 0.1], 0, 0.05, 4) == [0]                         # one within eps
    assert f([0.5, 0.46, 0.1], 0, 0.05, 4) == [0, 1]
    assert f([0.5, 0.45, 0.1], 0, 0.05, 4) == [0, 1]                     # the boundary is inclusive
    # the cap: the PV decision + the next best by mean (ties by admission order)
    means = [0.50, 0.49, 0.48, 0.47, 0.46, 0.455]
    assert f(means, 0, 0.05, 4) == [0, 1, 2, 3]
    assert f(means, 5, 0.05, 4) == [0, 1, 2, 5]      # b outside the top 4 is still a member
    assert f([0.5, 0.5, 0.5, 0.5, 0.5], 4, 0.05, 4) == [0, 1, 2, 4]
    # b outside eps (possible only with eps below the tie-break epsilon): still a member
    assert f([0.5, 0.49, 0.4], 2, 0.05, 4) == [0, 1, 2]
    assert f([0.5, float("-inf"), 0.49], 0, 0.05, 4) == [0, 2]           # non-finite never joins


def test_k1_and_single_contender_skip_the_tree_and_play_pv():
    rnd = state(); seat = rnd.turn
    bot = bot_of(PVTreeConfig(sims=64), worlds=4)
    craft(bot, flat([0.5, 0.3, 0.2, 0.1, 0.0, -0.1, -0.2, -0.3]),
          lambda a, w: pytest.fail("the lookahead must not run"))
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    record = bot.last_decision_record
    assert record["tree_skipped"] == "single" and record["tree_applied"] is False
    assert record["tree_contenders"] == 1 and record["tree_action"] == 0
    assert played == record["admitted"][0]
    # K = 1 (a forced follow): one admitted candidate
    rnd = walk(state(), 50)
    while len(enumerate_legal(rnd, rnd.turn, cap=4000).actions) != 1:
        walk(rnd, 1)
    seat = rnd.turn
    bot = bot_of(PVTreeConfig(sims=64), worlds=4)
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    record = bot.last_decision_record
    assert len(record["admitted"]) == 1 and record["tree_skipped"] == "single"
    assert played == record["admitted"][0]


def test_cap_of_four_and_sims_rounding():
    rnd = state(); seat = rnd.turn
    seen = {}

    def lookahead(actions, worlds):
        seen["shape"] = (len(worlds), len(actions))
        return np.zeros((len(worlds), len(actions)))
    bot = bot_of(PVTreeConfig(sims=30), worlds=16)
    craft(bot, flat([0.50, 0.49, 0.48, 0.47, 0.46, 0.455, 0.0, 0.0]), lookahead)
    bot.decide_play(copy.deepcopy(rnd), seat)
    record = bot.last_decision_record
    assert record["tree_contenders"] == 4 and seen["shape"] == (7, 4)     # 30 // 4 worlds
    assert record["tree_worlds"] == 7 and record["tree_evaluations"] == 28
    # worlds used never exceed W
    bot = bot_of(PVTreeConfig(sims=4096), worlds=16)
    craft(bot, flat([0.50, 0.49, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]), lookahead)
    bot.decide_play(copy.deepcopy(rnd), seat)
    assert seen["shape"] == (16, 2) and bot.last_decision_record["tree_worlds"] == 16
    # fewer sims than contenders: nothing to pair
    bot = bot_of(PVTreeConfig(sims=1), worlds=16)
    craft(bot, flat([0.50, 0.49, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]),
          lambda a, w: pytest.fail("the lookahead must not run"))
    bot.decide_play(copy.deepcopy(rnd), seat)
    assert bot.last_decision_record["tree_skipped"] == "sims0"


# ------------------------------------------------------------- (d) the significance gate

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


def _gate_bot(zmin, noise, sims=64, worlds=16, gain=0.1, **rules):
    """PV: candidate 0 leads candidate 1 by 0.01 in every world.  Lookahead:
    candidate 1 gains ``gain +- noise`` (alternating by world), candidate 0 nothing."""
    bot = bot_of(PVTreeConfig(sims=sims, zmin=zmin), worlds=worlds, **rules)

    def lookahead(actions, worlds_):
        values = np.tile([0.50, 0.49], (len(worlds_), 1))
        values[:, 1] += gain + noise * np.where(np.arange(len(worlds_)) % 2, 1.0, -1.0)
        return values
    craft(bot, flat([0.50, 0.49, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]), lookahead)
    return bot


def craft_points(bot, points):
    """Crafted tie-break points per admitted position (serving's `_trick_points`
    is what `_select_by_points` sums over the worlds)."""
    def trick_points(rnd, seat, hands, buried, action, world_index):
        return points[bot._crafted_actions.index(list(action))]
    bot._trick_points = trick_points


def test_override_needs_depth_evidence_for_the_action_selected_under_q():
    rnd = state(); seat = rnd.turn
    # (iii) depth clearly favours the rival: selected under Q and overridden
    bot = _gate_bot(zmin=1.0, noise=0.05)
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["tree_applied"] and r["tree_pv_action"] == 0 and r["tree_selected_q_index"] == 1
    assert r["tree_pv_tiebreak"] is False
    assert r["tree_override"] is True and r["tree_override_blocked"] is False
    assert r["tree_action"] == 1 and r["tree_changed_action"] is True
    assert played == r["admitted"][1] == r["played"]
    assert r["selected_index"] == r["admitted_indices"][1] and r["anchor_selected"] is False
    # the evidence is the depth difference alone (0.10), never Q's 0.09
    assert r["tree_depth_delta"] == pytest.approx(0.10) and r["tree_depth_z"] > 1.0
    assert r["tree_depth_se"] == pytest.approx(math.sqrt(np.var([0.15, 0.05] * 8, ddof=1) / 16))
    assert r["tree_mean_abs_d"] == pytest.approx(0.05) and r["tree_max_abs_d"] == pytest.approx(0.15)
    assert r["tree_worlds"] == 16 and r["tree_contenders"] == 2
    # (v) the same gain buried in noise: z < ZMIN, PV stands and the block is recorded
    bot = _gate_bot(zmin=1.0, noise=2.0)
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["tree_applied"] and r["tree_selected_q_index"] == 1 and r["tree_action"] == 0
    assert r["tree_override"] is False and r["tree_override_blocked"] is True
    assert r["tree_changed_action"] is False and played == r["admitted"][0]
    assert 0 < r["tree_depth_z"] < 1.0 and r["selected_index"] == r["admitted_indices"][0]
    # zmin = 0 on the same noise: any positive depth mean
    bot = _gate_bot(zmin=0.0, noise=2.0)
    assert bot.decide_play(copy.deepcopy(rnd), seat) == r["admitted"][1]
    assert bot.last_decision_record["tree_override"] is True
    # one visited world (sims = 2 over 2 contenders): no sd, PV stands -- at zmin 0 too
    for zmin in (1.0, 0.0):
        bot = _gate_bot(zmin=zmin, noise=0.0, sims=2)
        assert bot.decide_play(copy.deepcopy(rnd), seat) == r["admitted"][0]
        r1 = bot.last_decision_record
        assert r1["tree_worlds"] == 1 and r1["tree_override_blocked"] is True
        assert r1["tree_depth_se"] is None and r1["tree_depth_z"] == 0.0
        assert r1["tree_depth_delta"] == pytest.approx(0.1) and r1["tree_selected_q_index"] == 1


def test_selection_under_q_agreeing_with_pv_keeps_pv():
    rnd = state(); seat = rnd.turn
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0, eps=1.0), worlds=8)
    # binary-exact numbers: Q = 0.5 + 0 and 0.25 + 0.25 tie exactly at 0.5; the
    # argmax keeps the first, which is the PV decision
    craft(bot, flat([0.5, 0.25, -2.0, -2.0, -2.0, -2.0, -2.0, -2.0]),
          lambda a, w: np.tile([0.5, 0.5], (len(w), 1)))
    bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["tree_applied"]
    assert r["tree_selected_q_index"] == r["tree_pv_action"] == r["tree_action"] == 0
    assert not r["tree_override"] and not r["tree_override_blocked"]
    assert r["tree_depth_delta"] == 0.0
    # (iv) depth is against b, but serving's selection on Q still picks b: kept.
    # The rival gains 0.005 in every world (an infinite z), Q = 0.495 < 0.50.
    bot = _gate_bot(zmin=0.0, noise=0.0, gain=0.005)
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["tree_applied"] and r["tree_d_means"] == pytest.approx([0.0, 0.005])
    assert r["tree_selected_q_index"] == 0 and played == r["admitted"][0]
    assert not r["tree_override"] and not r["tree_override_blocked"]


def test_a_tiebreak_choice_is_not_reversed_by_its_v0_gap():
    """(ii) The #704 failure.  b is serving's points tie-break choice: a rival
    has the larger v0 mean (inside the tie-break epsilon) and b banks more
    points.  With EQUAL depth corrections the first gate overrode b on the v0
    gap alone; now serving's own selection runs on Q, applies the same
    tie-break, picks b again, and nothing is overridden."""
    rnd = state(); seat = rnd.turn
    means = [0.50, 0.49, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    points = [0, 10, 0, 0, 0, 0, 0, 0]

    def build(lookahead, zmin=0.0):
        bot = bot_of(PVTreeConfig(sims=64, zmin=zmin), worlds=8, tiebreak_points=True)
        craft(bot, flat(means), lookahead)
        craft_points(bot, points)
        return bot
    off = bot_of(None, worlds=8, tiebreak_points=True)
    craft(off, flat(means)); craft_points(off, points)
    b_action = off.decide_play(copy.deepcopy(rnd), seat)
    off_record = off.last_decision_record
    assert off_record["tiebreak_applied"] is True and off_record["tiebreak_near_set"] == [0, 1]
    # equal depth corrections (+0.03 for both): Q keeps the 0.01 gap, the tie-break keeps b
    bot = build(lambda a, w: np.tile([0.53, 0.52], (len(w), 1)))
    assert bot.decide_play(copy.deepcopy(rnd), seat) == b_action
    r = bot.last_decision_record
    assert r["admitted"][1] == b_action and r["tree_applied"] and r["tree_pv_action"] == 1
    assert r["tree_pv_tiebreak"] is True and r["tree_selected_q_index"] == 1
    assert not r["tree_override"] and not r["tree_override_blocked"] and not r["tree_changed_action"]
    # the record's tie-break fields still describe the PV decision, exactly as mode off
    for key in ("tiebreak_applied", "tiebreak_near_set", "tiebreak_points"):
        assert r[key] == off_record[key]
    # depth mildly AGAINST b (the rival +0.005 in every world): still inside the
    # tie-break epsilon on Q, so the tie-break keeps b
    bot = build(lambda a, w: np.tile([0.505, 0.49], (len(w), 1)))
    assert bot.decide_play(copy.deepcopy(rnd), seat) == b_action
    assert bot.last_decision_record["tree_selected_q_index"] == 1
    # depth CLEARLY for the rival (+0.10 +- 0.01): outside the epsilon on Q, selected, and
    # the depth evidence alone clears the gate -> override
    def strong(a, w):
        values = np.tile([0.60, 0.49], (len(w), 1))
        values[:, 0] += 0.01 * np.where(np.arange(len(w)) % 2, 1.0, -1.0)
        return values
    bot = build(strong, zmin=2.0)
    assert bot.decide_play(copy.deepcopy(rnd), seat) == bot.last_decision_record["admitted"][0]
    r = bot.last_decision_record
    assert r["tree_selected_q_index"] == 0 and r["tree_override"] is True
    assert r["tree_depth_delta"] == pytest.approx(0.10) and r["tree_depth_z"] > 2.0
    assert r["tiebreak_applied"] is True                      # still the PV decision's record
    # the tie-break's leaves are rebuilt once per (candidate, world), not twice
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0), worlds=8, tiebreak_points=True)
    craft(bot, flat(means), lambda a, w: np.tile([0.53, 0.52], (len(w), 1)))
    built = []
    real = pv.PVSearchBot._trick_points

    def counting(self, rnd_, seat_, hands, buried, action, world_index):
        built.append((tuple(action), world_index))
        return real(self, rnd_, seat_, hands, buried, action, world_index)
    pv.PVSearchBot._trick_points = counting
    try:
        bot.decide_play(copy.deepcopy(rnd), seat)
    finally:
        pv.PVSearchBot._trick_points = real
    assert len(built) == len(set(built)) == 2 * 8


def test_a_non_contender_selected_under_q_has_no_depth_evidence():
    rnd = state(); seat = rnd.turn
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0), worlds=8)
    # both contenders lose 0.2 at depth, so Q's argmax is candidate 2, which was
    # never looked at: b stands and the block is recorded
    craft(bot, flat([0.50, 0.49, 0.40, 0.0, 0.0, 0.0, 0.0, 0.0]),
          lambda a, w: np.tile([0.30, 0.29], (len(w), 1)))
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["tree_contenders"] == 2 and r["tree_selected_q_index"] == 2
    assert r["tree_override"] is False and r["tree_override_blocked"] is True
    assert played == r["admitted"][0] and r["tree_depth_delta"] == 0.0


def test_pv_tiebreak_choice_is_always_a_contender_and_the_reference():
    """With the points tie-break on, the PV decision b may not be the argmax of
    the means; it is still a contender (even under the cap) and the override is
    measured against it."""
    rnd = state(); seat = rnd.turn
    bot = bot_of(PVTreeConfig(sims=64, zmin=1.0), worlds=8, tiebreak_points=True)
    seen = {}

    def lookahead(actions, worlds):
        seen["actions"] = [list(a) for a in actions]
        return np.tile([0.5] * len(actions), (len(worlds), 1))
    # five within eps; serving's own selection decides b
    craft(bot, flat([0.50, 0.50, 0.50, 0.50, 0.495, 0.0, 0.0, 0.0]), lookahead)
    reference = bot_of(None, worlds=8, tiebreak_points=True)
    craft(reference, flat([0.50, 0.50, 0.50, 0.50, 0.495, 0.0, 0.0, 0.0]))
    b_action = reference.decide_play(copy.deepcopy(rnd), seat)
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["admitted"][r["tree_pv_action"]] == b_action and b_action in seen["actions"]
    assert len(seen["actions"]) == 4 and played == b_action
    assert r["tiebreak_near_set"] == reference.last_decision_record["tiebreak_near_set"]


# ------------------------------------------------------------- (e) pairing

def test_every_contender_is_evaluated_in_the_same_visited_worlds(monkeypatch):
    rnd = state(); seat = rnd.turn
    bot = bot_of(PVTreeConfig(sims=7, zmin=0.0), worlds=8)
    craft(bot, flat([0.50, 0.49, 0.48, 0.0, 0.0, 0.0, 0.0, 0.0]))
    sampled = {}
    real_worlds = bot._worlds

    def worlds(rnd_, seat_, check_budget=None):
        out = real_worlds(rnd_, seat_, check_budget)
        sampled["worlds"] = out[0]
        return out
    bot._worlds = worlds
    calls = []
    real = tree.afterstate

    def spy(rnd_, seat_, hands, buried, action, **kw):
        index = next(i for i, (h, _) in enumerate(sampled["worlds"]) if h is hands)
        calls.append((index, tuple(action)))
        assert kw == {"finish_trick": False}
        return real(rnd_, seat_, hands, buried, action, **kw)
    monkeypatch.setattr(tree, "afterstate", spy)
    bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    contenders = [tuple(r["admitted"][i]) for i in (0, 1, 2)]
    # 7 sims over 3 contenders = 2 worlds, the FIRST two, each contender once per world
    assert calls == [(w, a) for w in (0, 1) for a in contenders]
    assert r["tree_worlds"] == 2 and r["tree_evaluations"] == 6 and r["tree_contenders"] == 3
    # the depth correction is read against the SAME world's v0
    leaves = bot.evaluator.seen[-6:]
    deep = bot.evaluator.score(leaves, seat).reshape(2, 3)
    d = deep - np.array([[0.50, 0.49, 0.48]] * 2)
    assert r["tree_mean_abs_d"] == pytest.approx(np.abs(d).mean())
    q = np.array([0.50, 0.49, 0.48]) + d.mean(axis=0)
    assert r["tree_selected_q_index"] == int(np.argmax(q))


# ------------------------------------------------------------- (f) the lookahead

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


def test_each_continuation_mode_on_a_hand_built_position():
    """``predict`` gives every card its index as log-odds (S 0-12, H 13-25,
    D 26-38, C 39-51 by rank 2..A).  Seat 1 leads D8.  In EVERY mode the policy
    finishes that trick:
      seat 2 (void in diamonds: SQ SA C2) plays C2 (39 > 12 > 10) and ruffs;
      seat 3 must follow D5; seat 0 (void: D2 S2 D2) plays D2 (26 > 0);
      C2 was the first rank-2 trump, so seat 2 wins.
    ``trick`` reads the value head there (13 tricks, seat 2 to lead).
    ``policy``: seat 2 leads its best single-component lead by MEAN log-odds,
      SA (12) over SQ (10) -- never the throw [SA SQ], whose SUM (22) the first
      design preferred and the engine refused; seat 3 (no trump) plays HQ
      (23 > 16); seat 0 plays D2 (26 > 0); seat 1 must follow trump with C2;
      seat 0's D2 wins.
    ``trick-next-heuristic``: seat 2's lead is the heuristic's on that boundary
      position; the three follows are the policy's."""
    rnd = endgame(3); seat = rnd.turn
    assert seat == 1 and len(rnd.history) == 12
    assert sorted(rnd.hands[1]) == ["C2", "D8", "DQ"] and sorted(rnd.hands[2]) == ["C2", "SA", "SQ"]
    assert (CARD_INDEX["C2"], CARD_INDEX["SA"], CARD_INDEX["SQ"], CARD_INDEX["D2"],
            CARD_INDEX["S2"], CARD_INDEX["HQ"], CARD_INDEX["H5"]) == (39, 12, 10, 26, 0, 23, 16)
    world = ([list(h) for h in rnd.hands], list(rnd.buried))
    first = [(1, ["D8"]), (2, ["C2"]), (3, ["D5"]), (0, ["D2"])]

    # -- trick (the default)
    bot = bot_of(PVTreeConfig(sims=8), worlds=2)
    assert bot.tree_config.cont == "trick"
    values, stats = bot._tree_lookahead(rnd, seat, [["D8"]], [world])
    leaf, = bot.evaluator.seen
    assert values.shape == (1, 1) and values[0, 0] == bot.evaluator.score([leaf], seat)[0]
    assert len(leaf.history) == 13 and leaf.phase == "play" and leaf.turn == 2
    assert not leaf.trick.plays                                  # a trick boundary, nothing led
    assert plays_of(leaf.history[12]) == first and leaf.history[12].winner == 2
    assert stats == {"tree_policy_rows": 2, "tree_forced_plays": 1, "tree_multi_leads": 0,
                     "tree_terminal_leaves": 0, "tree_value_batches": 1}
    assert len(rnd.history) == 12 and sorted(rnd.hands[1]) == ["C2", "D8", "DQ"]   # root untouched
    # serving's own leaf finishes the same trick with the heuristic
    served = afterstate(rnd, seat, world[0], world[1], ["D8"], finish_trick=True)
    assert len(served.history) == 13 and plays_of(served.history[12])[0] == first[0]

    # -- policy
    bot = bot_of(PVTreeConfig(sims=8, cont="policy"), worlds=2)
    values, stats = bot._tree_lookahead(rnd, seat, [["D8"]], [world])
    leaf, = bot.evaluator.seen
    assert len(leaf.history) == 14 and leaf.turn == 0 and not leaf.trick.plays
    assert plays_of(leaf.history[12]) == first
    assert plays_of(leaf.history[13]) == [(2, ["SA"]), (3, ["HQ"]), (0, ["D2"]), (1, ["C2"])]
    assert leaf.history[13].winner == 0
    assert [sorted(h) for h in leaf.hands] == [["S2"], ["DQ"], ["SQ"], ["H5"]]
    # seats 2, 0 (trick 13) and 2, 3, 0 (trick 14) chose by the model; D5 and C2 were forced
    assert stats == {"tree_policy_rows": 5, "tree_forced_plays": 2, "tree_multi_leads": 0,
                     "tree_terminal_leaves": 0, "tree_value_batches": 1}

    # -- trick-next-heuristic
    bot = bot_of(PVTreeConfig(sims=8, cont="trick-next-heuristic"), worlds=2)
    boundary = bot_of(PVTreeConfig(sims=8), worlds=2)
    boundary._tree_lookahead(rnd, seat, [["D8"]], [world])
    at_boundary, = boundary.evaluator.seen
    lead = HeuristicBot().decide_play(copy.deepcopy(at_boundary), 2)
    assert len(lead) == 1 and lead[0] in ("SA", "SQ")
    values, stats = bot._tree_lookahead(rnd, seat, [["D8"]], [world])
    leaf, = bot.evaluator.seen
    assert len(leaf.history) == 14 and not leaf.trick.plays
    assert plays_of(leaf.history[12]) == first
    assert plays_of(leaf.history[13]) == [(2, lead), (3, ["HQ"]), (0, ["D2"]), (1, ["C2"])]
    # the heuristic's lead costs no model row: seats 2, 0 then 3, 0
    assert stats["tree_policy_rows"] == 4 and stats["tree_forced_plays"] == 2


def test_trick_mode_skips_when_the_root_seat_plays_last():
    """The root seat's play completes the trick: ``trick`` has nothing to look
    ahead (d = 0), the tree is skipped and counted; the two modes that play a
    further trick still run."""
    rnd = walk(state(), 3); seat = rnd.turn
    assert len(rnd.trick.plays) == 3
    means = [0.5, 0.49, 0.48, -1.0, -1.0, -1.0, -1.0, -1.0]
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0), worlds=4)
    craft(bot, flat(means))
    bot._tree_lookahead = lambda *a, **k: pytest.fail("the lookahead must not run")
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["tree_skipped"] == "last-seat" and r["tree_applied"] is False
    assert r["tree_contenders"] >= 2 and r["tree_worlds"] == 0 and r["tree_d_means"] == []
    assert r["tree_action"] == r["tree_pv_action"] and played == r["admitted"][r["tree_pv_action"]]
    greedy = bot_of(PVTreeConfig(sims=64, zmin=0.0, cont="trick-greedy"), worlds=4)
    craft(greedy, flat(means))
    greedy._tree_lookahead = lambda *a, **k: pytest.fail("the lookahead must not run")
    assert greedy.decide_play(copy.deepcopy(rnd), seat) == played
    assert greedy.last_decision_record["tree_skipped"] == "last-seat"
    # with a single contender the reason recorded is the general one
    bot = bot_of(PVTreeConfig(sims=64), worlds=4)
    craft(bot, flat([0.5, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1]))
    bot.decide_play(copy.deepcopy(rnd), seat)
    assert bot.last_decision_record["tree_skipped"] == "single"
    for cont in ("trick-next-heuristic", "policy"):
        bot = bot_of(PVTreeConfig(sims=64, zmin=0.0, cont=cont), worlds=4)
        craft(bot, flat(means))
        bot.decide_play(copy.deepcopy(rnd), seat)
        r = bot.last_decision_record
        assert r["tree_skipped"] in ("", "refused") and r["tree_cont"] == cont
        if r["tree_applied"]:
            assert len(r["tree_d_means"]) == r["tree_contenders"]
    # second or third to play: ``trick`` runs
    rnd = state()
    while not (len(rnd.trick.plays) in (1, 2)
               and len(enumerate_legal(rnd, rnd.turn, cap=4000).actions) >= 3):
        walk(rnd, 1)
    seat = rnd.turn
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0), worlds=4)
    craft(bot, flat(means))
    bot.decide_play(copy.deepcopy(rnd), seat)
    assert bot.last_decision_record["tree_applied"] is True


class ThrowingHeuristic:
    """Leads the whole hand of the leader's longest suit (a throw); follows as
    the real heuristic."""

    def decide_play(self, rnd, seat):
        if rnd.trick.plays:
            return HeuristicBot().decide_play(rnd, seat)
        groups = {}
        for card in rnd.hands[seat]:
            groups.setdefault(rnd.ordering.eff_suit(card), []).append(card)
        return max(groups.values(), key=len)


def test_a_refused_continuation_lead_raises_and_the_decision_plays_pv(monkeypatch):
    """A continuation action the engine does not accept as submitted is never
    priced: the lookahead raises, and inside a decision the tree is skipped for
    the PV decision with ``tree_skipped == "refused"``."""
    rnd = walk(state(), 8); seat = rnd.turn
    monkeypatch.setattr(tree, "default_finisher", ThrowingHeuristic)
    bot = bot_of(PVTreeConfig(sims=8, cont="trick-next-heuristic"), worlds=6, seed=3)
    worlds, _ = bot._worlds(rnd, seat)
    actions = enumerate_legal(rnd, seat, cap=4000).actions[:2]
    with pytest.raises(tree.PVTreeContinuationRefused):
        bot._tree_lookahead(rnd, seat, actions, worlds)
    assert bot.evaluator.seen == []                    # nothing was priced
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0, cont="trick-next-heuristic"), worlds=6, budget=1e9)
    craft(bot, flat([0.5, 0.49, -1.0, -1.0, -1.0, -1.0, -1.0, -1.0]))
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["schema"] == pv.RECORD_SCHEMA and r["tree_skipped"] == "refused"
    assert r["tree_applied"] is False and "tree_error" not in r
    assert played == r["admitted"][r["tree_pv_action"]] == r["admitted"][0]
    # the policy modes cannot be refused: every policy lead is one component, on
    # whole deals of random play with input-dependent log-odds
    monkeypatch.undo()
    for cont in ("trick", "policy"):
        bot = bot_of(PVTreeConfig(sims=8, cont=cont), worlds=4, seed=3, policy=predict_x)
        rng = random.Random(11)
        rnd = deal(71301)
        evaluated = 0
        while rnd.phase == "play":
            seat = rnd.turn
            legal = enumerate_legal(rnd, seat, cap=200).actions
            worlds, _ = bot._worlds(rnd, seat)
            values, stats = bot._tree_lookahead(rnd, seat, legal[:2], worlds)   # never raises
            evaluated += values.size
            for leaf in bot.evaluator.seen[-values.size:]:
                for trick in leaf.history[len(rnd.history) + 1:]:
                    assert len(decompose(trick.plays[0].cards, rnd.ordering).components) == 1
            rnd.play(seat, list(rng.choice(legal)))
        assert evaluated > 200


def test_follow_choice_is_the_admissions_scoring_path_from_the_acting_seat():
    """For a clone mid-trick the chosen action is the argmax of serving's own
    `scores` for THAT seat on the clone's own world (first maximum).  A lead
    (``policy`` mode) is the first maximum of the MEAN of those card log-odds
    over the single-component leads."""
    rnd = walk(state(), 9)
    bot = bot_of(PVTreeConfig(sims=8, cont="policy"), worlds=2, policy=predict_x)
    follows = leads = 0
    for _ in range(14):
        seat = rnd.turn
        clone = copy.deepcopy(rnd)
        (choice,), rows = bot._tree_policy_choices([clone])
        legal = enumerate_legal(clone, seat, cap=bot.cap).actions
        if clone.trick.plays:
            scores = bot.scores(clone, seat, legal, [(clone.hands, clone.buried)])[0]
            follows += len(legal) > 1
        else:
            legal = [a for a in legal if len(decompose(a, clone.ordering).components) == 1]
            scores = bot.scores(clone, seat, legal, [(clone.hands, clone.buried)])[0] \
                / np.array([len(a) for a in legal])
            leads += 1
        assert choice == list(legal[int(np.argmax(scores))])
        assert rows == (len(legal) > 1)
        walk(rnd, 1)
    assert follows >= 6 and leads >= 3
    # batched == one at a time (the batch does not leak between clones)
    clones = [walk(copy.deepcopy(state()), n) for n in (3, 4, 5, 8, 9, 10)]
    together, _ = bot._tree_policy_choices(clones)
    assert together == [bot._tree_policy_choices([c])[0][0] for c in clones]


def test_policy_choice_equals_the_enumerated_reference(monkeypatch):
    """`_tree_top_action` against the reference on states reached by RANDOM
    legal play (multi-card leads, short and void follows all occur), with
    random real-valued log-odds (the closed form decides the short follows) and
    with integer log-odds full of ties (the enumeration decides).  Follows: the
    first maximum of the summed log-odds over `enumerate_legal`.  Leads: the
    first maximum of the MEAN log-odds over the single-component leads, which
    are exactly `enumerate_legal`'s one-component actions in its order."""
    used = {"fill": 0, "none": 0}
    real_fill = tree.top_fill

    def fill(*args):
        out = real_fill(*args)
        used["fill" if out is not None else "none"] += 1
        return out
    monkeypatch.setattr(tree, "top_fill", fill)
    bot = bot_of(PVTreeConfig(sims=8, cont="policy"), worlds=2)
    rng = random.Random(7)
    nprng = np.random.default_rng(7)
    checked = multi = capped = leads = 0
    for deal_seed in (71201, 71202, 71203, 71204):
        rnd = deal(deal_seed)
        while rnd.phase == "play":
            seat = rnd.turn
            legal = enumerate_legal(rnd, seat, cap=bot.cap)
            capped += not legal.complete
            listing = [list(a) for a in legal.actions]
            if not rnd.trick.plays:
                listing = [a for a in listing
                           if len(decompose(a, rnd.ordering).components) == 1]
                assert tree.single_component_leads(rnd.hands[seat], rnd.ordering) == listing
                leads += 1
            assert bot._tree_legal(rnd, seat, None)[0] == listing
            weights = np.zeros((len(listing), 54))
            for i, action in enumerate(listing):
                for card in action:
                    weights[i, CARD_INDEX[card]] += 1 if rnd.trick.plays else 1 / len(action)
            rows = [nprng.normal(size=54), nprng.normal(size=54) - 1.5,
                    np.arange(54, dtype=np.float64), np.zeros(54),
                    np.round(nprng.normal(size=54))]
            for row in rows:
                want = listing[int(np.argmax(weights @ row))]
                assert bot._tree_top_action(rnd, seat, row) == want
                assert bot._tree_top_action(rnd, seat, row, {}) == want
                checked += 1
            forced = bot._tree_forced(rnd, seat, {})
            assert forced == (listing[0] if len(listing) == 1 else None)
            action = rng.choice(legal.actions[:200])
            multi += len(action) > 1 and not rnd.trick.plays
            rnd.play(seat, list(action))
    assert checked > 1000 and multi > 20 and capped > 0 and leads > 40
    assert used["fill"] > 100 and used["none"] > 100


@pytest.mark.parametrize("cont", ["trick", "policy", "trick-greedy"])
def test_the_legal_set_cache_changes_nothing(cont):
    """Within a decision the legal set is cached per (hand, lead); the lookahead
    with the cache equals the lookahead that enumerates every time."""
    for plays in (0, 9, 22, 35):
        rnd = walk(state(), plays); seat = rnd.turn
        bot = bot_of(PVTreeConfig(sims=8, cont=cont), worlds=6, seed=3, policy=predict_x)
        worlds, _ = bot._worlds(rnd, seat)
        actions = enumerate_legal(rnd, seat, cap=4000).actions[:3]
        cached, stats = bot._tree_lookahead(rnd, seat, actions, worlds)
        plain = bot_of(PVTreeConfig(sims=8, cont=cont), worlds=6, seed=3, policy=predict_x)
        real = plain._tree_legal
        plain._tree_legal = lambda clone, seat_, cache: real(clone, seat_, None)
        uncached, stats2 = plain._tree_lookahead(rnd, seat, actions, worlds)
        assert np.array_equal(cached, uncached) and stats == stats2
        assert [[(p.seat, p.cards) for t in leaf.history for p in t.plays]
                for leaf in bot.evaluator.seen] == \
            [[(p.seat, p.cards) for t in leaf.history for p in t.plays]
             for leaf in plain.evaluator.seen]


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


def test_trick_greedy_picks_the_value_preferred_reply_the_heuristic_misses():
    """Seat 1 leads D8 (hands [D2 S2 D2] [DQ D8 C2] [SQ SA C2] [HQ D5 H5]).
    Seat 2 is void in diamonds; the heuristic follows SQ and the policy's top
    follow is C2 (39).  The value head (for seat 2's team) prefers the position
    in which seat 2 has played SA, so the greedy reply is SA -- neither the
    heuristic's nor the policy's.  Seat 3 must follow D5; seat 0 (D2 or S2, the
    value indifferent) keeps the policy order: D2."""
    rnd = endgame(3); seat = rnd.turn
    world = ([list(h) for h in rnd.hands], list(rnd.buried))
    assert HeuristicBot().decide_play(
        afterstate(rnd, seat, world[0], world[1], ["D8"]), 2) == ["SQ"]
    evaluator = TeamEvaluator(lambda leaf: 1.0 if "SA" not in leaf.hands[2] else 0.0)
    assert not rnd.is_attacker(2) and not rnd.is_attacker(0) and rnd.is_attacker(1)
    bot = bot_of(PVTreeConfig(sims=8, cont="trick-greedy"), worlds=2, evaluator=evaluator)
    captured = []
    real = bot._tree_values

    def values(leaves, seat_, gate=None):
        captured.append((seat_, list(leaves)))
        return real(leaves, seat_, gate)
    bot._tree_values = values
    out, stats = bot._tree_lookahead(rnd, seat, [["D8"]], [world])
    # seat 2 valued C2, SA, SQ (policy order; the heuristic's SQ is already among
    # them) from ITS team; seat 0 valued D2, S2; the leaf from the ROOT seat's team
    assert [(s_, len(l)) for s_, l in captured] == [(2, 3), (0, 2), (1, 1)]
    assert [[p.cards for p in leaf.history[12].plays][1] for leaf in captured[0][1]] == \
        [["C2"], ["SA"], ["SQ"]]
    leaf, = captured[-1][1]
    assert plays_of(leaf.history[12]) == [(1, ["D8"]), (2, ["SA"]), (3, ["D5"]), (0, ["D2"])]
    assert len(leaf.history) == 13 and not leaf.trick.plays
    # the root seat (1) is on the other team: its value of that leaf is -1
    assert out.shape == (1, 1) and out[0, 0] == -1.0
    assert stats == {"tree_policy_rows": 2, "tree_forced_plays": 1, "tree_multi_leads": 0,
                     "tree_terminal_leaves": 0, "tree_value_batches": 3,
                     "tree_reply_plays": 3, "tree_reply_evaluations": 5,
                     "tree_reply_differs_heuristic": 1, "tree_reply_differs_policy": 1}
    assert len(rnd.history) == 12 and sorted(rnd.hands[1]) == ["C2", "D8", "DQ"]   # root untouched


def test_trick_greedy_values_each_reply_from_the_replying_seats_team():
    """Seat 0 (banker) leads D2 from [S2 D2]; seat 1 must follow C2; seat 2
    (partner: SA C2) and seat 3 (opponent: HQ H5, void in trump) choose.
    f = 1 when seat 3 has shed HQ, + 0.5 when seat 2 still holds SA, valued
    for the banker's team.  The PARTNER maximises f: it keeps SA and plays C2
    (the heuristic plays SA).  The OPPONENT minimises f: it keeps HQ and plays
    H5 (the heuristic and the policy both play HQ).  A root-perspective sign
    for seat 3 would have chosen HQ."""
    rnd = endgame(2); seat = rnd.turn
    assert seat == 0 and rnd.is_attacker(3) and not rnd.is_attacker(2)
    world = ([list(h) for h in rnd.hands], list(rnd.buried))

    def f(leaf):
        return 1.0 * ("HQ" not in leaf.hands[3]) + 0.5 * ("SA" in leaf.hands[2])
    walked = afterstate(rnd, seat, world[0], world[1], ["D2"])
    h = HeuristicBot()
    walked.play(1, h.decide_play(walked, 1))
    assert h.decide_play(walked, 2) == ["SA"]
    walked.play(2, ["C2"])
    assert h.decide_play(walked, 3) == ["HQ"]
    bot = bot_of(PVTreeConfig(sims=8, cont="trick-greedy"), worlds=2, evaluator=TeamEvaluator(f))
    out, stats = bot._tree_lookahead(rnd, seat, [["D2"]], [world])
    assert [c[0] for c in bot.evaluator.calls] == [2, 3, 0]       # each reply from its own seat
    assert out[0, 0] == 0.5                                       # SA kept, HQ kept, root's team
    assert stats["tree_reply_plays"] == 3 and stats["tree_reply_evaluations"] == 4
    assert stats["tree_reply_differs_heuristic"] == 2 and stats["tree_reply_differs_policy"] == 1
    # R = 1: the candidates are the policy's top follow and the heuristic's
    one = bot_of(PVTreeConfig(sims=8, cont="trick-greedy", reply_candidates=1), worlds=2,
                 evaluator=TeamEvaluator(f))
    out1, stats1 = one._tree_lookahead(rnd, seat, [["D2"]], [world])
    # seat 2: {C2 (policy), SA (heuristic)} -> C2; seat 3: policy top == heuristic == HQ, no choice
    assert stats1["tree_reply_evaluations"] == 2 and out1[0, 0] == 1.5
    assert stats1["tree_reply_differs_heuristic"] == 1 and stats1["tree_reply_differs_policy"] == 0


def test_trick_greedy_decisions_are_deterministic_and_recorded():
    rnd = walk(state(), 9); seat = rnd.turn
    records = []
    for _ in range(2):
        bot = bot_of(PVTreeConfig(sims=64, zmin=0.0, eps=10.0, cont="trick-greedy"), worlds=6,
                     seed=5, policy=predict_x, **RELEASE38_RULES)
        played = bot.decide_play(copy.deepcopy(rnd), seat)
        record = dict(bot.last_decision_record)
        assert record["tree_applied"] and record["tree_cont"] == "trick-greedy"
        assert record["tree_reply_plays"] > 0 and record["tree_reply_evaluations"] > 0
        assert record["tree_reply_evaluations"] <= 5 * record["tree_reply_plays"]
        record.pop("seconds"); record.pop("tree_seconds")
        records.append((played, record))
    assert records[0] == records[1]
    # a budget abort inside the greedy lookahead plays PV like every other mode
    off = bot_of(None, worlds=6, seed=5, policy=predict_x, **RELEASE38_RULES)
    pv_action = off.decide_play(copy.deepcopy(rnd), seat)
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0, eps=10.0, cont="trick-greedy"), worlds=6,
                 seed=5, policy=predict_x, budget=1e9, **RELEASE38_RULES)

    def expired():
        def gate():
            raise tree.PVTreeBudgetExceeded("test")
        return gate
    bot._tree_gate = expired
    assert bot.decide_play(copy.deepcopy(rnd), seat) == pv_action
    assert bot.last_decision_record["tree_skipped"] == "budget"


def test_trick_mode_d_is_policy_finish_minus_heuristic_finish():
    """In ``trick`` mode a lookahead whose policy follows are the heuristic's
    reaches serving's own leaf, so d is exactly 0 there; ``tree_d_nonzero``
    counts the lookaheads that reached a different leaf."""
    rnd = walk(state(), 9); seat = rnd.turn
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0, eps=10.0), worlds=6, seed=3)
    bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["tree_applied"] and r["tree_cont"] == "trick"
    d = bot._tree_last_d
    assert d.shape == (r["tree_worlds"], r["tree_contenders"])
    assert r["tree_d_nonzero"] == int((np.abs(d) > 1e-6).sum())
    assert r["tree_d_means"] == [float(v) for v in d.mean(axis=0)]
    # recompute both finishes for every cell
    worlds, _ = bot_of(None, worlds=6, seed=3)._worlds(rnd, seat)
    contenders = [r["admitted"][i] for i in range(len(r["admitted"]))][:r["tree_contenders"]]
    same = differ = 0
    spare = bot_of(PVTreeConfig(sims=8), worlds=6, seed=3)
    for w, (hands, buried) in enumerate(worlds[:r["tree_worlds"]]):
        for a, action in enumerate(contenders):
            heuristic = afterstate(rnd, seat, hands, buried, action, finish_trick=True)
            spare.evaluator.seen.clear()
            spare._tree_lookahead(rnd, seat, [action], [(hands, buried)])
            policy, = spare.evaluator.seen
            # the same position (what the value head reads) <=> d == 0 exactly
            if (policy.hands, policy.attacker_points, policy.turn) == \
                    (heuristic.hands, heuristic.attacker_points, heuristic.turn):
                assert d[w, a] == 0.0
                same += 1
            else:
                assert d[w, a] != 0.0
                differ += 1
    assert same + differ == d.size and differ == r["tree_d_nonzero"]
    assert same > 0 and differ > 0


@pytest.mark.parametrize("cont", ["policy", "trick-next-heuristic"])
def test_terminal_leaves_stop_the_lookahead_and_reach_the_evaluator_as_round_end(cont):
    rnd = endgame(2); seat = rnd.turn
    assert seat == 0 and sorted(rnd.hands[0]) == ["D2", "S2"]
    bot = bot_of(PVTreeConfig(sims=8, cont=cont), worlds=2)
    world = ([list(h) for h in rnd.hands], list(rnd.buried))
    values, stats = bot._tree_lookahead(rnd, seat, [["D2"], ["S2"]], [world])
    assert values.shape == (1, 2)
    assert [leaf.phase for leaf in bot.evaluator.seen] == ["round_end", "round_end"]
    assert all(len(leaf.history) == 15 and not any(leaf.hands) for leaf in bot.evaluator.seen)
    assert stats["tree_terminal_leaves"] == 2
    # a whole decision at the last trick but one runs through the same path
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0, eps=10.0, cont=cont), worlds=4)
    bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["tree_applied"] and r["tree_terminal_leaves"] == r["tree_evaluations"] > 0
    # ``trick`` stops one trick earlier: one card each, not terminal
    bot = bot_of(PVTreeConfig(sims=8), worlds=2)
    bot._tree_lookahead(rnd, seat, [["D2"]], [world])
    leaf, = bot.evaluator.seen
    assert leaf.phase == "play" and len(leaf.history) == 14


# ------------------------------------------------------------- (g) budget, errors

def test_budget_skip_when_the_pv_pass_used_the_trees_share(monkeypatch):
    rnd = state(); seat = rnd.turn
    clock = [0.0]
    monkeypatch.setattr(pv.time, "perf_counter", lambda: clock[0])
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0), worlds=8, budget=10.0)
    means = [0.50, 0.49, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]

    def slow(actions, worlds):
        clock[0] += 6.0                       # 60% of the budget > budget_fraction 0.5
        return flat(means)(actions, worlds)
    craft(bot, slow, lambda a, w: pytest.fail("the lookahead must not run"))
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["schema"] == pv.RECORD_SCHEMA and r["work_complete"] is True      # not a fallback
    assert r["tree_skipped"] == "budget" and r["tree_skipped_budget"] is True
    assert r["tree_applied"] is False and r["tree_action"] == r["tree_pv_action"] == 0
    assert played == r["admitted"][0]
    # under the fraction the tree runs
    clock[0] = 0.0
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0), worlds=8, budget=10.0)
    craft(bot, flat(means), lambda a, w: np.tile([0.5, 0.9], (len(w), 1)))
    assert bot.decide_play(copy.deepcopy(rnd), seat) == r["admitted"][1]
    assert bot.last_decision_record["tree_skipped_budget"] is False


def test_tree_that_would_overrun_abandons_itself_for_the_pv_decision(monkeypatch):
    """The real lookahead under a mocked clock: every policy forward costs 3 s
    of a 10 s budget, so the stop fraction (0.8) is reached inside the tree.
    Nothing of the partial tree is used: the PV decision is played with an
    ordinary record, and the sampler stream is the mode-off bot's."""
    rnd = state(); seat = rnd.turn
    clock = [0.0]
    monkeypatch.setattr(pv.time, "perf_counter", lambda: clock[0])
    calls = []

    def slow_predict(X):
        if calls:                 # the first call is the admission's own forward
            clock[0] += 3.0
        calls.append(len(X))
        return predict(X)
    bot = bot_of(PVTreeConfig(sims=64, zmin=0.0), worlds=8, budget=10.0, policy=slow_predict)
    craft(bot, flat([0.50, 0.49, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]))
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["schema"] == pv.RECORD_SCHEMA and r["tree_skipped"] == "budget"
    assert r["tree_skipped_budget"] is True and r["tree_applied"] is False
    assert r["tree_worlds"] == 0 and played == r["admitted"][0]
    assert 3 <= len(calls) <= 4 and clock[0] <= 9.0          # stopped at the first boundary >= 8 s
    off = bot_of(None, worlds=8, budget=10.0)
    craft(off, flat([0.50, 0.49, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]))
    clock[0] = 0.0
    assert off.decide_play(copy.deepcopy(rnd), seat) == played
    assert off.sampler.rng.getstate() == bot.sampler.rng.getstate()
    # no serving budget: no gate, the tree completes whatever the clock says
    clock[0] = 0.0; calls.clear()
    free = bot_of(PVTreeConfig(sims=64, zmin=0.0), worlds=8, policy=slow_predict)
    craft(free, flat([0.50, 0.49, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]))
    free.decide_play(copy.deepcopy(rnd), seat)
    assert free.last_decision_record["tree_applied"] is True


def test_an_error_inside_the_tree_keeps_the_pv_decision_and_is_labelled():
    rnd = state(); seat = rnd.turn
    bot = bot_of(PVTreeConfig(sims=64), worlds=8, budget=1e9)
    craft(bot, flat([0.50, 0.49, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]))

    def broken(*args, **kwargs):
        raise RuntimeError("boom")
    bot._tree_lookahead = broken
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["schema"] == pv.RECORD_SCHEMA and played == r["admitted"][0]
    assert r["tree_skipped"] == "error" and r["tree_error"] == "RuntimeError"
    assert r["tree_applied"] is False and r["tree_skipped_budget"] is False


def test_an_expired_serving_budget_is_still_servings_anchor_fallback():
    rnd = state(); seat = rnd.turn
    bot = bot_of(PVTreeConfig(sims=64), worlds=8, budget=1e-9)
    before = bot.sampler.rng.getstate()
    played = bot.decide_play(copy.deepcopy(rnd), seat)
    r = bot.last_decision_record
    assert r["schema"] == pv.FALLBACK_SCHEMA and r["reason"] == "budget"
    assert played == HeuristicBot().decide_play(copy.deepcopy(rnd), seat)
    assert bot.sampler.rng.getstate() == before and not any(k.startswith("tree_") for k in r)


# ------------------------------------------------------------- (h) telemetry

@pytest.mark.parametrize("mode", ["override", "blocked", "sims0", "error"])
def test_trace_keeps_pv_cards_and_explicit_noncontiguous_depth_columns(mode):
    from shengji.train.search_screen import TimedPolicy

    rnd = state(); seat = rnd.turn
    bot = bot_of(PVTreeConfig(sims=0 if mode == "sims0" else 64, zmin=1.0), worlds=8)

    def lookahead(actions, worlds):
        if mode == "error":
            raise ValueError("synthetic continuation failure")
        deep = np.tile([0.50, 0.59], (len(worlds), 1))
        if mode == "blocked":
            deep[:, 1] += np.where(np.arange(len(worlds)) % 2, 2.0, -2.0)
        return deep

    craft(bot, flat([0.50, 0.0, 0.49, 0.0, 0.0, 0.0, 0.0, 0.0]), lookahead)
    timed = TimedPolicy(bot)
    played = timed.decide_play(copy.deepcopy(rnd), seat)
    record = bot.last_decision_record
    trace, = timed.decisions
    assert json.loads(trace["tree_pv_cards_json"]) == record["admitted"][0]
    assert trace["played"] == played
    assert "admitted" not in trace
    assert trace["tree_contender_indices"] == record["tree_contender_indices"]
    if mode in ("override", "blocked"):
        assert trace["tree_contender_indices"] == [0, 2]
        assert len(trace["tree_d_means"]) == 2
        assert trace["tree_selected_q_index"] == 2
        assert trace["tree_changed_action"] is (mode == "override")
    else:
        assert trace["tree_contender_indices"] == trace["tree_d_means"] == []
        assert played == json.loads(trace["tree_pv_cards_json"])


def test_tree_fields_are_scalars_and_survive_the_screen_trace_filter():
    try:      # the screen module needs torch; the scalar contract is checked without it
        from shengji.train.search_screen import trace_fields
    except ImportError:
        def trace_fields(record):
            return {k: v for k, v in record.items()
                    if isinstance(v, (str, int, float, bool, type(None)))}
    rnd = state(); seat = rnd.turn
    for bot in (_gate_bot(1.0, 0.05), _gate_bot(1.0, 2.0), _gate_bot(1.0, 0.0, sims=2),
                bot_of(PVTreeConfig(sims=0)), bot_of(PVTreeConfig(sims=64), **RELEASE38_RULES)):
        bot.decide_play(copy.deepcopy(rnd), seat)
        record = bot.last_decision_record
        assert TREE_KEYS <= set(record)
        kept = trace_fields(record)
        for key in TREE_KEYS:
            assert isinstance(record[key], (str, int, float, bool, type(None))), key
            assert key in kept and kept[key] == record[key]
        assert type(record["tree_applied"]) is bool and type(record["tree_override"]) is bool
        # the one list field is short and numeric, so the filter keeps it whole
        assert kept.get("tree_d_means", record["tree_d_means"]) == record["tree_d_means"]
        assert len(record["tree_d_means"]) in (0, record["tree_contenders"])
        assert record["tree_seconds"] >= 0.0
    # mode off: no tree key at all
    off = bot_of(None, **RELEASE38_RULES)
    off.decide_play(copy.deepcopy(rnd), seat)
    assert not any(k.startswith("tree_") for k in off.last_decision_record)


# ------------------------------------------------------------- (i) determinism

def test_fixed_seed_decisions_and_records_are_reproducible():
    rnd = walk(state(), 8); seat = rnd.turn
    records = []
    for _ in range(2):
        bot = bot_of(PVTreeConfig(sims=64, zmin=0.0, eps=1.0), worlds=8, seed=5,
                     policy=predict_x, **RELEASE38_RULES)
        played = [bot.decide_play(copy.deepcopy(rnd), seat) for _ in range(2)]
        record = dict(bot.last_decision_record)
        assert record["tree_applied"] is True
        record.pop("seconds"); record.pop("tree_seconds")
        records.append((played, record))
    assert records[0] == records[1]
    # the bot survives the server's snapshot (deepcopy) and the screen's pickle
    bot = bot_of(PVTreeConfig(sims=16), worlds=4, seed=5)
    bot.decide_play(copy.deepcopy(rnd), seat)
    twin = copy.deepcopy(bot)
    assert twin.decide_play(copy.deepcopy(rnd), seat) == bot.decide_play(copy.deepcopy(rnd), seat)
    state_ = pickle.loads(pickle.dumps({k: v for k, v in vars(bot).items()
                                        if k not in ("evaluator", "predict")}))
    assert state_["config"].tree == PVTreeConfig(sims=16)


# ------------------------------------------------------------- (j) the real package

from test_pv_search_serving import package  # noqa: E402,F401  (module fixture; needs torch)


def test_registered_tree_bot_on_a_real_package_plays_a_whole_deal(package):
    path, sha = package
    small = dict(worlds=6, candidates=4, cap=400, batch_size=16, bury_arm="hybrid",
                 serving_budget_seconds=60.0, bury_serving_budget_seconds=60.0, **RELEASE38_RULES)
    off_name, = pv.pv_registry_entries(path, sha256=sha, **small)
    entries = pv.pv_registry_entries(
        path, sha256=sha, tree=PVTreeConfig(sims=12, zmin=0.0, eps=10.0, cont="policy"), **small)
    (name, factory), = entries.items()
    assert "-ts12-tcp-te10-tz0-r" in name and name != off_name
    (zero_name, zero_factory), = pv.pv_registry_entries(
        path, sha256=sha, tree=PVTreeConfig(sims=0), **small).items()
    off_factory = pv.pv_registry_entries(path, sha256=sha, **small)[off_name]
    rnd = deal(71090)
    bots = [factory(seed=40 + s) for s in range(4)]
    zeros = [zero_factory(seed=40 + s) for s in range(4)]
    offs = [off_factory(seed=40 + s) for s in range(4)]
    assert type(bots[0]) is tree.PVTreeSearchBuryBot and bots[0].policy_name == name
    assert type(offs[0]) is pv.PVSearchBuryBot and type(zeros[0]) is tree.PVTreeSearchBuryBot
    assert bots[0].bury_recipe_identity["play_policy"] in name
    applied = terminal = changed = 0
    while rnd.phase == "play":
        seat = rnd.turn
        action = bots[seat].decide_play(copy.deepcopy(rnd), seat)
        record = bots[seat].last_decision_record
        assert record["schema"] == pv.RECORD_SCHEMA and TREE_KEYS <= set(record)
        assert "tree_error" not in record and record["tree_skipped"] in ("", "single")
        a_off = offs[seat].decide_play(copy.deepcopy(rnd), seat)
        assert zeros[seat].decide_play(copy.deepcopy(rnd), seat) == a_off
        assert strip(zeros[seat].last_decision_record) == \
            {**strip(offs[seat].last_decision_record), "policy": zero_name}
        assert record["admitted"][record["tree_pv_action"]] == a_off
        applied += record["tree_applied"]
        terminal += record["tree_terminal_leaves"]
        changed += record["tree_changed_action"]
        rnd.play(seat, action)
    assert applied > 5 and terminal > 0
    # the served evaluator scores a terminal position exactly, never by the model
    from shengji.rl.value_afterstate import terminal_distribution
    assert rnd.phase == "round_end"
    evaluator = bots[0].evaluator
    rows = evaluator.model_rows
    for seat in range(4):
        assert evaluator.score([rnd], seat)[0] == \
            float(terminal_distribution(rnd, seat) @ evaluator.support)
    assert evaluator.model_rows == rows


def test_capped_follow_can_include_a_winning_ruff_without_expanding_the_ballot():
    from types import SimpleNamespace
    from shengji.engine.cards import Ordering
    from shengji.engine.round import Trick, TrickPlay
    from shengji.train.belief_tree_backup import _bounded_replies

    hand = ["H5", "CA", "S3", "SK", "BJ", "CK", "H10", "SJ"]
    trick = Trick(0, [TrickPlay(0, ["D9", "DJ"])])
    child = SimpleNamespace(hands=[[], hand, [], []], turn=1, trick=trick, ordering=Ordering("S", "4"))
    prefix = _bounded_replies(child, 4, False)
    covered = _bounded_replies(child, 4, True)
    assert covered[:3] == prefix[:3] and len(covered) == 4
    assert all(not all(child.ordering.eff_suit(c) == "T" for c in reply) for reply in prefix)
    assert all(child.ordering.eff_suit(c) == "T" for c in covered[-1])
    assert len({tuple(cards) for cards in covered}) == 4
    assert _bounded_replies(child, 28, True) == _bounded_replies(child, 28, False)


def test_complete_small_multicard_follows_include_discards_that_keep_the_ten():
    from types import SimpleNamespace
    from shengji.engine.cards import Ordering
    from shengji.engine.round import Trick, TrickPlay
    from shengji.train.belief_tree_backup import _bounded_replies

    hand = ["C10", "C4", "C5", "C9", "CQ"]
    child = SimpleNamespace(hands=[[], hand, [], []], turn=1, ordering=Ordering("S", "2"),
                            trick=Trick(0, [TrickPlay(0, ["H8", "H8"])]))
    assert all("C10" in reply for reply in _bounded_replies(child, 4, True))
    complete = _bounded_replies(child, 4, True, True)
    assert len(complete) == 10 and ["C9", "CQ"] in complete
    hand.append("CK")
    assert _bounded_replies(child, 4, True, True) == _bounded_replies(child, 4, True)
    hand.pop()
    child.trick = Trick(0, [TrickPlay(0, ["H8"])])
    assert _bounded_replies(child, 4, True, True) == _bounded_replies(child, 4, True)


def test_mixed_tractor_ruff_reaches_the_bank_lead_backup(paired_flat_probe, monkeypatch):
    from shengji.engine.cards import make_deck
    from shengji.engine.round import Round
    from shengji.train.belief_labels import deal_key
    from shengji.train.belief_tree_bank_score import score_bank_root
    from shengji.train.belief_tree_replay import RootTarget, TrancheRoot

    make_bot, _ = paired_flat_probe
    lead = "SA SA SK SK SQ SQ S9 S9 S8 S8".split()
    ruff = "HA HA C2 C2 S2 S2 H2 H2 LJ LJ".split()
    remaining = [lead + ["D3", "D4"], ruff + ["C3", "C4"],
                 "SJ S10 S7 CA CK CQ CJ C10 C9 C8 C7 C6".split(),
                 "SJ S10 S7 DA DK DQ DJ D10 D9 D8 D7 D6".split()]
    # Same-suit singleton tricks keep seat zero on lead and preserve the mixed tractors.
    prefix_plays = """
        S6 S6 S5 S5  S4 S4 S3 S3  BJ BJ D2 D2
        HK HK HQ HQ  HJ HJ H10 H10  H9 H9 H8 H8
        H7 H7 H6 H6  H5 H5 H4 H4  DA DK DQ DJ
        D10 D9 D8 D7  D6 D5 D5 D4  CA CK CQ CJ  C10 C9 C8 C7
    """.split()
    kitty = "H3 H3 D3 C6 C5 C5 C4 C3".split()
    rnd = Round("2", 0, random.Random(0))
    rnd.deck = prefix_plays + [card for turn in zip(*remaining, strict=True) for card in turn] + kitty
    rnd.kitty = kitty
    assert Counter(rnd.deck) == Counter(make_deck())
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.declare(1, ["H2"])
    rnd.finalize_declare()
    rnd.bury(0, kitty)
    for index, card in enumerate(prefix_plays):
        rnd.play(index % 4, [card])
    assert list(map(Counter, rnd.hands)) == list(map(Counter, remaining))
    assert rnd.turn == 0 and not rnd.trick.plays
    ply = len(prefix_plays)
    root = TrancheRoot(RootTarget(ply, 0, ply, 0), deal_key(rnd.deck), rnd, ())
    lead_key = sorted(lead)
    heuristic = HeuristicBot()
    seen = []

    def reply_node(child, ledger, model, replies):
        assert child.turn == 1
        mixed_tractor = sorted(child.trick.plays[0].cards) == lead_key
        if mixed_tractor:
            assert len(replies) == 4
            seen.append(replies)

        def score(leaves, seat):
            assert seat == 0
            return np.array([float(heuristic._current_winner(leaf)[0] != 1)
                             for leaf in leaves])
        return np.zeros(len(replies)), score

    def factory(seed):
        bot = make_bot()
        bot.sampler.rng.seed(seed)

        # Pin identical outer worlds to isolate what the tree does when the ruff is possible.
        def draw(position, seat, *args, **kwargs):
            return [(position.hands, position.buried)] * bot.worlds, bot.worlds

        def priorities(position, seat, actions, worlds):
            if position is rnd:
                assert any(sorted(cards) == lead_key for cards in actions)
            return np.tile([float(sorted(cards) == lead_key) for cards in actions], (len(worlds), 1))

        monkeypatch.setattr(bot, "_worlds", draw)
        monkeypatch.setattr(bot, "scores", priorities)
        return bot

    monkeypatch.setattr("shengji.train.belief_tree_backup._reply_node", reply_node)
    options = dict(make_bot=factory, policy=make_bot().policy_name, seed=1, depth_worlds=1,
                   reply_cap=4, batch_size=32, reply_value_weight=0)
    prefix = score_bank_root(root, **options, complete_small_multicard_follows=True)
    legacy = score_bank_root(root, **options, cover_winning_follow=True)
    repaired = score_bank_root(root, **options, cover_winning_follow=True,
                               complete_small_multicard_follows=True)
    assert prefix["eligible"] and legacy["eligible"] and repaired["eligible"]
    assert prefix["ballot"] == legacy["ballot"] == repaired["ballot"]
    index = prefix["ballot"].index(lead_key)
    first, second, third = (seen[i:i + 64] for i in (0, 64, 128))
    assert len(seen) == 192 and first == second
    for old, new in zip(second, third, strict=True):
        assert old[:3] == new[:3] and sorted(new[-1]) == sorted(ruff)
    assert [row["tree_means"][index] for row in (prefix, legacy, repaired)] == [1., 1., .75]


def test_belief_reply_backup_weights_actor_replies_on_original_root_world(monkeypatch):
    from shengji.engine.round import actual_play_after
    from shengji.train.belief_tree_backup import root_reply_backup

    root = deal(13)
    seat = root.turn
    prior = np.arange(54, dtype=float) / 21

    class Marginals:
        def marginals(self, inp):
            return inp["M"].astype(float)

    class Evaluator:
        def score(self, leaves, perspective):
            values = []
            for leaf in leaves:
                reply_actor = (seat + 1) % 4
                reply = actual_play_after(leaf, reply_actor, root.last_trick)
                v = CARD_INDEX[reply[0]] / 13
                if perspective == seat:
                    assert sorted(leaf.buried) == sorted(root.buried)
                    values.append(-v * v)
                else:
                    assert perspective == reply_actor
                    values.append(v)
            return np.array(values)

    bot = bot_of(evaluator=Evaluator(), policy=lambda rows: np.tile(prior, (len(rows), 1)))
    def node(child, ledger, model, replies):
        return np.array([prior[CARD_INDEX[r[0]]] for r in replies]), bot.evaluator.score
    monkeypatch.setattr("shengji.train.belief_tree_backup._reply_node", node)
    worlds, _ = bot._worlds(root, seat)
    worlds = worlds[:2]
    actions = [[code] for code in sorted(set(root.hands[seat]))[:3]]
    def state_bytes():
        return pickle.dumps((root.hands, root.buried, root.history, root.trick, root.turn, root.notice))
    original = state_bytes()
    for tilt in (0., 2.):
        opts = dict(belief=Marginals(), model=None, reply_cap=bot.cap, batch_size=64, refusals=(), seed=473, depth_worlds=3, reply_value_weight=tilt)
        values = root_reply_backup(root, actions, worlds, **opts)
        expected = np.empty_like(values)
        for w, (hands, buried) in enumerate(worlds):
            for i, action in enumerate(actions):
                child = afterstate(root, seat, hands, buried, action)
                replies, _ = tree.legal_replies(bot, child, child.turn, None)
                codes = np.array([CARD_INDEX[r[0]] for r in replies])
                weights = np.exp(prior[codes] + tilt * codes / 13)
                expected[w, i] = np.average(-(codes / 13) ** 2, weights=weights)
        assert values.shape == (2, 3)
        np.testing.assert_allclose(values, expected)
        np.testing.assert_allclose(root_reply_backup(root, actions[::-1], worlds, **opts),
                                   values[:, ::-1])
    assert state_bytes() == original


def test_belief_reply_backup_loads_the_unified_policy_value_and_belief(tmp_path):
    from test_unified_serving import _random_pair
    from shengji.ai.belief_numpy import load_belief_numpy
    from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
    from shengji.train.belief_tree_backup import root_reply_backup

    pair = _random_pair(tmp_path)
    root = deal(13)
    worlds, _ = bot_of()._worlds(root, root.turn)
    args = dict(model=load_unified_readout_numpy(*pair["unified"]),
                belief=load_belief_numpy(*pair["belief"]), refusals=(), seed=41,
                reply_cap=4, batch_size=3, depth_worlds=2, reply_value_weight=1.)
    actions = [[c] for c in sorted(set(root.hands[root.turn]))[:2]]
    values = root_reply_backup(root, actions, worlds[:2], **args)
    assert values.shape == (2, 2) and np.isfinite(values).all()
    np.testing.assert_allclose(root_reply_backup(root, actions[::-1], worlds[:2], **args),
                               values[:, ::-1])


def test_trajectory_test_roots_reach_the_unified_reply_backup(tmp_path):
    from test_unified_serving import _random_pair
    from shengji.ai.belief_numpy import load_belief_numpy
    from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
    from shengji.harvest.common import write_jsonl
    from shengji.harvest.trajectory import build_config, play_trajectory_cluster
    from shengji.train.belief_labels import deal_key, iter_decisions
    from shengji.train.belief_tree_replay import RootTarget, replay_tranche_roots

    seed = 1062
    config = build_config(seed0=seed, select_worlds=2, report_worlds=30, explore_rate=0)
    rows, _ = play_trajectory_cluster(config, 0, seed)
    shard = tmp_path / "cluster-000000.jsonl"
    _, sha = write_jsonl(shard, rows)
    expected = {}
    for decision in iter_decisions(rows):
        if len(decision.rnd.history) == 8 and not decision.rnd.trick.plays:
            target = RootTarget(decision.decision_index, decision.round_index,
                                decision.record["ply"], decision.seat)
            expected[target] = copy.deepcopy(decision.rnd)
    targets = tuple(reversed(expected))
    assert [target.mirror for target in targets] == [1, 0]
    roots = replay_tranche_roots(shard, shard_sha256=sha, run_id=config["run_id"],
                                 cluster=0, round_seed=seed, policy=config["policy"],
                                 expected_deal_key=deal_key(rows[0]["deck"]), calib=.06, test=.04,
                                 min_tricks=8, targets=targets)
    assert tuple(root.target for root in roots) == targets

    pair = _random_pair(tmp_path)
    options = dict(model=load_unified_readout_numpy(*pair["unified"]),
                   belief=load_belief_numpy(*pair["belief"]), seed=41, reply_cap=4,
                   batch_size=3, depth_worlds=2, reply_value_weight=1.)
    for root in roots:
        rnd = root.round
        assert rnd is not expected[root.target]
        assert rnd.hands == expected[root.target].hands
        assert rnd.history == expected[root.target].history
        assert rnd.turn == root.target.seat and not rnd.trick.plays and len(rnd.history) == 8
        actions = [[card] for card in sorted(set(rnd.hands[rnd.turn]))[:2]]
        values = root.backup(actions, [(rnd.hands, rnd.buried)], **options)
        assert values.shape == (1, 2) and np.isfinite(values).all()


@pytest.mark.parametrize("seed,tricks_by_mirror,substitution", [
    (1295, ((14, 15), (15, 16)), False),
    (1062, ((12, 13), (12, 13)), True),
])
def test_reserved_deck_cli_scores_both_mirrors_and_publishes_once(
        tmp_path, paired_flat_probe, monkeypatch, seed, tricks_by_mirror, substitution):
    import hashlib
    import json
    from shengji.harvest.common import write_jsonl
    from shengji.harvest.trajectory import build_config, play_trajectory_cluster
    from shengji.train import belief_tree_bank as bank
    from shengji.train.belief_labels import SPLIT_SALT, deal_key, iter_decisions

    make, _ = paired_flat_probe
    config = build_config(seed0=seed, select_worlds=2, report_worlds=30, explore_rate=0)
    records, _ = play_trajectory_cluster(config, 0, seed)
    shard = "shards/cluster-000000.jsonl"
    _, sha = write_jsonl(tmp_path / shard, records)
    targets = []
    for decision in iter_decisions(records):
        tricks = len(decision.rnd.history)
        if tricks in tricks_by_mirror[decision.round_index] and not decision.rnd.trick.plays:
            targets.append(dict(decision_index=decision.decision_index, mirror=decision.round_index,
                                ply=decision.record["ply"], seat=decision.seat, completed_tricks=tricks))
    assert [row["mirror"] for row in targets] == [0, 0, 1, 1]
    deck = dict(key=deal_key(records[0]["deck"]), seed=seed, sha256=sha, shard=shard, targets=targets)
    source = dict(seed0=seed, policy=config["policy"], run_id=config["run_id"])
    manifest = dict(deals=[deck], source=source, split=dict(calib=.06, test=.04, salt=SPLIT_SALT))
    path = tmp_path / "bank.json"
    path.write_text(json.dumps(manifest))
    pin = hashlib.sha256(path.read_bytes()).hexdigest()
    output = tmp_path / "deck.json"
    argv = ["--bank", str(path), "--bank-sha256", pin, "--round-seed", str(seed),
            "--store", str(tmp_path), "--output", str(output), "--seed", "29",
            "--depth-worlds", "2", "--reply-cap", "4", "--batch-size", "32", "--reply-value-weight", "1"]

    def make_registered(policy, *, seed):
        bot = make()
        bot.policy_name = policy
        bot.sampler.rng.seed(seed)
        return bot

    monkeypatch.setattr(bank, "make_bot", make_registered)
    if substitution:
        argv = argv[:argv.index("--seed")] + ["--pilot-settings"]
        for override in (["--depth-worlds", "3"], ["--cover-winning-follow"], ["--complete-small-multicard-follows"]):
            with pytest.raises(SystemExit):
                bank.main(argv + override)
            assert not output.exists()
    else:
        argv.extend(["--cover-winning-follow", "--complete-small-multicard-follows"])
    bank.main(argv)
    result = json.loads(output.read_bytes())
    assert result["settings"]["reply_value_weight"] == 1.
    assert result["schema"] == "belief-tree-paired-deck-v2"
    assert result["bank_sha256"] == pin and result["shard_sha256"] == sha
    assert [r["decision_index"] for r in result["rows"]] == [t["decision_index"] for t in targets]
    assert all(row["deal_key"] == deck["key"] for row in result["rows"])
    expected_eligible = [True] * 4 if substitution else [True, False, True, False]
    assert [row["eligible"] for row in result["rows"]] == expected_eligible
    from shengji.train.belief_tree_bank_analysis import checked_deck
    expected_settings = dict(seed=29, depth_worlds=2, reply_cap=4, batch_size=32, reply_value_weight=1.)
    if not substitution:
        with pytest.raises(ValueError, match="scoring settings changed"):
            checked_deck(result, deck, source=source, bank_sha256=pin, settings=expected_settings)
        expected_settings.update(cover_winning_follow=True, complete_small_multicard_follows=True)
    gains, _ = checked_deck(result, deck, source=source, bank_sha256=pin, settings=expected_settings)
    assert gains == [(r["sf_gain"], r["vt_gain"]) for r in result["rows"] if r["eligible"]]
    with pytest.raises(FileExistsError):
        bank.main(argv)
    argv[argv.index(str(output))] = str(tmp_path / "incomplete.json")
    if substitution:
        # A repeated valid row replaces a different reserved turn immediately before publication.
        with monkeypatch.context() as patch:
            patch.setattr(bank, "score_bank_root", lambda *a, **kw: result["rows"][0])
            with pytest.raises(ValueError, match="missing, repeated or unreserved turn"):
                bank.main(argv)
            assert not (tmp_path / "incomplete.json").exists()
    path.write_text(json.dumps(manifest) + " ")
    with pytest.raises(ValueError, match="digest mismatch"):
        bank.main(argv)
    assert not (tmp_path / "incomplete.json").exists()


def test_bank_analysis_requires_complete_paired_cohort_and_clusters_by_deck(tmp_path, monkeypatch, capsys):
    import io
    import sys
    import hashlib
    import json
    import math
    from shengji.train.belief_tree_bank_analysis import analyze_bank, main

    source = dict(policy="fixture", run_id="fixture")
    settings = dict(seed=29, depth_worlds=2, reply_cap=4, batch_size=32, reply_value_weight=1.)
    reservations, decks = [], []
    for i in range(188):
        key = f"deck:{i:064x}"
        targets, rows = [], []
        for j in range(4):
            turn = dict(mirror=j // 2, ply=20 + 4 * (j % 2), seat=1, decision_index=20 + 4 * j)
            targets.append(dict(turn, completed_tricks=turn["ply"] // 4))
            identity = dict(turn, policy="fixture", deal_key=key)
            if i < 50 and j == 0:
                rows.append(dict(identity, eligible=False, ineligible_reason="single_legal_action",
                                 ballot=[["C4"]]))
                continue
            sf = .5 if i < 50 else 0.
            rows.append(dict(identity, eligible=True, ineligible_reason=None, ballot=[["C4"], ["D4"]],
                             flat_means=[0., 0.], tree_means=[0., 1.],
                             flat_all_tied=True, flat_action=["C4"], flat_final_action=["C4"],
                             flat_final_accepted=["C4"], tree_action=["D4"],
                             yardsticks=[dict(action=["D4"], accepted=["D4"], sf=sf, vt=0.),
                                         dict(action=["C4"], accepted=["C4"], sf=0., vt=0.)],
                             sf_gain=sf, vt_gain=0., sf_regret_change=-sf))
        sha = f"{i+200:064x}"
        reservations.append(dict(key=key, seed=i, shard=f"shards/cluster-{i:06d}.jsonl",
                                 sha256=sha, targets=targets))
        decks.append(dict(schema="belief-tree-paired-deck-v2", shard_sha256=sha, deal_key=key,
                          round_seed=i, rows=rows, settings=settings.copy(), **source))
    data = json.dumps(dict(source=source, deals=reservations)).encode()
    pin = hashlib.sha256(data).hexdigest()
    for deck in decks:
        deck["bank_sha256"] = pin

    def read(outputs):
        return analyze_bank(data, outputs, bank_sha256=pin, settings=settings)

    result = read(reversed(decks))
    expanded = dict(settings, complete_small_multicard_follows=True)
    expanded_result = analyze_bank(data, (dict(d, settings=expanded) for d in decks),
                                   bank_sha256=pin, settings=expanded)
    assert expanded_result == dict(result, settings=expanded)
    with pytest.raises(ValueError, match="settings"):
        analyze_bank(data, decks, bank_sha256=pin, settings=expanded)
    path = tmp_path / "reserved.json"
    path.write_bytes(data)
    for flags in (["--settings", json.dumps(settings)], ["--pilot-settings"]):
        monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(json.dumps(d) for d in decks)))
        main(["--bank", str(path), "--bank-sha256", pin, *flags])
        assert json.loads(capsys.readouterr().out) == result
    assert (result["eligible_turns"], result["represented_decks"], result["verdict"]) == (702, 188, "PASS")
    mean = 75 / 702
    se = math.sqrt((50 * (1.5 - 3 * mean)**2 + 138 * (4 * mean)**2) * 188 / 187) / 702
    assert result["served_finish_gain"] == pytest.approx(dict(mean=mean, se=se, lo=mean-1.96*se, hi=mean+1.96*se))
    assert result["served_regret_change"]["hi"] == -result["served_finish_gain"]["lo"]
    assert result["counts"]["flat_all_tied"] == 702
    with pytest.raises(ValueError, match="missing scored deck"):
        read(decks[:-1])
    with pytest.raises(ValueError, match="duplicate scored deck"):
        read([*decks[:-1], decks[0]])
    wrong = dict(decks[0], settings=dict(settings, depth_worlds=3))
    with pytest.raises(ValueError, match="settings"):
        read([wrong, *decks[1:]])
    wrong = dict(decks[0], rows=decks[0]["rows"][:3] + [decks[0]["rows"][0]])
    with pytest.raises(ValueError, match="turn"):
        read([wrong, *decks[1:]])
    # Even a tiny negative heuristic contrast vetoes a positive served-finish interval.
    row = decks[-1]["rows"][0]
    row["yardsticks"][0]["vt"] = row["vt_gain"] = -.125
    assert read(decks)["verdict"] == "FAIL"
    for j in range(1, 4):
        r = decks[0]["rows"][j]
        decks[0]["rows"][j] = dict(decks[0]["rows"][0], **{k: r[k] for k in ("mirror", "ply", "seat", "decision_index")})
    short = read(decks)
    assert short["verdict"] == "INSUFFICIENT" and short["eligible_turns"] == 699
    assert "served_finish_gain" not in short


def test_trajectory_test_roots_bind_the_split_pin_mirror_and_ledger(tmp_path):
    from dataclasses import replace
    from test_belief_labels import synthetic_cluster
    from shengji.ai.refusal import observe_refusal
    from shengji.harvest.common import write_jsonl
    from shengji.train.belief_labels import BeliefLabelError, deal_key, iter_decisions, split_of
    from shengji.train.belief_tree_replay import RootTarget, replay_tranche_roots

    seed = 1062
    rows = synthetic_cluster(seed, throw_rate=1)
    for row in rows:
        ply = len(row["plays_prefix"])
        row.update(source="trajectory", policy="synthetic", ply=ply, trick=ply // 4)
    expected = {}
    for decision in iter_decisions(rows):
        if (decision.round_index not in expected and len(decision.rnd.history) >= 2
                and not decision.rnd.trick.plays and observe_refusal(decision.rnd) is not None):
            target = RootTarget(decision.decision_index, decision.round_index,
                                decision.record["ply"], decision.seat)
            expected[decision.round_index] = (target, decision.refusals)
    assert set(expected) == {0, 1}
    targets = tuple(target for target, _ in expected.values())
    shard = tmp_path / f"cluster-{seed:06d}.jsonl"
    _, sha = write_jsonl(shard, rows)
    options = dict(shard_sha256=sha, run_id="syn", cluster=seed, round_seed=seed,
                   policy="synthetic", expected_deal_key=deal_key(rows[0]["deck"]),
                   calib=.06, test=.04, min_tricks=2, targets=targets)

    roots = replay_tranche_roots(shard, **options)
    for root in roots:
        assert root.refusals == expected[root.target.mirror][1]
        assert observe_refusal(root.round) in root.refusals
    with pytest.raises(BeliefLabelError, match="test split"):
        replay_tranche_roots(tmp_path / "nonexistent", **(options | {"test": .0001}))
    with pytest.raises(BeliefLabelError, match="digest"):
        replay_tranche_roots(shard, **(options | {"shard_sha256": "f" * 64}))
    other_test_key = next(f"deck:{i:064x}" for i in range(500)
                          if split_of(f"deck:{i:064x}", .06, .04) == "test")
    with pytest.raises(BeliefLabelError, match="full deal key"):
        replay_tranche_roots(shard, **(options | {"expected_deal_key": other_test_key}))
    with pytest.raises(BeliefLabelError, match="disagrees with mirror, ply or actor"):
        wrong_actor = replace(targets[0], seat=(targets[0].seat + 1) % 4)
        replay_tranche_roots(shard, **(options | {"targets": (wrong_actor,)}))
    with pytest.raises(BeliefLabelError, match="lead targets"):
        shallow = replace(targets[0], ply=0)
        replay_tranche_roots(shard, **(options | {"targets": (shallow,)}))
    with pytest.raises(BeliefLabelError, match="absent"):
        missing = replace(targets[0], decision_index=len(rows))
        replay_tranche_roots(shard, **(options | {"targets": (missing,)}))
    with pytest.raises(BeliefLabelError, match="lead targets"):
        replay_tranche_roots(shard, **(options | {"targets": (targets[0], targets[0])}))


@pytest.fixture
def paired_flat_probe(tmp_path, monkeypatch):
    torch = pytest.importorskip("torch")
    from test_unified_serving import _random_pair
    from shengji.ai.belief_numpy import load_belief_numpy
    from shengji.ai.cwv_policy import CompleteWorldEvaluator
    from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
    from shengji.rl.value_model import ValueModelConfig, ValueNetwork
    from shengji.train import pv_encode_prefix, unified_serving
    from shengji.train.belief_labels import deal_key
    from shengji.train.belief_tree_replay import RootTarget, TrancheRoot

    pair = _random_pair(tmp_path)
    model = load_unified_readout_numpy(*pair["unified"])
    monkeypatch.setattr(tree, "greedy_reply_ply", tree.greedy_reply_ply)
    monkeypatch.setattr(pv_encode_prefix, "score_leaves", pv_encode_prefix.score_leaves)
    config = pv.PVSearchConfig(checkpoint_sha256="f" * 64, worlds=64, candidates=8, cap=256,
                               batch_size=32, world_history_legal=True, world_history_draw=True,
                               belief_worlds=True, refusal_constraints=True, leaf_greedy_finish=True)

    def make():
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(17)
            value_net = ValueNetwork(ValueModelConfig(architecture="mlp", width=16))
        bot = pv.PVSearchBot(predict_x, evaluator=CompleteWorldEvaluator(None, model=value_net),
                             version=2, config=config, checkpoint="/dev/null", seed=29)
        bot.belief_model = load_belief_numpy(*pair["belief"])
        return unified_serving.install(bot, model, fast=True)

    rnd = walk(deal(14), 52)
    assert rnd.phase == "play" and not rnd.trick.plays and len(set(rnd.hands[rnd.turn])) > 1
    root = TrancheRoot(RootTarget(52, 0, 52, rnd.turn), deal_key(rnd.deck), rnd, ())
    return make, root


def test_compared_lead_uses_production_base_means_and_the_same_paired_worlds(paired_flat_probe, monkeypatch):
    from shengji.train.belief_tree_compare import compare_replayed_lead
    from shengji.train.belief_tree_replay import TrancheRoot

    make, root = paired_flat_probe
    reference = make()
    normal_draw = reference._worlds
    expected_worlds = []

    def observe_draw(*args, **kwargs):
        worlds, attempts = normal_draw(*args, **kwargs)
        expected_worlds.extend((tuple(tuple(hand) for hand in hands), tuple(buried))
                               for hands, buried in worlds)
        return worlds, attempts

    monkeypatch.setattr(reference, "_worlds", observe_draw)
    reference_action = reference.decide_play(root.round, root.target.seat)
    expected_actions = tuple(tuple(cards) for cards in reference.last_decision_record["admitted"])
    assert len(expected_worlds) == 64
    original_backup = TrancheRoot.backup

    def verified_backup(self, actions, worlds, **options):
        assert self is root and actions == expected_actions and worlds == tuple(expected_worlds)
        return original_backup(self, actions, worlds, **options)

    monkeypatch.setattr(TrancheRoot, "backup", verified_backup)
    bot = make()
    ledger = bot._refusals
    monkeypatch.setattr(bot, "_select", lambda *args, **kwargs: pytest.fail("ran final selection"))
    result = compare_replayed_lead(root, bot, seed=41, depth_worlds=2, reply_cap=4,
                                   batch_size=32, reply_value_weight=1.)
    assert result.actions == expected_actions
    yardsticks = {tuple(sorted(cards)): (i / 10., -i / 8.) for i, cards in enumerate(expected_actions)}
    measured = result.contrast(yardsticks)
    assert measured["sf_gain"] == (yardsticks[measured["tree_action"]][0]
                                   - yardsticks[measured["flat_action"]][0])
    assert result.reply_values.shape == (64, len(expected_actions))
    np.testing.assert_array_equal(result.flat_means, reference.last_decision_record["value_means"])
    assert "_value_means" not in vars(bot) and bot._refusals is ledger and bot.unified_frame is None
    assert result.flat_final_action is None
    final = compare_replayed_lead(root, make(), seed=41, depth_worlds=2, reply_cap=4,
                                  batch_size=32, reply_value_weight=1., record_final_action=True)
    assert final.flat_final_action == tuple(sorted(reference_action))
    np.testing.assert_array_equal(final.flat_means, result.flat_means)
    np.testing.assert_array_equal(final.reply_values, result.reply_values)


@pytest.mark.parametrize("issue", ["fallback", "short"])
def test_compared_lead_refuses_incomplete_worlds_and_restores_hooks(paired_flat_probe, monkeypatch, issue):
    from shengji.train.belief_tree_compare import compare_replayed_lead

    make, root = paired_flat_probe
    bot = make()
    ledger = bot._refusals
    estimate = bot._value_means
    normal_draw = bot._worlds

    def draw(*args, **kwargs):
        worlds, attempts = normal_draw(*args, **kwargs)
        if issue == "short":
            return worlds[:-1], attempts
        bot._last_sampling["belief_fallback"] = 1
        return worlds, attempts

    monkeypatch.setattr(bot, "_value_means", estimate)
    monkeypatch.setattr(bot, "_worlds", draw)
    message = "64 worlds" if issue == "short" else "fell back"
    with pytest.raises(ValueError, match=message):
        compare_replayed_lead(root, bot, seed=41, depth_worlds=2, reply_cap=4,
                              batch_size=32, reply_value_weight=1.)
    assert vars(bot)["_value_means"] is estimate and bot._refusals is ledger and bot.unified_frame is None


def test_paired_lead_yardsticks_preserve_ties_and_match_cards_by_identity():
    from shengji.train.belief_tree_compare import PairedLeadValues

    values = PairedLeadValues((("H5", "H4"), ("C6",)), np.array([.25, .25]),
                              np.tile([.125, .5], (64, 1)))
    yardsticks = {("C6",): (.75, -.25), ("H4", "H5"): (.5, .25)}
    assert values.contrast(yardsticks) == {
        "flat_action": ("H4", "H5"), "tree_action": ("C6",), "flat_all_tied": True,
        "sf_gain": .25, "vt_gain": -.5, "sf_regret_change": -.25}
    with pytest.raises(ValueError, match="complete ballot"):
        values.contrast({("C6",): (.75, -.25)})
    with pytest.raises(ValueError, match="finite"):
        values.contrast({**yardsticks, ("C6",): (np.nan, 1.)})


def test_true_deal_yardsticks_pair_replies_and_reach_the_contrast(paired_flat_probe, monkeypatch):
    from shengji.train.belief_tree_compare import compare_replayed_lead
    from shengji.train.belief_tree_yardsticks import true_deal_yardsticks

    make, root = paired_flat_probe
    flat = make()
    pair = compare_replayed_lead(root, flat, seed=41, depth_worlds=2, reply_cap=4,
                                 batch_size=32, reply_value_weight=1.)
    normal = pv.PVSearchBot._decide_play
    streams = []
    prototypes = []
    seat_states = {}

    def traced(bot, rnd, seat, started):
        assert bot not in prototypes
        seat_states.setdefault(seat, []).append(bot.sampler.rng.getstate())
        return normal(bot, rnd, seat, started)

    def reply_bot(seed):
        streams.append(seed)
        bot = make()
        bot.sampler.rng.seed(seed)
        prototypes.append(bot)
        return bot

    monkeypatch.setattr(pv.PVSearchBot, "_decide_play", traced)
    before = (copy.deepcopy(root.round.hands), list(root.round.history), root.round.notice)
    options = dict(model=flat.unified_value_model, make_reply_bot=reply_bot,
                   expected_policy_name=flat.policy_name, seed=29)
    first = true_deal_yardsticks(root, pair.actions, **options)
    assert len(set(streams)) == 3 and tuple(first) == tuple(map(tuple, pair.actions))
    assert set(seat_states) == set(range(4)) - {root.target.seat}
    assert all(starts == [starts[0]] * len(pair.actions) for starts in seat_states.values())
    assert all(bot.last_decision_record is None and bot._refusals.key is None for bot in prototypes)
    result = pair.contrast(first)
    assert result["flat_action"] in first and result["tree_action"] in first
    np.testing.assert_allclose(
        [result["sf_gain"], result["vt_gain"]],
        np.subtract(first[result["tree_action"]], first[result["flat_action"]]),
    )
    assert (root.round.hands, root.round.history, root.round.notice) == before

    second = true_deal_yardsticks(root, pair.actions[::-1], **options)
    assert tuple(second) == tuple(reversed(first))
    np.testing.assert_allclose(list(first.values()), [second[key] for key in first])
    assert streams[:3] == streams[3:]


def test_true_deal_yardsticks_refuse_served_fallback(paired_flat_probe, monkeypatch):
    from shengji.train.belief_tree_yardsticks import true_deal_yardsticks

    make, root = paired_flat_probe
    flat = make()

    def fallback(bot, rnd, seat, started):
        bot.last_decision_record = {"schema": pv.FALLBACK_SCHEMA}
        return HeuristicBot().decide_play(rnd, seat)

    monkeypatch.setattr(pv.PVSearchBot, "_decide_play", fallback)
    actions = [["D9"], ["CQ"]]
    with pytest.raises(ValueError, match="fallback served reply"):
        true_deal_yardsticks(root, actions, model=flat.unified_value_model,
                             make_reply_bot=lambda seed: make(),
                             expected_policy_name=flat.policy_name, seed=29)


def test_true_deal_yardsticks_take_exact_terminal_value(paired_flat_probe):
    from shengji.ai.cwv_policy import finish_current_trick
    from shengji.rl.value_afterstate import terminal_distribution
    from shengji.train.belief_labels import deal_key
    from shengji.train.belief_tree_replay import RootTarget, TrancheRoot
    from shengji.train.belief_tree_yardsticks import true_deal_yardsticks
    from shengji.train.cwv_data import LEVEL_SUPPORT

    make, _ = paired_flat_probe
    bot = make()
    rnd = walk(deal(15), 72)
    seat = rnd.turn
    pair = tuple(rnd.hands[seat])
    assert pair == ("C5", "C5")
    root = TrancheRoot(RootTarget(72, 0, 72, seat), deal_key(rnd.deck), rnd, ())
    terminal = copy.deepcopy(rnd)
    terminal.play(seat, list(pair))
    finish_current_trick(terminal)
    assert terminal.phase == "round_end"
    exact = terminal_distribution(terminal, seat) @ LEVEL_SUPPORT

    def reply_bot(seed):
        reply = make()
        reply.sampler.rng.seed(seed)
        return reply

    values = true_deal_yardsticks(root, [pair, pair[:1]], model=bot.unified_value_model,
                                  make_reply_bot=reply_bot, expected_policy_name=bot.policy_name, seed=29)
    assert values[pair] == (exact, exact)


def test_score_bank_root_joins_the_paired_forecasts_and_yardsticks(paired_flat_probe):
    from shengji.train.belief_tree_bank_score import score_bank_root

    make, root = paired_flat_probe
    policy = make().policy_name
    options = dict(policy=policy, seed=29, depth_worlds=2, reply_cap=4,
                   batch_size=32, reply_value_weight=1.)

    def factory(seed):
        bot = make()
        bot.sampler.rng.seed(seed)
        return bot

    row = score_bank_root(root, make_bot=factory, **options)
    assert json.loads(json.dumps(row, allow_nan=False)) == row
    assert row["eligible"] and row["ineligible_reason"] is None
    assert row["policy"] == policy and row["deal_key"] == root.deal_key
    assert [row[k] for k in ("decision_index", "mirror", "ply", "seat")] == [52, 0, 52, root.target.seat]
    assert row["flat_final_action"]
    assert len(row["ballot"]) == len(row["flat_means"]) == len(row["tree_means"]) == len(row["yardsticks"])
    assert row["flat_action"] == row["ballot"][np.argmax(row["flat_means"])]
    assert row["tree_action"] == row["ballot"][np.argmax(row["tree_means"])]
    yardsticks = {tuple(item["action"]): item for item in row["yardsticks"]}
    flat, chosen = (yardsticks[tuple(row[key])] for key in ("flat_action", "tree_action"))
    assert row["sf_gain"] == chosen["sf"] - flat["sf"]
    assert row["vt_gain"] == chosen["vt"] - flat["vt"]


def test_score_bank_root_excludes_only_complete_single_action_passes(paired_flat_probe, monkeypatch):
    from shengji.train.belief_labels import deal_key
    from shengji.train.belief_tree_bank_score import score_bank_root
    from shengji.train.belief_tree_replay import RootTarget, TrancheRoot

    make, root = paired_flat_probe
    options = dict(policy=make().policy_name, seed=29, depth_worlds=2, reply_cap=4,
                   batch_size=32, reply_value_weight=1.)

    rnd = deal(14)
    heuristic = HeuristicBot()
    ply = 0
    while rnd.phase == "play" and (rnd.trick.plays or len(rnd.hands[rnd.turn]) > 1):
        rnd.play(rnd.turn, heuristic.decide_play(rnd, rnd.turn))
        ply += 1
    assert rnd.phase == "play" and len(rnd.hands[rnd.turn]) == 1 and not rnd.trick.plays
    forced = TrancheRoot(RootTarget(ply, 0, ply, rnd.turn), deal_key(rnd.deck), rnd, ())
    result = score_bank_root(forced, make_bot=lambda seed: pytest.fail("scored forced lead"), **options)
    assert result["ballot"] == [rnd.hands[rnd.turn]]
    assert not result["eligible"] and result["ineligible_reason"] == "single_legal_action"

    def singleton_factory(seed):
        bot = make()
        admit = bot._admission
        monkeypatch.setattr(bot, "_admission", lambda *a, **kw: admit(*a, **kw)[:1])
        return bot

    result = score_bank_root(root, make_bot=singleton_factory, **options)
    assert not result["eligible"] and result["ineligible_reason"] == "single_admitted_action"
    assert result["ballot"] == [result["flat_final_action"]] and len(result["flat_means"]) == 1

    def missing_factory(seed):
        bot = make()
        monkeypatch.setattr(bot, "_value_means", lambda *a, **kw: (np.zeros(4), 0))
        return bot

    with pytest.raises(ValueError, match="did not complete unified scoring"):
        score_bank_root(root, make_bot=missing_factory, **options)


def test_score_bank_root_keeps_each_stream_stable_across_root_order(paired_flat_probe, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    from shengji.train import belief_tree_bank_score as scorer
    from shengji.train.belief_tree_compare import PairedLeadValues

    _, first = paired_flat_probe
    other = replace(first, target=replace(first.target, mirror=1, decision_index=156))
    collected = {}
    classifier = PairedLeadValues((("D9",), ("CQ",)), np.array([.25, .5]),
                                 np.tile([.125, .4], (64, 1)), ("CQ",))

    def compare(root, bot, **options):
        assert options["record_final_action"]
        collected[root.target.mirror] = [bot.seed, options["seed"]]
        return classifier

    def truth(root, actions, **options):
        collected[root.target.mirror].append(options["seed"])
        return {action: (.25, .5) for action in actions}

    monkeypatch.setattr(scorer, "compare_replayed_lead", compare)
    monkeypatch.setattr(scorer, "true_deal_yardsticks", truth)
    options = dict(make_bot=lambda seed: SimpleNamespace(seed=seed, policy_name="served",
                                                         unified_value_model=None),
                   policy="served", seed=29, depth_worlds=2, reply_cap=4,
                   batch_size=32, reply_value_weight=1.)
    for root in (first, other):
        assert scorer.score_bank_root(root, **options)["eligible"]
    trace = collected.copy()
    for root in (other, first):
        assert scorer.score_bank_root(root, **options)["eligible"]
    assert trace == collected and len({seed for streams in trace.values() for seed in streams}) == 6


def test_score_bank_root_records_a_reduced_final_lead(paired_flat_probe, monkeypatch):
    from shengji.train import belief_tree_bank_score as scorer
    from shengji.train.belief_labels import deal_key
    from shengji.train.belief_tree_compare import PairedLeadValues
    from shengji.train.belief_tree_replay import RootTarget, TrancheRoot
    from test_world_history_legal import started

    make, _ = paired_flat_probe
    rnd, _ = started(13)
    root = TrancheRoot(RootTarget(0, 0, 0, rnd.turn), deal_key(rnd.deck), rnd, ())
    paired = PairedLeadValues((("BJ",), ("H10",)), np.array([.25, .5]),
                              np.tile([.125, .4], (64, 1)), ("BJ", "H10"))
    monkeypatch.setattr(scorer, "compare_replayed_lead", lambda *a, **kw: paired)
    policy = make().policy_name
    monkeypatch.setattr(scorer, "true_deal_yardsticks",
                        lambda root, actions, **kw: {a: (0., 0.) for a in actions})
    row = scorer.score_bank_root(root, make_bot=lambda seed: make(), policy=policy, seed=29,
                                depth_worlds=2, reply_cap=4, batch_size=32, reply_value_weight=1.)
    assert row["flat_final_action"] == ["BJ", "H10"]
    assert row["flat_final_accepted"] == ["H10"]


def test_checked_bank_gains_reconstructs_produced_picks_and_signed_gains(monkeypatch):
    from types import SimpleNamespace
    from shengji.train import belief_tree_bank_score as scorer
    from shengji.train.belief_labels import deal_key
    from shengji.train.belief_tree_bank_row import checked_gains
    from shengji.train.belief_tree_compare import PairedLeadValues
    from shengji.train.belief_tree_replay import RootTarget, TrancheRoot

    rnd = walk(deal(14), 20)
    root = TrancheRoot(RootTarget(20, 0, 20, rnd.turn), deal_key(rnd.deck), rnd, ())
    a, b, c, final = [(card,) for card in sorted(set(root.round.hands[root.target.seat]))[:4]]
    yards = {a: (.125, .25), b: (.625, -.5), c: (0., 0.)}
    monkeypatch.setattr(scorer, "true_deal_yardsticks", lambda *a, **kw: yards)
    options = dict(make_bot=lambda seed: SimpleNamespace(policy_name="served", unified_value_model=None),
                   policy="served", seed=29, depth_worlds=2, reply_cap=4,
                   batch_size=32, reply_value_weight=1.)

    def score(flat, tree):
        paired = PairedLeadValues((a, b, c), np.array(flat), np.tile(tree, (64, 1)), final)
        monkeypatch.setattr(scorer, "compare_replayed_lead", lambda *a, **kw: paired)
        return json.loads(json.dumps(scorer.score_bank_root(root, **options), allow_nan=False))

    row = score([2., 2., 1.], [0., 1., 1.])
    assert row["flat_action"] == list(a) and row["tree_action"] == list(b)
    assert row["flat_final_action"] == list(final)
    assert checked_gains(row) == (.5, -.75)
    assert checked_gains({**row, "yardsticks": row["yardsticks"][::-1]}) == (.5, -.75)
    assert checked_gains(score([2., 2., 2.], [0., 1., 1.])) == (.5, -.75)
    assert checked_gains(score([2., 2., 2.], [1., 1., 1.])) == (0., 0.)

    for corrupt in (
        {**row, "mirror": True}, {**row, "decision_index": 21}, {**row, "seat": -1},
        {**row, "deal_key": "f" * 64}, {**row, "policy": ""},
        {**row, "flat_action": list(b)}, {**row, "tree_action": list(c)},
        {**row, "flat_all_tied": 0}, {**row, "flat_means": [2., 2., float("nan")]},
        {**row, "tree_means": [0., 1.]}, {**row, "flat_final_accepted": list(a)},
        {**row, "ballot": [list(a), list(b), list(a)]},
        {**row, "sf_gain": -.5}, {**row, "vt_gain": .75}, {**row, "sf_regret_change": .5},
        {**row, "yardsticks": [row["yardsticks"][1], *row["yardsticks"][1:]]},
        {**row, "yardsticks": [{**row["yardsticks"][0], "action": list(final),
                                "accepted": list(final)}, *row["yardsticks"][1:]]},
        {**row, "yardsticks": [{**row["yardsticks"][0], "sf": True}, *row["yardsticks"][1:]]},
        {**row, "yardsticks": [{**row["yardsticks"][0], "accepted": list(b)}, *row["yardsticks"][1:]]},
    ):
        with pytest.raises(ValueError):
            checked_gains(corrupt)


def test_checked_bank_gains_accepts_only_complete_singleton_shapes():
    from shengji.train.belief_tree_bank_row import checked_gains

    legal = dict(deal_key="deck:" + "f" * 64, decision_index=52, mirror=0, ply=52, seat=3,
                 policy="served", eligible=False, ineligible_reason="single_legal_action",
                 ballot=[["H7"]])
    admitted = dict(legal, ineligible_reason="single_admitted_action", ballot=[["H7", "HK"]],
                    flat_means=[.25], flat_final_action=["H7", "HK"], flat_final_accepted=["H7"])
    assert checked_gains(legal) is None and checked_gains(admitted) is None
    for corrupt in (
        dict(legal, eligible=0), dict(legal, sf_gain=0.), dict(legal, ballot=[[]]),
        dict(legal, ballot=[["P7"]]), dict(legal, ballot=[["H7", "H7", "H7"]]),
        dict(admitted, ballot=[["HK", "H7"]]), dict(admitted, flat_means=[True]),
        dict(admitted, flat_means=[float("inf")]), dict(admitted, flat_final_action=["H7"]),
        {key: value for key, value in admitted.items() if key != "flat_final_accepted"},
    ):
        with pytest.raises(ValueError):
            checked_gains(corrupt)


def test_failed_throw_conditions_only_its_own_replies(paired_flat_probe, monkeypatch):
    from shengji.ai.refusal import observe_refusal, refusal_consistent
    from shengji.train import belief_tree_backup as backup, belief_tree_yardsticks as truth
    from shengji.train.belief_labels import deal_key
    from shengji.train.belief_tree_replay import RootTarget, TrancheRoot
    from shengji.train.belief_tree_transition import lead_refusal_after
    from test_world_history_legal import started

    make, _ = paired_flat_probe
    bot = make()
    rnd, _ = started(13)
    seat = rnd.turn
    root = TrancheRoot(RootTarget(0, 0, 0, seat), deal_key(rnd.deck), rnd, ())
    actions = [("BJ", "H10"), ("H10",)]
    seen = {"policy": [], "draw": [], "served": []}

    def check(path, child, ledger):
        notice = observe_refusal(child)
        assert tuple(ledger) == ((notice,) if notice else ())
        if notice:
            assert set(notice.attempted) == set(actions[0]) and notice.forced == ("H10",)
            assert notice.seat == seat and notice.trick_index == 0
            assert refusal_consistent(child, child.hands, notice)
        seen[path].append(bool(notice))

    node = backup._reply_node
    draw = backup.draw_depth_worlds
    serve = truth._serve_reply

    def policy(child, ledger, model, replies):
        check("policy", child, ledger)
        return node(child, ledger, model, replies)

    def redraw(child, **kw):
        check("draw", child, kw["refusals"])
        worlds = draw(child, **kw)
        for hands, _ in worlds:
            assert all(refusal_consistent(child, hands, refusal) for refusal in kw["refusals"])
        return worlds

    def reply(bot, child, actor, ledger):
        check("served", child, ledger.refusals)
        return serve(bot, child, actor, ledger)

    monkeypatch.setattr(backup, "_reply_node", policy)
    monkeypatch.setattr(backup, "draw_depth_worlds", redraw)
    monkeypatch.setattr(truth, "_serve_reply", reply)
    values = root.backup(actions, [(rnd.hands, rnd.buried)], model=bot.unified_value_model,
                         belief=bot.belief_model, seed=41, depth_worlds=2, reply_cap=4,
                         batch_size=32, reply_value_weight=1.)
    measured = truth.true_deal_yardsticks(root, actions, model=bot.unified_value_model,
                                          make_reply_bot=lambda seed: make(),
                                          expected_policy_name=bot.policy_name, seed=29)
    assert values.shape == (1, 2) and set(measured) == set(actions)
    assert seen == {"policy": [True, False], "draw": [True, False],
                    "served": [True] * 3 + [False] * 3}
    assert not rnd.trick.plays and not rnd.notice
    broken = copy.deepcopy(rnd)
    broken.play(seat, list(actions[0]))
    broken.notice = None
    with pytest.raises(ValueError, match="matching public refusal"):
        lead_refusal_after(broken, seat, actions[0], rnd.last_trick)
