"""Unit and strategy-fusion proof tests for AlphaMu (αμ) endgame search."""
from __future__ import annotations

import numpy as np
import pytest

from dev.alphamu_endgame.eval_subgame import evaluate_alphamu_vs_pimc
from dev.alphamu_endgame.pareto import (
    dominates,
    is_pruned_by_front,
    pareto_max,
    pareto_min_product,
    strictly_dominates,
)
from dev.alphamu_endgame.solver import (
    AlphaMuBudgetExceeded,
    AlphaMuConfig,
    _advance_with_public_event,
    _public_state_key,
    solve_alphamu,
    solve_pimc_baseline,
)
from shengji.engine.cards import BJ, LJ, Ordering
from shengji.engine.round import Round, Trick, TrickPlay


def _minimal_round(hands: list[list[str]], buried: list[str] | None = None) -> Round:
    r = Round(trump_rank="2", banker=0)
    r.trump_suit = "S"
    r.ordering = Ordering("S", "2")
    r.phase = "play"
    r.turn = 0
    r.trick = Trick(leader=0)
    r.buried = list(buried or ["C3", "C4", "C5", "C6", "C7", "C8", "C9", "C10"])
    r.hands = [list(h) for h in hands]
    return r


def test_pareto_front_dominance_and_min_product():
    assert dominates((1.0, 0.5), (1.0, 0.2))
    assert strictly_dominates((1.0, 0.5), (1.0, 0.2))
    assert not dominates((1.0, 0.2), (0.5, 0.5))

    front = pareto_max([(1.0, 0.0), (0.5, 0.5), (0.4, 0.4), (0.0, 1.0), (0.8, 0.0)])
    # (0.4, 0.4) is dominated by (0.5, 0.5); (0.8, 0.0) is dominated by (1.0, 0.0).
    assert set(front) == {(1.0, 0.0), (0.5, 0.5), (0.0, 1.0)}
    assert is_pruned_by_front((0.4, 0.5), front)
    assert not is_pruned_by_front((0.6, 0.6), front)

    # MIN product combines opponent choices conservatively via element-wise min.
    min_front = pareto_min_product([[(1.0, 0.2), (0.3, 0.9)], [(0.8, 0.6)]])
    assert set(min_front) == {(0.8, 0.2), (0.3, 0.6)}


def test_alphamu_matches_exact_minimax_on_single_world():
    """With W=1 (perfect information), AlphaMu and PIMC must agree identically."""
    hw = [
        [BJ, "HA", "DA"],
        ["S3", "H5", "D5"],
        ["S4", "H3", "D3"],
        ["S6", "H4", "D4"],
    ]
    r = _minimal_round(hw)
    worlds = [(hw, list(r.buried))]
    cfg = AlphaMuConfig(max_tricks=None, action_cap=16, root_action_cap=16)

    am = solve_alphamu(r, 0, worlds, config=cfg)
    pm = solve_pimc_baseline(r, 0, worlds, config=cfg)
    assert np.isclose(am.expected_value, pm.expected_value)
    assert np.isclose(am.outcome_vector[0], pm.expected_value)


def test_alphamu_beats_pimc_on_real_round_strategy_fusion_trap():
    """Canonical strategy-fusion proof on a real Sheng Ji 2-trick endgame:

    Two worlds share the exact same public trick-1 outcome when seat 0 leads
    BJ (fusion trap) or LJ (safe move):
      - Under BJ, seat 0 leads trick 2 with a choice of HA vs DA:
          * World 0: HA -> +1.0, DA -> -1.0
          * World 1: HA -> -1.0, DA -> +1.0
        PIMC solves world 0 and world 1 separately, cheating by picking HA in
        world 0 and DA in world 1 -> hallucinates expected value +1.0 for BJ!
        AlphaMu enforces ONE shared trick-2 move across both indistinguishable
        worlds -> accurately scores BJ at 0.0.
      - Under LJ, HA scores +0.4 in both worlds -> AlphaMu picks LJ (+0.4)
        while PIMC falls for the BJ fusion trap (+1.0)!
    """
    # Only one legal reply per opponent on trick 1 (each holds 1 card of matching/forced play)
    # so both worlds produce identical public trick-1 plays while hidden trick-2 cards differ.
    hw0 = [
        [BJ, LJ, "HA", "DA"],
        ["C2", "H8", "D3", "D4"],
        ["D5", "H3", "H4", "D6"],
        ["D7", "H9", "H5", "D8"],
    ]
    hw1 = [
        [BJ, LJ, "HA", "DA"],
        ["C2", "H9", "D3", "D4"],
        ["D5", "H3", "H4", "D6"],
        ["D7", "H8", "H5", "D8"],
    ]
    r = _minimal_round(hw0)
    worlds = [(hw0, list(r.buried)), (hw1, list(r.buried))]

    def trap_leaf_value(clone: Round, root_seat: int) -> float:
        t0 = clone.history[0].plays[0].cards[0]
        t1 = clone.history[1].plays[0].cards[0]
        is_w0 = ("H8" in clone.hands[1]) or any(
            p.seat == 1 and "H8" in p.cards for t in clone.history for p in t.plays
        )
        if t0 == BJ:
            if t1 == "HA":
                return 1.0 if is_w0 else -1.0
            if t1 == "DA":
                return -1.0 if is_w0 else 1.0
            return -0.5
        return 0.4 if t1 == "HA" else -0.2

    # Restrict each opponent on trick 1 to 1 card per world via tiny 2-card hands so
    # both worlds have identical trick-1 public plays and exact 2-trick leaf evaluation.
    hw0_small = [
        [BJ, LJ, "HA", "DA"],
        ["C2", "H8", "C3", "C4"],
        ["D5", "C5", "C6", "C7"],
        ["D7", "H9", "C8", "C9"],
    ]
    hw1_small = [
        [BJ, LJ, "HA", "DA"],
        ["C2", "H9", "C3", "C4"],
        ["D5", "C5", "C6", "C7"],
        ["D7", "H8", "C8", "C9"],
    ]
    r_small = _minimal_round(hw0_small)
    worlds_small = [(hw0_small, list(r_small.buried)), (hw1_small, list(r_small.buried))]
    cfg = AlphaMuConfig(max_tricks=2, action_cap=None, root_action_cap=None, exact=True)

    pm = solve_pimc_baseline(
        r_small, 0, worlds_small, root_actions=[[BJ], [LJ]], config=cfg, leaf_value_fn=trap_leaf_value
    )
    am = solve_alphamu(
        r_small, 0, worlds_small, root_actions=[[BJ], [LJ]], config=cfg, leaf_value_fn=trap_leaf_value
    )
    # PIMC falls for the strategy-fusion trap (BJ = +1.0 > LJ = +0.4).
    assert pm.action == (BJ,)
    assert np.isclose(pm.expected_value, 1.0)
    # AlphaMu rejects the fusion trap (BJ = 0.0) and selects the true optimal move LJ (+0.4).
    assert am.action == (LJ,)
    assert np.isclose(am.expected_value, 0.4)
    assert am.exact is True

    # Confirm the paired subgame benchmark records positive true-value gain for AlphaMu.
    true_vals = {(BJ,): 0.0, (LJ,): 0.4}
    bench = evaluate_alphamu_vs_pimc(
        [(r_small, 0, worlds_small)],
        true_value_fn=lambda _r, _s, act: true_vals[tuple(act)],
        config=cfg,
        leaf_value_fn=trap_leaf_value,
    )
    assert bench["disagreements"] == 1
    assert bench["mean_delta"] > 0.0


def test_partner_hidden_cards_cannot_signal_when_visible_play_is_identical():
    """Witness: swapping two unplayed clubs between partner (seat 2) and opponent
    (seat 3) alongside the hidden heart swap must NOT let root branch on partner's
    hidden hand when partner plays the exact same forced card S3 in both worlds."""
    # After BJ (trump), seat 1 is forced to play C2 (only trump), seat 2 (partner)
    # is forced to play S3 (only trump), seat 3 is forced to play S4 (only trump).
    # Partner holds C5 in w0 and C8 in w1 (swapped with seat 3), so partner hands
    # differ, yet the visible plays (C2, S3, S4) are IDENTICAL in both worlds!
    hw0 = [
        [BJ, LJ, "HA", "DA"],
        ["C2", "H8", "C3"],
        ["S3", "C5", "C6"],
        ["S4", "H9", "C8"],
    ]
    hw1 = [
        [BJ, LJ, "HA", "DA"],
        ["C2", "H9", "C3"],
        ["S3", "C8", "C6"],
        ["S4", "H8", "C5"],
    ]
    r = _minimal_round(hw0)
    worlds = [(hw0, list(r.buried)), (hw1, list(r.buried))]

    def trap_leaf_value(clone: Round, _root_seat: int) -> float:
        t0 = clone.history[0].plays[0].cards[0]
        t1 = clone.history[1].plays[0].cards[0]
        is_w0 = ("H8" in clone.hands[1]) or any(
            p.seat == 1 and "H8" in p.cards for t in clone.history for p in t.plays
        )
        if t0 == BJ:
            if t1 == "HA":
                return 1.0 if is_w0 else -1.0
            if t1 == "DA":
                return -1.0 if is_w0 else 1.0
            return -0.5
        return 0.4 if t1 == "HA" else -0.2

    for pruning in (True, False):
        cfg = AlphaMuConfig(max_tricks=2, enable_pareto_pruning=pruning, exact=True)
        am = solve_alphamu(
            r, 0, worlds, root_actions=[[BJ], [LJ]], config=cfg, leaf_value_fn=trap_leaf_value
        )
        assert am.action == (LJ,)
        assert np.isclose(am.expected_value, 0.4)
        # Verify BJ's shared-choice vector has mean 0.0 (not (+1, +1)).
        am_bj = solve_alphamu(
            r, 0, worlds, root_actions=[[BJ]], config=cfg, leaf_value_fn=trap_leaf_value
        )
        assert np.isclose(am_bj.expected_value, 0.0)


def test_subgroup_projection_does_not_unsoundly_prune_winning_candidate():
    """Relative to (0, 0), a candidate earning (-1, +2) across two public subgroups
    loses on subgroup 0 yet wins in mean (+0.5 > 0.0) and MUST NOT be pruned."""
    # Seat 1 has S3 in world 0 and S4 in world 1 -> after trick 1, the two worlds
    # split into two distinct public subgroups!
    hw0 = [
        [BJ, LJ, "HA"],
        ["S3", "D3", "C3"],
        ["D5", "C5", "H5"],
        ["D7", "C7", "H7"],
    ]
    hw1 = [
        [BJ, LJ, "HA"],
        ["S4", "D3", "C3"],
        ["D5", "C5", "H5"],
        ["D7", "C7", "H7"],
    ]
    r = _minimal_round(hw0)
    worlds = [(hw0, list(r.buried)), (hw1, list(r.buried))]

    def asymmetric_leaf(clone: Round, _root_seat: int) -> float:
        t0 = clone.history[0].plays[0].cards[0]
        saw_s3 = any(p.seat == 1 and "S3" in p.cards for p in clone.history[0].plays)
        if t0 == BJ:
            return 0.0
        # LJ earns -1.0 in world 0 (subgroup 0) and +2.0 in world 1 (subgroup 1).
        return -1.0 if saw_s3 else 2.0

    # Evaluate BJ first so alpha_front contains (0.0, 0.0) when LJ is searched.
    cfg_pruned = AlphaMuConfig(max_tricks=2, enable_pareto_pruning=True, exact=True)
    cfg_unpruned = AlphaMuConfig(max_tricks=2, enable_pareto_pruning=False, exact=True)
    res_p = solve_alphamu(
        r, 0, worlds, root_actions=[[BJ], [LJ]], config=cfg_pruned, leaf_value_fn=asymmetric_leaf
    )
    res_u = solve_alphamu(
        r, 0, worlds, root_actions=[[BJ], [LJ]], config=cfg_unpruned, leaf_value_fn=asymmetric_leaf
    )
    assert res_p.action == (LJ,) == res_u.action
    assert res_p.outcome_vector == (-1.0, 2.0) == res_u.outcome_vector
    assert np.isclose(res_p.expected_value, 0.5)


def test_exact_mode_refuses_truncation_and_matches_unpruned_exhaustive_oracle():
    """Exact mode refuses silent legal/front truncation, and pruned AlphaMu matches
    unpruned exhaustive search identically on a full-terminal 2-world endgame."""
    hw0 = [
        [BJ, "HA", "DA"],
        ["S3", "H5", "D5"],
        ["S4", "H3", "D3"],
        ["S6", "H4", "D4"],
    ]
    hw1 = [
        [BJ, "HA", "DA"],
        ["S3", "D5", "H4"],
        ["S4", "H3", "D3"],
        ["S6", "H5", "D4"],
    ]
    r = _minimal_round(hw0)
    worlds = [(hw0, list(r.buried)), (hw1, list(r.buried))]

    # Silent action truncation under exact=True must fail closed.
    with pytest.raises(AlphaMuBudgetExceeded, match="truncated"):
        solve_alphamu(r, 0, worlds, config=AlphaMuConfig(action_cap=1, root_action_cap=1, exact=True))

    # Full terminal exact solve: pruned vs unpruned exhaustive must match bit-for-bit.
    res_pruned = solve_alphamu(
        r, 0, worlds, config=AlphaMuConfig(max_tricks=None, enable_pareto_pruning=True, exact=True)
    )
    res_unpruned = solve_alphamu(
        r, 0, worlds, config=AlphaMuConfig(max_tricks=None, enable_pareto_pruning=False, exact=True)
    )
    assert res_pruned.exact is True
    assert res_unpruned.exact is True
    assert np.isclose(res_pruned.expected_value, res_unpruned.expected_value)
    assert res_pruned.outcome_vector == res_unpruned.outcome_vector
    assert res_pruned.action == res_unpruned.action


def test_alphamu_budget_cap_fails_closed():
    hw = [
        [BJ, LJ, "HA", "DA"],
        ["S3", "H5", "D5", "C3"],
        ["S4", "H3", "D3", "C4"],
        ["S6", "H4", "D4", "C6"],
    ]
    r = _minimal_round(hw)
    cfg = AlphaMuConfig(max_tricks=None, max_nodes=3)
    with pytest.raises(AlphaMuBudgetExceeded):
        solve_alphamu(r, 0, [(hw, list(r.buried))], config=cfg)


def test_illegal_supplied_root_follow_is_rejected_by_both_solvers():
    """Following H6 with HA and DA in hand must reject an illegal DA root action
    in both solve_alphamu and solve_pimc_baseline before trusted rollout."""
    hw = [
        ["H6", "D3"],
        ["HA", "DA"],
        ["H3", "D4"],
        ["H4", "D5"],
    ]
    r = _minimal_round(hw)
    r.play(0, ["H6"])
    assert r.turn == 1
    worlds = [([list(h) for h in r.hands], list(r.buried))]

    with pytest.raises(Exception):
        solve_alphamu(r, 1, worlds, root_actions=[["DA"]])
    with pytest.raises(Exception):
        solve_pimc_baseline(r, 1, worlds, root_actions=[["DA"]])


def test_refused_throw_public_events_distinguish_direct_lead_and_distinct_downgraded_throws():
    """Direct H5 lead and distinct refused H5/H8 and H5/H9 throws (all forced to H5)
    must produce strictly distinct public continuation keys."""
    hw_direct = [
        ["H5", "H8", "H9"],
        ["HA", "D3", "C3"],
        ["D4", "C4", "D5"],
        ["D6", "C6", "D7"],
    ]
    r = _minimal_round(hw_direct)
    c_direct, ev_direct = _advance_with_public_event(
        r, 0, ["H5"], (), is_root_afterstate=True, hands=hw_direct, buried=r.buried
    )
    c_h5h8, ev_h5h8 = _advance_with_public_event(
        r, 0, ["H5", "H8"], (), is_root_afterstate=True, hands=hw_direct, buried=r.buried
    )
    c_h5h9, ev_h5h9 = _advance_with_public_event(
        r, 0, ["H5", "H9"], (), is_root_afterstate=True, hands=hw_direct, buried=r.buried
    )
    # All three forced H5 onto the table, yet their public keys must all differ.
    assert c_direct.trick.plays[0].cards == ["H5"]
    assert c_h5h8.trick.plays[0].cards == ["H5"]
    assert c_h5h9.trick.plays[0].cards == ["H5"]
    k_direct = _public_state_key(c_direct, ev_direct, 0)
    k_h5h8 = _public_state_key(c_h5h8, ev_h5h8, 0)
    k_h5h9 = _public_state_key(c_h5h9, ev_h5h9, 0)
    assert len({k_direct, k_h5h8, k_h5h9}) == 3


def test_benchmark_rejects_approximate_capped_outputs_unless_explicitly_labeled():
    """evaluate_alphamu_vs_pimc refuses approximate/capped solver outputs by default,
    and explicitly labels exact=False when allow_approximate=True."""
    hw = [
        [BJ, "HA", "DA"],
        ["S3", "H5", "D5"],
        ["S4", "H3", "D3"],
        ["S6", "H4", "D4"],
    ]
    r = _minimal_round(hw)
    worlds = [(hw, list(r.buried))]
    approx_cfg = AlphaMuConfig(max_tricks=None, action_cap=1, root_action_cap=1, exact=False)

    with pytest.raises(ValueError, match="approximate/capped"):
        evaluate_alphamu_vs_pimc(
            [(r, 0, worlds)],
            true_value_fn=lambda _r, _s, _a: 0.0,
            config=approx_cfg,
        )

    labeled = evaluate_alphamu_vs_pimc(
        [(r, 0, worlds)],
        true_value_fn=lambda _r, _s, _a: 0.0,
        config=approx_cfg,
        allow_approximate=True,
    )
    assert labeled["exact"] is False
    assert labeled["approximate_cases"] == 1
    assert labeled["rows"][0]["exact"] is False
