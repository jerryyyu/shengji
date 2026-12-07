"""Search variants on release 55's recipe (the served release's rollback): strict exact-lead
selection, the public forced singleton, the early follow width and unified trunk sharing.  Each
variant leaves release 55's name when off, changes it when on, and reaches the served factory on the
hash-pinned packages; the package tests fail, never skip, under ``SHENGJI_REQUIRE_PV_PACKAGE=1``.
"""
import copy
from pathlib import Path

import pytest

import release_fixtures
import test_unified_serving
from shengji import releases
from release_fixtures import RELEASE55, r53_local_env, r53_served_bot

release50_packages = release_fixtures.release50_packages
release55_pair = release_fixtures.release55_pair
served_functions = test_unified_serving.served_functions


def test_strict_exact_lead_recipe_preserves_r55_off_and_requires_the_exact_guards(
        release50_packages, release55_pair, monkeypatch, served_functions):
    from shengji.eval.served_config import registry_name
    from shengji.train import pv_search_policy as pv

    env = releases.load(55)["env"]
    flag = "SHENGJI_PV_EXACT_LEAD_STRICT_SELECTION"
    assert registry_name(r53_local_env(release50_packages, release55_pair, {**env, flag: "0"})) == RELEASE55
    variant = {**env, flag: "1"}
    name = registry_name(r53_local_env(release50_packages, release55_pair, variant))
    built_name, bot = r53_served_bot(release50_packages, release55_pair, monkeypatch,
                                 env={**variant, "SHENGJI_BOT": name})
    assert name == built_name == bot.policy_name
    assert name != RELEASE55 and "elst" in name.split("-")
    assert bot.exact_lead_strict_selection and bot.doomed_throw_reselect_exact_guard
    assert pv.recipe_payload(bot.config)["exact_lead_strict_selection"] is True


@pytest.mark.parametrize("override,reason", [
    ({"SHENGJI_PV_EXACT_LEAD_ENDGAME": "0"}, "requires exact_lead_endgame"),
    ({"SHENGJI_PV_DOOMED_THROW_RESELECT_EXACT_GUARD": "0"}, "requires doomed_throw_reselect_exact_guard"),
    ({"SHENGJI_PV_EXACT_LEAD_STRICT_SELECTION": "true"}, "must be 0 or 1"),
])
def test_strict_exact_lead_refuses_invalid_recipes(override, reason):
    from shengji.train import pv_search_policy as pv

    env = {**releases.load(55)["env"], "SHENGJI_PV_EXACT_LEAD_STRICT_SELECTION": "1", **override}
    with pytest.raises(pv.PVSearchPolicyError, match=reason):
        pv.pv_env_recipe(env)


def test_public_forced_singleton_requires_exact_guard():
    from shengji.train import pv_search_policy as pv

    flag = "SHENGJI_PV_PUBLIC_FORCED_SINGLETON"
    guard = "SHENGJI_PV_DOOMED_THROW_RESELECT_EXACT_GUARD"
    env = releases.load(55)["env"]
    assert pv.pv_env_recipe({**env, flag: "0"}) == pv.pv_env_recipe(env)
    with pytest.raises(pv.PVSearchPolicyError, match="public_forced_singleton requires"):
        pv.pv_env_recipe({**env, flag: "1", guard: "0"})
    with pytest.raises(pv.PVSearchPolicyError, match="PUBLIC_FORCED_SINGLETON must be 0 or 1"):
        pv.pv_env_recipe({**env, flag: "false"})
    config = pv.PVSearchConfig(checkpoint_sha256="a" * 64, public_forced_singleton=True)
    with pytest.raises(pv.PVSearchPolicyError, match="public_forced_singleton requires"):
        pv.recipe_payload(config)


def test_public_forced_singleton_off_ballot_requires_pfs():
    from shengji.train import pv_search_policy as pv
    from test_pv_admission_rules import ZeroEvaluator, predict

    env = releases.load(55)["env"]
    flag = "SHENGJI_PV_PUBLIC_FORCED_SINGLETON_OFF_BALLOT"
    message = "public_forced_singleton_off_ballot requires public_forced_singleton"
    assert pv.pv_env_recipe({**env, flag: "0"}) == pv.pv_env_recipe(env)
    with pytest.raises(pv.PVSearchPolicyError, match=message):
        pv.pv_env_recipe({**env, flag: "1"})
    with pytest.raises(pv.PVSearchPolicyError, match=f"{flag} must be 0 or 1"):
        pv.pv_env_recipe({**env, flag: "false"})
    config = pv.PVSearchConfig(checkpoint_sha256="a" * 64, public_forced_singleton_off_ballot=True)
    with pytest.raises(pv.PVSearchPolicyError, match=message):
        pv.recipe_payload(config)
    with pytest.raises(ValueError, match=message):
        pv.PolicyValueBot(predict, evaluator=ZeroEvaluator(), public_forced_singleton_off_ballot=True)


@pytest.mark.parametrize("off_ballot", [False, True])
def test_public_forced_singleton_reaches_the_r55_factory(
        release50_packages, release55_pair, monkeypatch, served_functions, off_ballot):
    import numpy as np

    from shengji.eval.served_config import registry_name
    from shengji.train.pv_search_policy import PUBLIC_FORCED_SINGLETON_OFF_BALLOT_RULE, recipe_payload
    from test_pv_public_forced_singleton import position

    env = releases.load(55)["env"]
    base = r53_local_env(release50_packages, release55_pair, env)
    pfs_flag = "SHENGJI_PV_PUBLIC_FORCED_SINGLETON"
    off_ballot_flag = "SHENGJI_PV_PUBLIC_FORCED_SINGLETON_OFF_BALLOT"
    assert registry_name(base) == registry_name({**base, pfs_flag: "0"}) == RELEASE55
    pfs_env = {**env, pfs_flag: "1"}
    pfs_base = r53_local_env(release50_packages, release55_pair, pfs_env)
    pfs_name = registry_name(pfs_base)
    assert "r39c3c8c9" in pfs_name.split("-")
    assert registry_name({**pfs_base, off_ballot_flag: "0"}) == pfs_name
    variant = {**pfs_env, off_ballot_flag: str(int(off_ballot))}
    name = registry_name(r53_local_env(release50_packages, release55_pair, variant))
    built_name, bot = r53_served_bot(release50_packages, release55_pair, monkeypatch,
                                 env={**variant, "SHENGJI_BOT": name})
    assert built_name == bot.policy_name == name
    tokens = name.split("-")
    assert "pfs" in tokens and ("pfso" in tokens) is off_ballot
    assert (name != pfs_name) is off_ballot
    payload = recipe_payload(bot.config)
    rule = "public_forced_singleton_off_ballot_rule"
    if off_ballot:
        assert payload[rule] == PUBLIC_FORCED_SINGLETON_OFF_BALLOT_RULE
    else:
        assert rule not in payload
    assert bot.config.public_forced_singleton and bot.public_forced_singleton
    assert bot.config.public_forced_singleton_off_ballot is off_ballot
    assert bot.public_forced_singleton_off_ballot is off_ballot
    assert bot.doomed_throw_reselect_exact_guard

    rnd = position()
    throw = ["BJ", "C7"]
    acts = [throw, ["BJ"]]
    worlds = [(rnd.hands, rnd.buried)]
    chosen = bot._select(rnd, 3, acts, np.array([2.0, 1.0]), worlds, exact=True)
    played = bot._swap_doomed_throw(rnd, 3, acts[chosen], worlds)
    assert chosen == 0 and played == (["C7"] if off_ballot else throw)
    assert bot._doomed_throw_record()["doomed_throw_reselect_fallback_forced"] is off_ballot
    rnd.play(3, played)
    if off_ballot:
        assert rnd.notice is None
    else:
        assert rnd.notice["forced"] == ["C7"]


@pytest.mark.parametrize("completed, following, cards, exact_eight, expected", [
    (0, True, 25, False, 12),
    (8, True, 9, False, 12),
    (9, True, 9, False, 8),
    (0, False, 25, False, 8),
    (8, True, 7, False, 8),
    (8, True, 8, False, 12),
    (8, True, 8, True, 8),
])
def test_early_follow_width_respects_trick_and_exact_boundaries(
        completed, following, cards, exact_eight, expected):
    from types import SimpleNamespace
    from shengji.train import pv_search_policy as pv
    from test_pv_admission_rules import ZeroEvaluator, predict

    config = pv.PVSearchConfig(
        checkpoint_sha256="f" * 64, candidates=8, exact_follow=True,
        exact_follow_max_cards=7, exact_follow_solver="compact-level",
        exact_follow_anytime_eight=exact_eight, early_follow_k12=True)
    bot = pv.PVSearchBot(predict, evaluator=ZeroEvaluator(), version=2, config=config,
                         checkpoint="/dev/null")
    rnd = SimpleNamespace(trick=SimpleNamespace(plays=[None] if following else []),
                          history=[None] * completed, hands=[["S3"] * cards] * 4)
    bot.candidates_lead_multi = 8
    assert bot._admission_k(rnd, (), ()) == (expected, expected == 12)
    assert bot._candidate_limit(rnd) == expected


def test_r55_early_follow_prices_twelve_through_served_search(
        release50_packages, release55_pair, monkeypatch, served_functions):
    import json
    from shengji.ai import belief_numpy as bn
    from shengji.eval.served_config import apply_overrides, registry_name
    from shengji.rl.replay_log import rebuild_round
    from shengji.train import pv_search_policy as pv

    monkeypatch.setattr(bn, "PREP_SECONDS", 60.0)
    base = releases.load(55)["env"]
    variant = apply_overrides(base, ["efk12"])
    variant["SHENGJI_BOT"] = registry_name(r53_local_env(release50_packages, release55_pair, variant))
    assert variant["SHENGJI_BOT"] != RELEASE55 and "efk12" in variant["SHENGJI_BOT"].split("-")
    events = json.loads((Path(__file__).parent / "fixtures/xmtj_round1.json").read_text())
    rnd = rebuild_round(events)
    plays = [event for event in events if event["e"] == "play"]
    for event in plays[:14]:
        rnd.play(event["seat"], event["attempted"])
    assert len(rnd.history) == 3 and len(rnd.trick.plays) == 2
    assert max(map(len, rnd.hands)) > 7

    ballots = []
    for env, width in ((base, 8), (variant, 12)):
        name, bot = r53_served_bot(release50_packages, release55_pair, monkeypatch, env=env, seed=7)
        assert name == bot.policy_name == env["SHENGJI_BOT"]
        assert bot.config.early_follow_k12 is bot.early_follow_k12 is (width == 12)
        root = copy.deepcopy(rnd)
        seat = root.turn
        # Isolate deterministic search work from host speed.
        bot.serving_budget_seconds = None
        bot.leaf_greedy_deadline_ms = 0
        played = bot.decide_play(root, seat)
        record = bot.last_decision_record
        assert record["schema"] == pv.RECORD_SCHEMA and record["work_complete"]
        assert bot._adaptive["k_used"] == len(record["admitted"]) == width
        assert record["worlds"] == 64 and record["value_evaluations"] == 64 * width
        assert record["unified"]["value_rows"] > 0 and record["unified"]["value_left"] == 0
        assert played == record["played"] and played in record["admitted"]
        root.play(seat, played)
        ballots.append(record["admitted"])
    assert ballots[1][:8] == ballots[0]



def test_trunk_sharing_preserves_distinct_weight_bytes_and_rejects_a_mismatch():
    from types import SimpleNamespace
    import numpy as np

    from shengji.ai.belief_numpy import BeliefNumpy
    from shengji.train.unified_slots import UnifiedSlotError, shared_trunk_belief

    def weight(value):
        array = np.array([value], dtype=np.float32)
        return np.ndarray(array.shape, dtype=array.dtype, buffer=array.tobytes())

    standalone = BeliefNumpy.__new__(BeliefNumpy)
    standalone.config, standalone.dtype = {}, np.dtype(np.float32)
    mutable = np.array([3], dtype=np.float32)
    mutable.setflags(write=False)
    standalone.w = {"equal": weight(1), "zero": weight(-0.0), "mutable": mutable}
    original = standalone.w.copy()
    trunk = SimpleNamespace(config={}, w={"equal": weight(1), "zero": weight(2), "mutable": weight(3)})
    model = SimpleNamespace(trunk=trunk, dtype=standalone.dtype)
    with pytest.raises(UnifiedSlotError, match="trunk is not"):
        shared_trunk_belief(standalone, model)
    assert all(standalone.w[key] is array for key, array in original.items())

    trunk.w["zero"] = weight(0.0)
    shared = shared_trunk_belief(standalone, model)
    aliased = standalone.w["equal"]
    assert aliased is shared.w["equal"] and aliased is not trunk.w["equal"]
    assert aliased.base is trunk.w["equal"].base
    assert standalone.w["zero"] is shared.w["zero"] is original["zero"]
    assert np.signbit(standalone.w["zero"][0])
    assert not np.signbit(trunk.w["zero"][0])
    assert standalone.w["mutable"] is mutable
    mutable.setflags(write=True)
    mutable[0] = 4
    assert trunk.w["mutable"][0] == 3

