from pathlib import Path

import pytest

from dev.s171 import census
from dev.s176.capacity_search import replay
from server.scripts.belief_debug import room_log_decision
from shengji.engine import fast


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
