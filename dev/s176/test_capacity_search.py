from pathlib import Path
from random import Random
from types import SimpleNamespace

import numpy as np
import pytest

from dev.s171 import census
from dev.s176.capacity_search import _checked_first_draw, compare, replay
from server.scripts.belief_debug import room_log_decision
from shengji.ai.belief_numpy import encode_snapshot
from shengji.engine import fast
from shengji.train.pv_search_policy import PVSearchBudgetExceeded, PVSearchPolicyError


@pytest.fixture(scope="module")
def side():
    packages = [Path.home() / "model-vault" / name for name in ("prod-r52", "rt4-r55", "unified-winner")]
    if not fast.is_active() or not all(p.is_dir() for p in packages):
        pytest.skip("requires compiled engine and pinned R55 assets")
    return census.Side(census.served_env(packages))


def position(room, number, ply):
    log = Path.home() / "Projects/shengji/logs" / f"{room}.jsonl"
    if not log.exists():
        pytest.skip("requires the saved production position")
    return room_log_decision(log, number, ply)


@pytest.mark.parametrize("attempts", [7, 64])
def test_capacity_evidence_reaches_exact_follow_or_counts_shortfall(side, attempts):
    rnd, seat, prior = position("9ZY7", 40, 61)
    assert prior["history_fill_worlds"] == 41
    played, result, draws = replay(side, rnd, seat, prior, max_attempts=attempts)
    assert draws == [dict(requested=64, accepted=attempts, attempts=attempts,
                          shortfall=64 - attempts, seed=prior["belief_seed"], rejections={})]
    if attempts < 64:
        assert result["work_complete"] is False and result["error_stage"] == "capacity_shortfall"
        assert "exact_follow_scores" not in result
        return
    assert result["work_complete"] and result["exact_follow_worlds"] == 64
    assert result["history_valid_worlds"] == result["history_proposal_worlds"] == 64
    assert result["history_resampled_worlds"] == result["history_fill_worlds_all_draws"] == 0
    assert result["admitted"] == prior["admitted"] and played == prior["played"]
    assert result["exact_follow_scores"] == prior["exact_follow_scores"]


def test_capacity_worlds_reach_eight_card_pv_choice(side):
    rnd, seat, prior = position("TQDW", 9, 57)
    played, result, draws = replay(side, rnd, seat, prior, max_attempts=64)
    assert result["work_complete"] and result["belief_proposal"] == "capacity-product-v1"
    assert result["admitted"] == prior["admitted"] and draws[0]["accepted"] == 64
    assert played == ["C2"] and prior["played"] == ["H10"] and ["H8"] in result["admitted"]


def test_replay_rejection_consumes_an_attempt_without_losing_the_ballot(side, monkeypatch):
    from dev.s176 import independent_worlds

    rnd, seat, prior = position("9ZY7", 40, 61)
    original = independent_worlds.first_violation
    inject_rejection = True

    def reject_one(events, hands, ordering):
        nonlocal inject_rejection
        if inject_rejection and events:
            inject_rejection = False
            return 0
        return original(events, hands, ordering)

    monkeypatch.setattr(independent_worlds, "first_violation", reject_one)
    _, result, draws = replay(side, rnd, seat, prior, max_attempts=65)
    assert result["work_complete"] and result["exact_follow_worlds"] == 64
    assert result["history_rejections"] == sum(result["history_rejections_by_age"].values()) == 1
    assert draws[0]["attempts"] == 65 and draws[0]["rejections"] == {"history_rejections": 1}


def test_first_proposal_matches_seed_and_checks_fallback_snapshot():
    probabilities = np.full((54, 4), 0.25)
    rng = Random(2)
    reference = Random(2)
    reference.getrandbits(63)
    recorded = dict(belief_seed=53, belief_snapshot=encode_snapshot(probabilities))
    model = SimpleNamespace(marginals=lambda inputs: probabilities)
    calls = []

    def served_sample():
        calls.append(rng.getrandbits(63))
        model.marginals({})
        if len(calls) == 1:
            raise PVSearchPolicyError("shortfall", stage="capacity_shortfall")
        return "later draw"

    bot = SimpleNamespace(_belief_worlds=served_sample, sampler=SimpleNamespace(rng=rng), belief_model=model)
    checked = _checked_first_draw(bot, recorded)
    with pytest.raises(PVSearchPolicyError, match="shortfall"):
        bot._belief_worlds()
    assert checked == dict(seed=53, snapshot_match=True)
    assert bot._belief_worlds() == "later draw"
    assert calls == [recorded["belief_seed"], reference.getrandbits(63)]


def test_mismatched_first_snapshot_prevents_scoring_after_sample():
    model = SimpleNamespace(marginals=lambda inputs: np.full((54, 4), .25))
    rng = Random(2)

    def served_fallback():
        rng.getrandbits(63)
        model.marginals({})
        return "usable fallback worlds"

    bot = SimpleNamespace(_belief_worlds=served_fallback, sampler=SimpleNamespace(rng=rng), belief_model=model)
    checked = _checked_first_draw(bot, dict(belief_seed=53, belief_snapshot=encode_snapshot(np.zeros((54, 4)))))
    with pytest.raises(PVSearchPolicyError, match="differs from the saved decision snapshot"):
        bot._belief_worlds()
    assert checked == dict(seed=53, snapshot_match=False)


def test_paired_capacity_and_real_served_control(side):
    rnd, seat, prior = position("TQDW", 9, 57)
    report = compare(side, rnd, seat, prior, max_attempts=64)
    assert report["comparable"] and report["changed"] is True
    control, capacity = report["control"], report["capacity"]
    assert control["played"] == prior["played"] == ["H10"] and capacity["played"] == ["C2"]
    assert control["admitted"] == prior["admitted"] == capacity["admitted"]
    for arm in (control, capacity):
        assert arm["work_complete"] and not arm["deadline_hit"] and arm["seconds"] >= 0
        assert arm["snapshot_match"] and arm["seed"] == prior["belief_seed"]
        assert arm["serving_budget_seconds"] == control["serving_budget_seconds"] > 0
        assert arm["leaf_greedy_deadline_ms"] == control["leaf_greedy_deadline_ms"] > 0
    assert report["draws"][0]["seed"] == prior["belief_seed"]
    with pytest.raises(ValueError, match="did not reproduce the recorded play and admission"):
        compare(side, rnd, seat, {**prior, "admitted": list(reversed(prior["admitted"]))}, max_attempts=64)


@pytest.mark.parametrize("expire", [False, True])
def test_paired_capacity_fallback_reports_snapshot_and_attribution_gate(side, monkeypatch, expire):
    from dev.s176.independent_worlds import CapacityWorlds

    if expire:
        def timeout(self, *args, **kwargs):
            raise PVSearchBudgetExceeded("fixture expired after computing the public snapshot")

        monkeypatch.setattr(CapacityWorlds, "draw", timeout)
    rnd, seat, prior = position("9ZY7", 40, 61)
    report = compare(side, rnd, seat, prior, max_attempts=7)
    assert report["control"]["played"] == prior["played"]
    assert report["control"]["admitted"] == prior["admitted"]
    assert report["control"]["work_complete"]
    capacity = report["capacity"]
    assert not capacity["work_complete"] and capacity["deadline_hit"] is expire
    assert capacity["snapshot_match"] and capacity["seed"] == prior["belief_seed"]
    assert capacity["seconds"] >= 0
    assert capacity["error_stage"] == (None if expire else "capacity_shortfall")
    assert "exact_follow_scores" not in capacity
    assert not report["comparable"] and report["changed"] is None


def test_paired_control_timeout_cannot_attribute_a_difference(side, monkeypatch):
    from shengji.train.pv_search_policy import PVSearchBot

    original = PVSearchBot._belief_worlds

    def timeout_after_served_draw(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise PVSearchBudgetExceeded("fixture expired after the served draw")

    monkeypatch.setattr(PVSearchBot, "_belief_worlds", timeout_after_served_draw)
    rnd, seat, prior = position("TQDW", 9, 57)
    report = compare(side, rnd, seat, prior, max_attempts=64)
    assert report["control"]["deadline_hit"] and report["control"]["snapshot_match"]
    assert not report["control"]["work_complete"]
    assert report["capacity"]["work_complete"] and not report["capacity"]["deadline_hit"]
    assert not report["comparable"] and report["changed"] is None


@pytest.mark.parametrize("timing", [
    {"exact_follow_completed_count": 16, "exact_follow_skipped_count": 0, "worlds": 64},
    {"exact_follow_skipped_count": 2},
    {"adaptive_worlds_skipped_budget": True},
    {"lead_confirm_status": "skipped_budget"},
    {"exact_lead_status": "skipped_budget"},
])
def test_completed_play_can_still_have_clock_limited_evidence(timing):
    from dev.s176.capacity_search import _metrics

    metrics = _metrics({"work_complete": True, **timing})
    assert metrics["work_complete"] and metrics["deadline_hit"]
