"""Fixed-root checks for the timing and comparator labels."""
from pathlib import Path
import sys

import numpy as np
import pytest

from dev.r55stack import budget_follow
from shengji.train import pv_search_policy as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server/tests"))
from test_pv_exact_follow import eight_card_last_seat, predict, ZeroEvaluator


def fixture_bot(*, capped):
    bot = pv.PVSearchBot(predict, evaluator=ZeroEvaluator(), version=2,
        config=pv.PVSearchConfig(checkpoint_sha256="f" * 64, worlds=64, candidates=8,
                                 cap=4000, serving_budget_seconds=3, exact_follow=True,
                                 exact_follow_max_cards=7, exact_follow_solver="compact-level",
                                 exact_follow_anytime_eight=capped, exact_follow_eight_wall=capped),
        checkpoint="/dev/null", seed=7)
    bot.belief_worlds = True

    def worlds(rnd, seat, check):
        bot._last_sampling = {"belief_seed": 17, "belief_snapshot": "fixture"}
        return [(rnd.hands, rnd.buried)] * 64, 64

    bot._worlds = worlds
    bot.scores = lambda rnd, seat, actions, worlds: np.zeros((len(worlds), len(actions)))
    bot._value_means = lambda rnd, seat, actions, worlds, check: (np.arange(len(actions)), 1)
    return bot


@pytest.mark.parametrize("isolated", (False, True))
def test_diagnostic_times_only_play_and_labels_matched_picks(monkeypatch, isolated):
    rnd = eight_card_last_seat()
    candidate = fixture_bot(capped=True)
    control = fixture_bot(capped=False) if isolated else None
    ticks = iter([2.0, 2.25])
    monkeypatch.setattr(budget_follow, "perf_counter", lambda: next(ticks))
    result = budget_follow.diagnose(candidate, rnd, rnd.turn, control=control)
    expected = "r55_verified" if isolated else "same_stack_without_eight_card_rerank"
    assert result["eligible"] and result["baseline"] == expected
    assert result["follow_seconds"] == 0.25
    assert result["worlds"] == 64 and not result["full_censored"]
    assert 0 <= result["without_exact"] < len(result["pi_attacker_points"])
    assert 0 <= result["arm"] < len(result["pi_attacker_points"])
    assert 0 <= result["full"] < len(result["pi_attacker_points"])
    assert rnd.phase == "play" and len(rnd.trick.plays) == 3


@pytest.mark.parametrize("different", ("pick", "draw"))
def test_isolation_refuses_when_served_replay_differs(different):
    rnd = eight_card_last_seat()
    control = fixture_bot(capped=False)
    if different == "pick":
        control._value_means = lambda rnd, seat, actions, worlds, check: (-np.arange(len(actions)), 1)
    else:
        change = control._worlds

        def mismatched_worlds(rnd, seat, check):
            worlds, attempts = change(rnd, seat, check)
            control._last_sampling["belief_seed"] = None
            return worlds, attempts

        control._worlds = mismatched_worlds
    with pytest.raises(ValueError, match="did not reproduce"):
        budget_follow.diagnose(fixture_bot(capped=True), rnd, rnd.turn, control=control)


def test_budget_stack_uses_bd16_and_isolated_arm_uses_only_exact(monkeypatch):
    r55 = {"SHENGJI_BOT": "r55", "SHENGJI_PV_VALUE_DECLARE_EVERY_FIRST": "1"}
    bd16 = {**r55, "SHENGJI_BOT": "bd16", "SHENGJI_PV_VALUE_DECLARE_WORLDS": "16"}

    def side_envs(arm, _):
        assert arm == budget_follow.arms.BD16_ARM
        return r55, bd16, {}

    monkeypatch.setattr(budget_follow.arms, "side_envs", side_envs)
    monkeypatch.setattr(budget_follow.served_config, "registry_name",
                        lambda env: env["SHENGJI_BOT"] + "-wall")
    control, stack = budget_follow.environments([])
    assert control == r55
    assert stack == {**bd16, **budget_follow.EXACT_FLAGS, budget_follow.PFS_KEY: "1",
                     "SHENGJI_BOT": "bd16-wall"}
    _, isolate = budget_follow.environments([], isolated=True)
    assert isolate == {**r55, **budget_follow.EXACT_FLAGS, "SHENGJI_BOT": "r55-wall"}
