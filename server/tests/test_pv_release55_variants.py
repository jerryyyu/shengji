"""Search variants on release 55's recipe (the served release's rollback): the public
forced singleton and unified trunk sharing.  Each
variant leaves release 55's name when off, changes it when on, and reaches the served factory on the
hash-pinned packages; the package tests fail, never skip, under ``SHENGJI_REQUIRE_PV_PACKAGE=1``.
"""
import pytest

import release_fixtures
import test_unified_serving
from shengji import releases
from release_fixtures import RELEASE55, r53_local_env, r53_served_bot

release50_packages = release_fixtures.release50_packages
release55_pair = release_fixtures.release55_pair
served_functions = test_unified_serving.served_functions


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


def test_public_forced_singleton_reaches_the_r55_factory(
        release50_packages, release55_pair, monkeypatch, served_functions):
    import numpy as np

    from shengji.eval.served_config import registry_name
    from test_pv_public_forced_singleton import position

    env = releases.load(55)["env"]
    base = r53_local_env(release50_packages, release55_pair, env)
    pfs_flag = "SHENGJI_PV_PUBLIC_FORCED_SINGLETON"
    assert registry_name(base) == registry_name({**base, pfs_flag: "0"}) == RELEASE55
    pfs_env = {**env, pfs_flag: "1"}
    name = registry_name(r53_local_env(release50_packages, release55_pair, pfs_env))
    assert "r39c3c8c9" in name.split("-")
    built_name, bot = r53_served_bot(release50_packages, release55_pair, monkeypatch,
                                     env={**pfs_env, "SHENGJI_BOT": name})
    assert built_name == bot.policy_name == name
    assert "pfs" in name.split("-")
    assert bot.config.public_forced_singleton and bot.public_forced_singleton
    assert bot.doomed_throw_reselect_exact_guard

    rnd = position()
    throw = ["BJ", "C7"]
    acts = [throw, ["BJ"]]
    worlds = [(rnd.hands, rnd.buried)]
    chosen = bot._select(rnd, 3, acts, np.array([2.0, 1.0]), worlds, exact=True)
    played = bot._played_cards(acts[chosen])
    assert chosen == 0 and played == throw
    assert bot._doomed_throw_record()["doomed_throw_reselect_fallback_forced"] is False
    rnd.play(3, played)
    assert rnd.notice["forced"] == ["C7"]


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

