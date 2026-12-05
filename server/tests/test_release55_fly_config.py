"""Release 55: the shipping ``fly.toml`` serves release 54 with the RT4 unified model.

Release 55 changes release 54's environment in four lines and the name (``RELEASE55_PAIRS``):
the unified readout package and the belief package become RT4's (``ut-rt4-e2951d35`` and
``ut-rt4-belief-35e225cf``; the belief package's trunk is the unified package's).  The registry
derives the name from them: the play digest, the bury digest and the three unified tokens move,
and the result is byte for byte the RT4 name S159 duelled against release 54 as served.  The
search, its rules, budgets, bury, declaration, the fast readout and the G3 A value and FT1 prior
bindings are release 54's.  Release 54's env is this one with the four lines undone
(``release54_env``, the documented rollback).

The served bot is built from the repo's ``fly.toml`` environment exactly as the server builds it
(the registry's import-time registration, then ``make_bot(SHENGJI_BOT)``) on the hash-pinned
packages, and one served lead goes through the server's own snapshot and commit path with every
unified slot filled from one trunk forward.  The package tests fail, never skip, under
``SHENGJI_REQUIRE_PV_PACKAGE=1`` (the CI package-gate step, which runs ``SHENGJI_FAST=1`` on the
compiled engine, the image's runtime).
"""
import asyncio
import copy
import hashlib
import json
import os
import random
from pathlib import Path
from types import SimpleNamespace

import pytest

from shengji import releases
from test_encoder_round_compat import REQUIRE_PACKAGE
from test_release46_fly_config import (RELEASE54_NAME, RELEASE54_PAIRS, RELEASE55_PAIRS,
                                       fly_env as served_env, release54_env)
from test_release50_fly_config import (PRIOR_SHA, PRIOR_VOLUME_PATH, VALUE_SHA, VALUE_VOLUME_PATH,
                                       release50_packages)  # noqa: F401
from test_release53_fly_config import BURY3_NAME, bot_env, local_env, release53_pair, served_bot  # noqa: F401
from test_unified_serving import served_functions  # noqa: F401
from test_pv_search_serving import _play_state

RT4_SHA = RELEASE55_PAIRS["SHENGJI_PV_UNIFIED_SHA256"]
RT4_BELIEF_SHA = RELEASE55_PAIRS["SHENGJI_PV_BELIEF_SHA256"]
RT4_VOLUME_PATH = RELEASE55_PAIRS["SHENGJI_PV_UNIFIED_CKPT"]
RT4_BELIEF_VOLUME_PATH = RELEASE55_PAIRS["SHENGJI_PV_BELIEF_CKPT"]
#: the hash-pinned RT4 pair (CI fetches both from the ``serving-packages`` release)
RT4_PAIR_VARS = ("SHENGJI_PV_RT4_UNIFIED_PACKAGE_PATH", "SHENGJI_PV_RT4_BELIEF_PACKAGE_PATH")
#: the RT4 name S159 confirmed against release 54 as served (+0.0612 [+0.0510, +0.0712] on
#: 7,840 fresh deals), byte for byte
RELEASE55 = ("pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm-la-"
             "dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-reac0a771-bury-"
             "hybrid-bwv-bbw-e191a6461fa8-sc8-usharee2951d35-uvaluee2951d35-ureplye2951d35-ufast")


@pytest.fixture(scope="module")
def release55_pair():
    """The hash-pinned RT4 pair named by ``RT4_PAIR_VARS``; missing FAILS under
    ``SHENGJI_REQUIRE_PV_PACKAGE=1``."""
    out = {}
    for var, sha, role in zip(RT4_PAIR_VARS, (RT4_SHA, RT4_BELIEF_SHA), ("unified", "belief")):
        value = os.environ.get(var)
        if not value:
            if REQUIRE_PACKAGE:
                pytest.fail(f"SHENGJI_REQUIRE_PV_PACKAGE=1 but {var} is unset")
            pytest.skip(f"set {' and '.join(RT4_PAIR_VARS)} (and SHENGJI_REQUIRE_PV_PACKAGE=1 in CI)")
        path = Path(value)
        if not path.exists():
            pytest.fail(f"pinned release-55 {role} package is missing: {path}")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        assert actual == sha, f"{role} package is {actual[:12]}, not the pinned {sha[:12]}"
        out[role] = path
    return out


def test_release55_is_release54_with_the_rt4_pairs():
    env = served_env()
    assert env["SHENGJI_BOT"] == RELEASE55
    assert {k: env[k] for k in RELEASE55_PAIRS} == RELEASE55_PAIRS
    r54 = release54_env(env)
    changed = {k for k in set(env) | set(r54) if env.get(k) != r54.get(k)}
    assert changed == {"SHENGJI_BOT", *RELEASE55_PAIRS}
    assert {k: r54[k] for k in RELEASE54_PAIRS} == RELEASE54_PAIRS
    assert r54["SHENGJI_BOT"] == RELEASE54_NAME == BURY3_NAME
    assert bot_env(env) == releases.load(55)["env"]
    assert bot_env(r54) == releases.load(54)["env"]


def test_the_volume_paths_derive_the_served_name(monkeypatch):
    """The name the server registers from the release-55 recipe (volume paths, hashes stood in for
    the files): release 54's with the play digest, the bury digest and the unified tokens moved."""
    from shengji.ai import cwv_policy
    from shengji.train import pv_search_policy as pv
    from shengji.train import unified_serving as serving

    by_path = {VALUE_VOLUME_PATH: VALUE_SHA, PRIOR_VOLUME_PATH: PRIOR_SHA,
               RT4_BELIEF_VOLUME_PATH: RT4_BELIEF_SHA}
    monkeypatch.setattr(cwv_policy, "checkpoint_id", lambda path: by_path[str(path)][:8])
    monkeypatch.setattr(pv, "file_sha256", lambda path: by_path[str(path)])
    env = served_env()
    served, = pv.singleton_registry_entries(**pv.pv_env_recipe(env))
    path, sha = serving.unified_env(env)
    assert (path, sha) == (RT4_VOLUME_PATH, RT4_SHA)
    assert serving.unified_name(served, sha, fast=serving.unified_fast(env)) == env["SHENGJI_BOT"] == RELEASE55
    flag = "SHENGJI_PV_POLICY_FALLBACK"
    assert pv.pv_env_recipe({**env, flag: "0"}) == pv.pv_env_recipe(env)
    assert pv.pv_env_recipe({**env, flag: "1"})["policy_fallback"] is True
    with pytest.raises(pv.PVSearchPolicyError, match="POLICY_FALLBACK must be 0 or 1"):
        pv.pv_env_recipe({**env, flag: "true"})
    gone = [t for t in RELEASE54_NAME.split("-") if t not in RELEASE55.split("-")]
    new = [t for t in RELEASE55.split("-") if t not in RELEASE54_NAME.split("-")]
    assert gone == ["r09a10415", "3a676f3c01ea", "ushare97c07be8", "uvalue97c07be8", "ureply97c07be8"]
    assert new == ["reac0a771", "e191a6461fa8", "usharee2951d35", "uvaluee2951d35", "ureplye2951d35"]


def test_strict_exact_lead_recipe_preserves_r55_off_and_requires_the_exact_guards(
        release50_packages, release55_pair, monkeypatch, served_functions):
    from shengji.eval.served_config import registry_name
    from shengji.train import pv_search_policy as pv

    env = releases.load(55)["env"]
    flag = "SHENGJI_PV_EXACT_LEAD_STRICT_SELECTION"
    assert registry_name(local_env(release50_packages, release55_pair, {**env, flag: "0"})) == RELEASE55
    variant = {**env, flag: "1"}
    name = registry_name(local_env(release50_packages, release55_pair, variant))
    built_name, bot = served_bot(release50_packages, release55_pair, monkeypatch,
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
    base = local_env(release50_packages, release55_pair, env)
    pfs_flag = "SHENGJI_PV_PUBLIC_FORCED_SINGLETON"
    off_ballot_flag = "SHENGJI_PV_PUBLIC_FORCED_SINGLETON_OFF_BALLOT"
    assert registry_name(base) == registry_name({**base, pfs_flag: "0"}) == RELEASE55
    pfs_env = {**env, pfs_flag: "1"}
    pfs_base = local_env(release50_packages, release55_pair, pfs_env)
    pfs_name = registry_name(pfs_base)
    assert "r39c3c8c9" in pfs_name.split("-")
    assert registry_name({**pfs_base, off_ballot_flag: "0"}) == pfs_name
    variant = {**pfs_env, off_ballot_flag: str(int(off_ballot))}
    name = registry_name(local_env(release50_packages, release55_pair, variant))
    built_name, bot = served_bot(release50_packages, release55_pair, monkeypatch,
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
    from shengji.ai import belief_numpy as bn
    from shengji.eval.served_config import apply_overrides, registry_name
    from shengji.rl.replay_log import rebuild_round
    from shengji.train import pv_search_policy as pv

    monkeypatch.setattr(bn, "PREP_SECONDS", 60.0)
    base = releases.load(55)["env"]
    variant = apply_overrides(base, ["efk12"])
    variant["SHENGJI_BOT"] = registry_name(local_env(release50_packages, release55_pair, variant))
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
        name, bot = served_bot(release50_packages, release55_pair, monkeypatch, env=env, seed=7)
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


def test_served_bot_is_release55(release50_packages, release55_pair, monkeypatch, served_functions):
    import weakref

    import numpy as np

    from shengji.ai import registry
    from shengji.ai.belief_numpy import decision_inputs
    from shengji.eval.singleton_challenger import SingletonChallengerBuryBot
    from shengji.train import pv_search_policy as pv
    from shengji.train.unified_serving import load_unified

    monkeypatch.setattr(pv, "_BELIEF_MODELS", {})
    standalone = pv._load_belief(release55_pair["belief"], RT4_BELIEF_SHA)
    model = load_unified(release55_pair["unified"], RT4_SHA)
    assert all(standalone.w[key] is not weight for key, weight in model.trunk.w.items())
    previous = [weakref.ref(weight) for weight in standalone.w.values()]
    metadata = standalone.metadata.copy()
    temperature = standalone.temperature
    rnd = _play_state()
    inputs = decision_inputs(rnd, rnd.turn, ())
    logits = standalone.logits(inputs)

    name, bot = served_bot(release50_packages, release55_pair, monkeypatch, env=served_env())
    assert name == bot.policy_name == RELEASE55
    assert isinstance(bot, SingletonChallengerBuryBot)
    assert bot.public_forced_singleton is False
    assert bot.unified_fast is True and bot.unified_sha256 == RT4_SHA
    assert bot.model_ids("play")["belief"] == RT4_BELIEF_SHA[:8]
    assert bot.serving_budget_seconds == 3.0 and bot.bury_serving_budget_seconds == 3.0
    assert bot.exact_lead_max_seconds == 1.6 and bot.lead_confirm == 0
    assert pv._load_belief(release55_pair["belief"], RT4_BELIEF_SHA) is standalone
    assert bot.unified_prior_model is model
    assert standalone.w is not model.trunk.w
    assert all(ref() is None for ref in previous)
    assert all(standalone.w[key] is bot.belief_model.w[key] and standalone.w[key] is not weight
               and standalone.w[key].base is weight.base and not weight.flags.writeable
               for key, weight in model.trunk.w.items())
    with pytest.raises(ValueError, match="WRITEABLE flag"):
        standalone.w["null_kv"].setflags(write=True)
    assert standalone.metadata == metadata and standalone.temperature == temperature
    assert standalone.package_sha256 == RT4_BELIEF_SHA
    np.testing.assert_array_equal(standalone.logits(inputs), logits)

    another = registry.make_bot(name, seed=7)
    bot.belief_model.logits(inputs)
    assert bot.belief_model.shared and another.belief_model.shared == {}


def test_trunk_sharing_preserves_distinct_weight_bytes_and_rejects_a_mismatch():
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


def test_greedy_lead_branch_reuse_needs_fast_unified():
    from shengji.train import unified_serving as unified
    from shengji.train.pv_search_policy import PVSearchPolicyError

    flag = unified.LEAD_BRANCH_REUSE_KEY
    env = releases.load(55)["env"]
    with pytest.raises(PVSearchPolicyError, match="must be 0 or 1"):
        unified.unified_registry_entries(environ={**env, flag: "yes"})
    for incompatible in ({}, {**env, unified.FAST_KEY: "0"}):
        with pytest.raises(PVSearchPolicyError, match="needs a unified package"):
            unified.unified_registry_entries(environ={**incompatible, flag: "1"})


@pytest.mark.parametrize("case", ["lead", "follow", "earlier", "greedy-deadline", "play-budget"])
def test_greedy_lead_branch_reuse_preserves_r55_prices_and_fallbacks(
        case, release50_packages, release55_pair, monkeypatch, served_functions):
    import numpy as np

    from shengji.ai import belief_numpy as bn
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine import fast
    from shengji.eval.served_config import apply_overrides, registry_name
    from shengji.train import policy_value_search as pvs, pv_search_policy as pv, unified_slots
    from shengji.train.unified_serving import LEAD_BRANCH_REUSE_KEY

    monkeypatch.setattr(bn, "PREP_SECONDS", 60.0)
    env = releases.load(55)["env"]
    base = local_env(release50_packages, release55_pair, env)
    assert registry_name({**base, LEAD_BRANCH_REUSE_KEY: "0"}) == RELEASE55
    variant = apply_overrides(env, ["lgfr"])
    variant["SHENGJI_BOT"] = registry_name(local_env(release50_packages, release55_pair, variant))
    assert variant["SHENGJI_BOT"] == RELEASE55 + "-lgfr"
    rnd = _play_state(2)
    heuristic = HeuristicBot()
    tricks = 12 if case == "earlier" else 13
    while len(rnd.history) < tricks:
        rnd.play(rnd.turn, heuristic.decide_play(rnd, rnd.turn))
    if case == "follow":
        rnd.play(rnd.turn, heuristic.decide_play(rnd, rnd.turn))

    def decide(recipe, reuse):
        name, bot = served_bot(release50_packages, release55_pair, monkeypatch, env=recipe, seed=0)
        assert name == bot.policy_name == recipe["SHENGJI_BOT"]
        assert bot.leaf_greedy_branch_reuse is reuse
        assert ("leaf_greedy_branch_reuse" in vars(bot)) is reuse
        assert bot.unified_sha256 == RT4_SHA and bot.model_ids("play")["belief"] == RT4_BELIEF_SHA[:8]
        assert bot.serving_budget_seconds == 3 and bot.leaf_greedy_deadline_ms == 2000
        finish, score = bot._greedy_finish, bot._score_leaves
        counts, matrix, worlds_seen, model_batches = [], [], [], []
        finished_leaves = {}
        child_counts = dict(requested=0, built=0)

        def witness(clones, target, gate, stats, prefix=None, guard=None):
            assert gate is not None and guard is not None
            counts.append(len(clones))
            if case in ("greedy-deadline", "play-budget"):
                with monkeypatch.context() as clock:
                    clock.setattr(pvs.time, "perf_counter", lambda: bot._leaf_greedy_deadline_at + 2)
                    if case == "play-budget":
                        gate()
                    return finish(clones, target, gate, stats, prefix, guard)
            return finish(clones, target, gate, stats, prefix, guard)

        def capture(root, seat, actions, worlds, check_budget=None, capture=None, leaf=None):
            assert capture is None
            values = np.full((len(worlds), len(actions)), np.nan)
            matrix.append(values)
            worlds_seen.append(tuple((tuple(map(tuple, hands)), tuple(kitty)) for hands, kitty in worlds))
            if case == "lead":
                for key, position in bot._leaf_greedy["cache"].items():
                    assert len(position.history) == len(root.history) + 1
                    assert position.trick is None or not position.trick.plays
                    trick = position.history[-1]
                    finished_leaves[key] = (
                        position.phase, position.turn, position.attacker_points,
                        tuple(map(tuple, position.hands)), tuple(position.buried),
                        trick.leader, trick.winner, trick.points,
                        tuple((play.seat, tuple(play.cards)) for play in trick.plays),
                        position.notice, position.message,
                    )
            return score(root, seat, actions, worlds, check_budget, values, leaf)

        def traced_model(method, name):
            def call(fused, planes, scalars):
                model_batches.append((
                    name, planes.shape, planes.dtype, hashlib.sha256(planes.tobytes()).digest(),
                    scalars.shape, scalars.dtype, hashlib.sha256(scalars.tobytes()).digest(),
                ))
                return method(fused, planes, scalars)
            return call

        memo_children = unified_slots._memo_reply_children

        def traced_children(build, aliases):
            def counted_build(*args):
                child_counts["built"] += 1
                return build(*args)

            cached = memo_children(counted_build, aliases)

            def request(*args):
                child_counts["requested"] += 1
                return cached(*args)

            return request

        bot._greedy_finish = witness
        bot._score_leaves = capture
        rng = bot.sampler.rng.getstate()
        root = copy.deepcopy(rnd)
        with monkeypatch.context() as trace:
            if case == "lead":
                model = bot.unified_value_model
                for method in ("leaf_value_probs_fused", "leaf_reply_logits_fused"):
                    trace.setattr(model, method, traced_model(getattr(model, method), method))
                trace.setattr(unified_slots, "_memo_reply_children", traced_children)
            move = bot.decide_play(root, root.turn)
        record = bot.last_decision_record
        if case == "play-budget":
            assert record["schema"] == pv.FALLBACK_SCHEMA and record["reason"] == "budget"
            assert not record["work_complete"] and not matrix
            assert bot.sampler.rng.getstate() == rng
        else:
            assert record["schema"] == pv.RECORD_SCHEMA and record["work_complete"]
            assert len(matrix) == 1 and np.isfinite(matrix[0]).all()
        assert len(counts) == 1
        root.play(root.turn, move)
        return SimpleNamespace(move=move, trick=root.trick, record=record, branches=counts[0],
                               matrix=matrix, worlds=worlds_seen, leaves=finished_leaves,
                               rng=bot.sampler.rng.getstate(), model_batches=model_batches,
                               child_counts=child_counts)

    off = decide(env, False)
    on = decide(variant, True)
    assert (on.move, on.trick, on.rng, on.worlds) == (off.move, off.trick, off.rng, off.worlds)
    assert on.branches == off.branches
    if case == "play-budget":
        return
    cuts = {arm: run.record["leaf_greedy_deadline_cut_leaves"]
            for arm, run in (("off", off), ("on", on))}
    for field in ("admitted", "admitted_indices", "selected_index", "played",
                  "value_evaluations", "model_ids", "worlds"):
        assert on.record[field] == off.record[field], cuts
    fired = case == "greedy-deadline"
    assert cuts == dict(off=512 if fired else 0, on=512 if fired else 0)
    assert on.record["leaf_greedy_deadline_fired"] is off.record["leaf_greedy_deadline_fired"] is fired
    if case == "lead":
        expected = {(tuple(action), world) for action in off.record["admitted"] for world in range(64)}
        assert len(expected) == on.branches == 512
        assert on.leaves.keys() == off.leaves.keys() == expected, cuts
        changed = [key for key in sorted(expected) if on.leaves[key] != off.leaves[key]]
        assert not changed, f"{len(changed)} changed rollout states, first {changed[:5]}, cuts {cuts}"
        assert on.model_batches and on.model_batches == off.model_batches
        assert off.child_counts == dict(requested=0, built=0)
        if fast.is_active():
            assert on.child_counts["requested"] > on.child_counts["built"] > 0
        else:
            assert on.child_counts == off.child_counts
    differing = np.argwhere(on.matrix[0] != off.matrix[0])
    np.testing.assert_array_equal(on.matrix[0], off.matrix[0],
                                  err_msg=f"first world/action differences {differing[:5].tolist()}, cuts {cuts}")
    np.testing.assert_array_equal(on.record["value_means"], off.record["value_means"],
                                  err_msg=f"greedy deadline cuts {cuts}")


def test_served_lead_runs_on_the_rt4_slots_through_the_server_path(
        release50_packages, release55_pair, tmp_path, monkeypatch, served_functions):
    """A lead above the exact bound through ``_paced_bot_step`` / ``_commit_bot_turn``: the search
    completes on RT4's belief worlds, and every root prior, value row and reply row of the
    decision comes from RT4's unified package, none left to the served nets."""
    from shengji.ai import belief_numpy as bn
    from shengji.api import server as srv
    from shengji.engine.game import Game
    from shengji.train import pv_search_policy as pv

    monkeypatch.setattr(bn, "PREP_SECONDS", 60.0)
    name, bot = served_bot(release50_packages, release55_pair, monkeypatch, env=served_env(), seed=7)
    assert name == RELEASE55
    bot.leaf_greedy_deadline_ms = 0
    bot.serving_budget_seconds = None
    rnd = _play_state()
    assert not rnd.trick.plays and max(map(len, rnd.hands)) > 7
    seat = rnd.turn

    async def scenario():
        game = Game(random.Random(0))
        game.round = rnd
        room = srv.Room(code="R55", game=game, bot=bot,
                        seats=[srv.Seat(str(s), is_bot=True) for s in range(4)], log_dir=tmp_path)
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        room.log_event = lambda kind, **data: None
        before = len(rnd.hands[seat])
        prepared = await srv._paced_bot_step(room, seat, minimum_turn_seconds=0)
        assert prepared is not None
        searched = prepared.decision.snapshot.bot_copy
        assert searched.policy_name == RELEASE55
        record = copy.deepcopy(searched.last_decision_record)
        cards = list(prepared.decision.cards)
        assert srv._commit_bot_turn(room, prepared)
        assert len(rnd.hands[seat]) == before - len(cards)
        return record

    record = asyncio.run(scenario())
    assert record["schema"] == pv.RECORD_SCHEMA and record["work_complete"]
    assert record["belief_fallback"] == 0 and record["belief_proposed"] >= 64
    unified = record["unified"]
    assert unified["package"] == RT4_SHA[:8]
    assert unified["shared"] == 1 and unified["missed"] == 0 and unified["trunk"] == 0
    assert unified["value_rows"] > 0 and unified["value_left"] == 0
    assert unified["reply_left"] == 0
    assert "singleton_challenger_applied" in record and "lead_confirm_status" not in record


def test_rollback_to_release54_restores_the_all_data_pair(
        release50_packages, release53_pair, monkeypatch, served_functions):
    env = release54_env(served_env())
    name, bot = served_bot(release50_packages, release53_pair, monkeypatch, env=env)
    assert name == bot.policy_name == RELEASE54_NAME
    assert bot.unified_sha256 == RELEASE54_PAIRS["SHENGJI_PV_UNIFIED_SHA256"]
    assert bot.model_ids("play")["belief"] == RELEASE54_PAIRS["SHENGJI_PV_BELIEF_SHA256"][:8]
    assert bot.bury_serving_budget_seconds == 3.0
