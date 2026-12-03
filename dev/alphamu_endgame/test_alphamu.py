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
    solve_alphamu,
    solve_pimc_baseline,
)
from shengji.engine.cards import BJ, LJ, Ordering
from shengji.engine.round import Round, Trick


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
    cfg = AlphaMuConfig(max_tricks=2, action_cap=2, root_action_cap=4)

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
