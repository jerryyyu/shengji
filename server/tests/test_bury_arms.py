"""The value-only, MC-on-all and wider-finalist bury arms.

Witnesses: arm selection fails closed and ``mc_all`` is ``mc``; the served name is
unchanged and every new arm registers under its own name; ``value`` plays the value
head's top-ranked candidate with no rollouts; ``mc`` rolls every candidate under the
incumbent margin; the finalist count is respected; a budget expiry returns the
incumbent with the receipt fields for each arm.
"""
import copy
import random
import tomllib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from shengji.ai import registry
from shengji.ai.mcbot import MCBot
from shengji.ai.smart import SmartBot
from shengji.api import debug
from shengji.train import cwv_bury_policy as policy
from shengji.train import pv_search_policy as pv
from shengji.train.cwv_bury_diagnostic import capture_state, reopen_state
from test_encoder_round_compat import PACKAGE_SHA as SERVED_PV_SHA
from test_cwv_bury_policy import _Evaluator, _Helper, _bury_state
from test_cwv_bury_serving import Evaluator
from release_fixtures import COMBO_KEYS

RELEASE38 = "pv-search-491ee4bf-w64-k8-div-rc-tb-la-r7092480e-bury-hybrid-5517ddbd7457"


def _fly_env():
    # The bury screen (v48bury) and its arm names are bound to RELEASE 38's play recipe.
    # Production is release 45 (release 38 + SHENGJI_PV_DOOMED_THROW_RESELECT, a selection rule
    # on doomed-throw leads only, + SHENGJI_PV_VALUE_DECLARE, a declaration rule, + the wide
    # value-only bury SHENGJI_PV_BURY_WIDE_VALUE/_K, release 45's bury chooser), so derive the
    # release-38 env as production minus those lines, which is exactly the documented release-38
    # rollback.
    env = _r49_env()
    assert env.get("SHENGJI_PV_DOOMED_THROW_RESELECT") == "1"
    return {k: v for k, v in env.items() if k not in (
        "SHENGJI_PV_DOOMED_THROW_RESELECT", "SHENGJI_PV_VALUE_DECLARE",
        "SHENGJI_PV_BURY_WIDE_VALUE", "SHENGJI_PV_BURY_WIDE_K")
        and k not in COMBO_KEYS}   # release 46's combo lines


def _names(monkeypatch, **overrides):
    from shengji.ai import cwv_policy
    monkeypatch.setattr(cwv_policy, "checkpoint_id", lambda path: SERVED_PV_SHA[:8])
    env = {**_fly_env(), **overrides}
    return list(pv.pv_registry_entries(**pv.pv_env_recipe(env)))


def test_arm_selection_fails_closed_and_mc_all_is_mc(monkeypatch):
    assert policy.canonical_arm("mc_all") == policy.canonical_arm("mc") == "mc"
    assert policy.canonical_arm("value") == "value"
    for bad in ("", "model", "hybrid-8", "mc-all", None):
        with pytest.raises(policy.BuryPolicyError, match="^unknown bury arm"):
            policy.canonical_arm(bad)
    env = _fly_env()
    assert pv.pv_env_recipe({**env, "SHENGJI_PV_BURY_ARM": "mc_all"})["bury_arm"] == "mc"
    assert pv.pv_env_recipe({**env, "SHENGJI_PV_BURY_ARM": "value"})["bury_arm"] == "value"
    wide = pv.pv_env_recipe({**env, "SHENGJI_PV_BURY_ALTERNATIVES": "8"})
    assert wide["bury_arm"] == "hybrid" and wide["bury_config"].alternatives == 8
    with pytest.raises(pv.PVSearchPolicyError, match="^unknown bury arm 'valu'$"):
        pv.pv_env_recipe({**env, "SHENGJI_PV_BURY_ARM": "valu"})
    # Registration itself refuses: nothing is registered under a guessed arm.
    for key, value in {**env, "SHENGJI_PV_BURY_ARM": "valu"}.items():
        if key.startswith("SHENGJI_PV_"):
            monkeypatch.setenv(key, value)
    before = set(registry.REGISTRY)
    with pytest.raises(pv.PVSearchPolicyError, match="^unknown bury arm 'valu'$"):
        registry._register_pv_search_from_env()
    assert set(registry.REGISTRY) == before
    # Below the environment boundary only identities are accepted.
    with pytest.raises(policy.BuryPolicyError, match="^unknown bury arm 'mc_all'$"):
        policy.CWVBuryBot(_Evaluator(), arm="mc_all")


def test_served_name_is_unchanged_and_each_arm_has_its_own(monkeypatch):
    assert _names(monkeypatch) == [RELEASE38]
    assert _names(monkeypatch, SHENGJI_PV_BURY_ALTERNATIVES="4") == [RELEASE38]
    play = RELEASE38[:RELEASE38.index("-bury-")]
    arms = {
        "value": dict(SHENGJI_PV_BURY_ARM="value"),
        "mc_all": dict(SHENGJI_PV_BURY_ARM="mc_all"),
        "hybrid-8": dict(SHENGJI_PV_BURY_ALTERNATIVES="8"),
        "hybrid-16": dict(SHENGJI_PV_BURY_ALTERNATIVES="16"),
    }
    names = {label: _names(monkeypatch, **env)[0] for label, env in arms.items()}
    assert names == {
        "value": play + "-bury-value-ca98e87724cf",
        "mc_all": play + "-bury-mc-cc4d2fdd0e22",
        "hybrid-8": play + "-bury-hybrid-a267d2fa10fe",
        "hybrid-16": play + "-bury-hybrid-18e6d99b596d",
    }
    assert len({RELEASE38, *names.values()}) == 5
    assert names["mc_all"] == _names(monkeypatch, SHENGJI_PV_BURY_ARM="mc")[0]


def _stub(monkeypatch, rnd, extra, means, roll=None):
    """Stubbed ballot, worlds and value ranking; ``roll`` is the MC stage."""
    incumbent = list(SmartBot().decide_bury(rnd, rnd.banker))
    hand = rnd.hands[rnd.banker]
    candidates = [incumbent] + [list(hand[i:i + 8]) for i in range(1, extra + 1)]
    monkeypatch.setattr(policy, "bury_candidates", lambda _rnd, _bot: copy.deepcopy(candidates))
    monkeypatch.setattr(policy, "make_bot", lambda _name, *, seed: _Helper(seed))
    monkeypatch.setattr(policy, "sample_worlds",
                        lambda bot, _rnd, _seat, n: ([("w",)] * n, n))
    monkeypatch.setattr(policy, "score_bury_candidates", lambda _rnd, local, worlds, *_a, **_k:
                        np.repeat(np.asarray([means], dtype=float), len(worlds), axis=0))

    def refuse(*_args, **_kwargs):
        raise AssertionError("this arm must not roll out")

    monkeypatch.setattr(policy, "rollout_bury_values", refuse if roll is None else roll)
    return candidates


def test_value_plays_the_top_value_ranked_candidate_without_rollouts(monkeypatch):
    rnd = _bury_state(9)
    candidates = _stub(monkeypatch, rnd, 5, [0, 1, 9, 2, 3, 4])
    bot = policy.make_cwv_bury_bot(_Evaluator(), seed=13, arm="value")
    assert bot.decide_bury(rnd, rnd.banker) == candidates[2]
    record = bot.last_bury_record
    assert record["arm"] == "value" and record["picked_index"] == 2
    assert record["model_means"] == [0, 1, 9, 2, 3, 4]
    assert record["mc_evidence"] is None and record["mc_rollouts"] == 0
    assert (record["candidate_count"], record["finalist_count"]) == (6, 0)
    assert record["fallback_reason"] is None
    assert record["model_worlds"] == 32 and record["selection_worlds"] == 0
    assert record["model_positions"] == 6 * 32
    # A ranking is not an MC value label: the data writer refuses it.
    with pytest.raises(policy.BuryPolicyError, match="^searched bury is missing MC evidence$"):
        policy.trajectory_bury_record(record)
    # No margin: any lead over the incumbent is played; an exact tie keeps it.
    _stub(monkeypatch, rnd, 5, [0, 1e-9, 0, 0, 0, 0])
    bot.decide_bury(rnd, rnd.banker)
    assert bot.last_bury_record["picked_index"] == 1
    _stub(monkeypatch, rnd, 5, [3, 3, 3, 3, 3, 3])
    assert bot.decide_bury(rnd, rnd.banker) == candidates[0]


@pytest.mark.parametrize("gain, picked", [(4, 0), (5, 3), (6, 3)])
def test_mc_all_rolls_every_candidate_and_respects_the_margin(monkeypatch, gain, picked):
    rnd = _bury_state(9)
    seen = {}

    def roll(_rnd, local, worlds, _bot):
        seen["local"] = [list(c) for c in local]
        points = np.full((len(worlds), len(local)), 60, dtype=np.int64)
        points[:, 3] = 60 - gain          # attacker points: lower is better for the banker
        return np.zeros(points.shape), points

    candidates = _stub(monkeypatch, rnd, 6, [0] * 7, roll)
    monkeypatch.setattr(_Helper, "MARGIN", 5.0)
    bot = policy.make_cwv_bury_bot(_Evaluator(), seed=13, arm=policy.canonical_arm("mc_all"))
    assert bot.decide_bury(rnd, rnd.banker) == candidates[picked]
    assert seen["local"] == candidates
    record = bot.last_bury_record
    assert record["arm"] == "mc" and record["model_means"] is None
    assert (record["candidate_count"], record["finalist_count"]) == (7, 7)
    assert record["mc_rollouts"] == 7 * 32
    assert record["mc_evidence"]["candidate_indices"] == list(range(7))
    assert record["mc_evidence"]["incumbent_margin"] == 5.0


@pytest.mark.parametrize("alternatives", [4, 8, 16])
def test_hybrid_finalist_count_is_respected(monkeypatch, alternatives):
    rnd = _bury_state(9)
    seen = {}

    def roll(_rnd, local, worlds, _bot):
        seen["local"] = len(local)
        shape = (len(worlds), len(local))
        return np.zeros(shape), np.zeros(shape, dtype=np.int64)

    _stub(monkeypatch, rnd, 11, list(range(12)), roll)
    bot = policy.make_cwv_bury_bot(
        _Evaluator(), seed=13, arm="hybrid",
        bury_config=policy.CWVBuryConfig(alternatives=alternatives))
    bot.decide_bury(rnd, rnd.banker)
    record = bot.last_bury_record
    finalists = min(alternatives, 11) + 1          # the incumbent is always rolled
    assert seen["local"] == record["finalist_count"] == len(record["shortlist"]) == finalists
    assert record["shortlist"] == [0] + list(range(12 - finalists + 1, 12))
    assert record["candidate_count"] == 12 and record["mc_rollouts"] == finalists * 32


@pytest.mark.parametrize("arm, alternatives, where, finalists, rolled, positions", [
    ("value", 2, "model", None, 0, None),      # ranking interrupted: unknown, not zero
    ("mc", 2, "rollout", "all", 2, 0),         # no ranking stage: a true zero
    ("hybrid", 2, "rollout", 3, 2, 12),        # ranking complete: 6 candidates x 2 worlds
    ("hybrid", 4, "rollout", 5, 2, 12),
])
def test_budget_expiry_falls_back_with_the_receipt(monkeypatch, arm, alternatives, where,
                                                   finalists, rolled, positions):
    clock = SimpleNamespace(value=0.0)
    monkeypatch.setattr(policy, "time", SimpleNamespace(perf_counter=lambda: clock.value))
    rollout = MCBot._rollout_from_bury
    count = [0]

    def timed_rollout(self, *args, **kwargs):
        result = rollout(self, *args, **kwargs)
        count[0] += 1
        if count[0] == 3:                 # the third rollout runs past the deadline
            clock.value = 2.0
        return result

    class TimedEvaluator(Evaluator):
        def score(self, positions, seat, **kwargs):
            if where == "model":
                clock.value = 2.0
            return super().score(positions, seat, **kwargs)

    monkeypatch.setattr(MCBot, "_rollout_from_bury", timed_rollout)
    rnd = reopen_state(capture_state(65))
    player = policy.CWVBuryBot(
        TimedEvaluator(), seed=73, arm=arm, serving_budget_seconds=1.0,
        bury_config=policy.CWVBuryConfig(max_candidates=6, model_worlds=2,
                                         selection_worlds=2, alternatives=alternatives))
    before = player.rng.getstate()
    assert player.decide_bury(rnd, rnd.banker) == SmartBot().decide_bury(rnd, rnd.banker)
    assert player.rng.getstate() == before and rnd.phase == "bury"
    record = player.last_bury_record
    assert record["schema"] == "cwv-bury-fallback-v1" and record["arm"] == arm
    assert record["reason"] == record["fallback_reason"] == "budget"
    assert record["work_complete"] is False and record["elapsed_seconds"] == 2.0
    assert record["candidate_count"] == 6
    assert record["finalist_count"] == (6 if finalists == "all" else finalists)
    # Only rollouts that finished inside the budget are counted.
    assert record["mc_rollouts"] == rolled and count[0] == (0 if arm == "value" else 3)
    assert record["model_positions"] == positions
    assert "mc_evidence" not in record


def test_search_error_fallback_and_complete_receipts_carry_the_fields():
    class FailingEvaluator(Evaluator):
        def score(self, *args, **kwargs):
            raise RuntimeError("boom")

    rnd = reopen_state(capture_state(65))
    config = policy.CWVBuryConfig(max_candidates=6, model_worlds=2, selection_worlds=2,
                                  alternatives=2)
    failed = policy.CWVBuryBot(FailingEvaluator(), seed=73, arm="value", bury_config=config,
                               serving_budget_seconds=30.0)
    assert failed.decide_bury(rnd, rnd.banker) == SmartBot().decide_bury(rnd, rnd.banker)
    record = failed.last_bury_record
    assert record["fallback_reason"] == "search-error" and record["error_class"] == "RuntimeError"
    assert (record["candidate_count"], record["finalist_count"], record["mc_rollouts"]) == (6, None, 0)
    assert record["model_positions"] is None
    for arm, finalists in (("heuristic", 0), ("value", 0), ("mc", 6), ("hybrid", 3)):
        player = policy.CWVBuryBot(Evaluator(), seed=73, arm=arm, bury_config=config,
                                   serving_budget_seconds=30.0)
        player.decide_bury(rnd, rnd.banker)
        record = player.last_bury_record
        assert record["schema"] == "cwv-bury-policy-v1" and record["arm"] == arm
        assert record["fallback_reason"] is None and record["elapsed_seconds"] >= 0
        assert record["candidate_count"] == len(record["candidates"]) == (1 if arm == "heuristic" else 6)
        assert record["finalist_count"] == finalists
        assert record["mc_rollouts"] == finalists * 2


def test_value_arm_xray_shows_the_ranked_pool_without_mc_columns():
    rnd = reopen_state(capture_state(65))
    player = policy.CWVBuryBot(
        Evaluator(), seed=73, arm="value",
        bury_config=policy.CWVBuryConfig(max_candidates=6, model_worlds=2,
                                         selection_worlds=2, alternatives=2))
    view = debug._bury_xray(rnd, rnd.banker, player)
    assert view["mode"] == "value" and view["fallback"] is False
    assert view["reason"] == "value-head-top-ranked" and view["margin"] is None
    assert len(view["candidates"]) == 6 and view["work"]["candidate_rollouts"] == 0
    assert all(row["banker_avg"] is None and row["worlds"] == 0 for row in view["candidates"])
    assert sum(row["bot_buries"] for row in view["candidates"]) == 1


def _r49_env():
    """Release 49's ``fly.toml`` env: the repo's, with release 50 rolled back (the
    release-49 recipe the identities in this module are derived from)."""
    from release_fixtures import release_env
    return release_env(49)
