"""Bounded contract tests for the fourth-seat ballot evaluator."""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server" / "tests"))

from shengji.ai.endgame import exhaustive_legal_actions  # noqa: E402
from test_endgame_compact import _play_round  # noqa: E402

from shengji.train import pv_exact_follow
from dev.s174 import ballot  # noqa: E402


def _fixture(kind):
    if kind == "pair":
        opening = ["C3", "C3"]
        follows = [["C4", "C4"], ["C6", "C6"]]
        hands = [opening + "H10 H8 S3 D8 CK C10 D4 H3".split(),
                 follows[0] + "H4 C9 D10 S2 SA C10 C7 D3".split(),
                 follows[1] + "H6 S4 SQ LJ D7 H5 S7 S9".split(),
                 "CJ CJ C5 C5 BJ H9 D2 H6 S2 D5".split()]
    else:
        opening = ["C3"]
        follows = [["C4"], ["C6"]]
        hands = ["C3 H10 H8 S3 D8 CK C10 C4 H3".split(),
                 "C4 H4 C6 D10 S2 SA C10 C7 D3".split(),
                 "C6 H6 S4 SQ LJ C3 H5 S7 S9".split(),
                 "C5 CJ BJ H9 D2 H6 S2 D5 S8".split()]
    root = _play_round(
        "H", "A", 0, hands,
        ["D9", "H2", "D6", "H7", "SK", "SK", "H2", "D9"],
        leader=0, attacker_points=35)
    for seat, cards in enumerate([opening, *follows]):
        root.play(seat, cards)
    actions = exhaustive_legal_actions(root, 3, max_hand_cards=len(root.hands[3]))
    return root, actions[:2]


def _stub_scores(monkeypatch):
    def score(_rnd, _seat, actions, _world, _cap, _nodes, guard, _attacker, *, points=False):
        guard()
        if points:
            return [10 + index for index, _ in enumerate(actions)], 0
        return [float(index) for index, _ in enumerate(actions)], 0

    monkeypatch.setattr(pv_exact_follow, "_world_scores_fresh_children", score)
    monkeypatch.setattr(ballot, "_full_reference", lambda *args, **kwargs: 0)
    monkeypatch.setattr(ballot, "_true_world_points", lambda *args, **kwargs: [10, 11])


def test_nine_single_evaluation_reaches_consumer(monkeypatch):
    rnd, admitted = _fixture("single")
    _stub_scores(monkeypatch)
    worlds = [(copy.deepcopy(rnd.hands), copy.deepcopy(rnd.buried))] * 64
    row = ballot.evaluate(rnd, 3, admitted, worlds, baseline_index=0,
                          value_means=[0.0, 1.0], max_nodes=100)
    assert row["completed_worlds"] == 64
    assert row["skipped_worlds"] == 0
    assert row["abandoned"] is None
    assert row["arm"] == 1
    assert row["full"] == 0 and not row["full_censored"]
    assert row["pi_attacker_points"] == [10, 11]


def test_ten_pair_is_eligible_but_ten_single_is_refused(monkeypatch):
    rnd, pair_actions = _fixture("pair")
    _stub_scores(monkeypatch)
    worlds = [(copy.deepcopy(rnd.hands), copy.deepcopy(rnd.buried))] * 64
    row = ballot.evaluate(rnd, 3, pair_actions, worlds, baseline_index=0,
                          value_means=[0.0, 1.0], max_nodes=100)
    assert row["completed_worlds"] == 64

    single = [rnd.hands[3][0]]
    with pytest.raises(ballot.ExactFollowRefusal, match="eight-card"):
        ballot.evaluate(rnd, 3, [single, pair_actions[0]], worlds,
                        baseline_index=0, value_means=[0.0, 1.0], max_nodes=100)


def test_expired_hard_deadline_preserves_served_choice_and_discards_counts(monkeypatch):
    root, actions = _fixture("single")
    _stub_scores(monkeypatch)
    row = ballot.evaluate(root, 3, actions, [(root.hands, root.buried)] * 64,
                          baseline_index=0, value_means=[0, 1], max_nodes=100, hard_deadline=0)
    assert (row["arm"], row["abandoned"], row["completed_worlds"], row["skipped_worlds"]) == (
        0, "hard_budget", None, None)
