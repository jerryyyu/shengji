"""Unit and real-Round integration tests for Paired-Ensemble Gumbel-PUCT."""
from __future__ import annotations

import copy
import random
from types import SimpleNamespace

import numpy as np
import pytest

from dev.gumbel_puct.bot import GumbelPUCTMixin
from dev.gumbel_puct.eval_duel import run_paired_duel
from dev.gumbel_puct.search import (
    GumbelPUCTConfig,
    completed_q_values,
    gumbel_top_k_order,
    improved_policy_target,
    infoset_depth2_lookahead,
    paired_sequential_halving,
    public_trick_key,
)
from shengji.ai.cwv_policy import afterstate, default_finisher
from shengji.ai.env import prepare_round
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.cards import BJ, LJ, Ordering
from shengji.engine.game import Game
from shengji.engine.round import Round, Trick
from shengji.train.policy_prior import N_CARDS
from shengji.train.policy_value_search import PolicyValueBot
from shengji.train.pv_tree_search import legal_replies, single_component_leads


def _make_live_round(seed: int = 7, tricks_played: int = 0) -> Round:
    game = Game(rng=random.Random(seed))
    bots = [HeuristicBot() for _ in range(4)]
    rnd = prepare_round(game, bots)
    while rnd.phase == "play" and len(rnd.history) < tricks_played:
        seat = rnd.turn
        rnd.play(seat, bots[seat].decide_play(rnd, seat))
    assert rnd.phase == "play"
    return rnd


def _make_stub_bot(gumbel_cfg: GumbelPUCTConfig, seed: int = 1):
    """Lightweight PolicyValueBot + GumbelPUCTMixin backed by deterministic stubs."""

    class _StubEval:
        def score(self, leaves, seat):
            out = []
            for leaf in leaves:
                banker_team = {int(leaf.banker), (int(leaf.banker) + 2) % 4}
                sign = 1.0 if int(seat) not in banker_team else -1.0
                # Smooth bounded proxy in signed-level units.
                pts = float(leaf.attacker_points) / 40.0
                out.append(sign * (pts - 2.0))
            return np.asarray(out, dtype=np.float64)

    def _stub_predict(rows):
        arr = np.asarray(rows, dtype=np.float32)
        base = np.linspace(-0.2, 0.2, N_CARDS, dtype=np.float32)
        return np.broadcast_to(base, (len(arr), N_CARDS)).copy()

    class _StubGumbelBot(GumbelPUCTMixin, PolicyValueBot):
        def _score_leaves(self, rnd, seat, actions, worlds, check_budget=None, capture=None):
            sums = np.zeros(len(actions), dtype=np.float64)
            leaves = []
            cells = []
            for w_idx, (hands, buried) in enumerate(worlds):
                for a_idx, act in enumerate(actions):
                    leaves.append(self._leaf(rnd, seat, hands, buried, act, w_idx))
                    cells.append((w_idx, a_idx))
            scores = np.asarray(self.evaluator.score(leaves, seat), dtype=np.float64)
            for (w_idx, a_idx), val in zip(cells, scores):
                sums[a_idx] += float(val)
                if capture is not None:
                    capture[w_idx, a_idx] = float(val)
            return sums, 1

        def _worlds(self, rnd, seat, check_budget=None):
            return super()._worlds(rnd, seat)

    bot = _StubGumbelBot(
        predict=_stub_predict,
        evaluator=_StubEval(),
        worlds=16,
        candidates=8,
        seed=seed,
    )
    bot.version = 5
    bot.gumbel_config = gumbel_cfg
    return bot


# --- Gumbel MuZero math & monotonic policy improvement ---


def test_completed_q_and_monotonic_policy_improvement():
    logits = np.array([2.0, 1.0, 0.5, 0.0, -0.5, -1.0])
    q_true = np.array([0.10, 0.25, 0.80, -0.20, 0.05, 0.00])
    visits = np.array([16, 16, 32, 0, 0, 0])

    comp_q, v_mix = completed_q_values(q_true, visits, logits)
    # Visited arms keep exact Q; unvisited arms receive v_mix.
    np.testing.assert_allclose(comp_q[:3], q_true[:3])
    np.testing.assert_allclose(comp_q[3:], np.full(3, v_mix))

    pi_target, _, _ = improved_policy_target(logits, q_true, visits)
    assert np.isclose(pi_target.sum(), 1.0)
    assert np.all(pi_target > 0.0)

    # Monotonic policy improvement theorem: E_{pi_target}[completed_q] >= E_{pi}[completed_q].
    pi_prior = np.exp(logits - logits.max())
    pi_prior /= pi_prior.sum()
    assert float(np.dot(pi_target, comp_q)) > float(np.dot(pi_prior, comp_q))
    assert int(np.argmax(pi_target)) == 2


def test_gumbel_top_k_deterministic_and_seeded():
    logits = np.array([0.1, 0.9, 0.4, 0.7])
    order_det, g_det = gumbel_top_k_order(logits, 3, gumbel_scale=0.0)
    assert order_det == [1, 3, 2]
    assert np.all(g_det == 0.0)

    o1, g1 = gumbel_top_k_order(logits, 3, gumbel_scale=1.0, rng=np.random.default_rng(42))
    o2, g2 = gumbel_top_k_order(logits, 3, gumbel_scale=1.0, rng=np.random.default_rng(42))
    assert o1 == o2
    np.testing.assert_array_equal(g1, g2)


# --- Paired-ensemble sequential halving ---


def test_paired_halving_eliminates_shared_deal_variance_and_matches_budget():
    """Shared deal variance 100x larger than the candidate gap cancels exactly
    under paired halving while rescuing a rank-12 winner within 512 evals."""
    rng = np.random.default_rng(123)
    n_actions = 16
    n_worlds = 64
    # Huge shared deal variance (+/- 2.0 levels) + tiny true arm signal (+0.02).
    world_offset = rng.normal(0.0, 2.0, size=n_worlds)
    arm_signal = np.linspace(0.0, -0.05, n_actions)
    # Place the true best action at policy rank 12 (invisible to flat K=8).
    arm_signal[12] = 0.03
    # Tiny per-(world, arm) residual noise.
    residual = rng.normal(0.0, 0.005, size=(n_worlds, n_actions))
    truth = world_offset[:, None] + arm_signal[None, :] + residual

    actions = [f"a{i}" for i in range(n_actions)]
    logits = np.linspace(2.0, 0.0, n_actions)
    worlds = list(range(n_worlds))

    seen_slices: list[tuple[list[int], list[str]]] = []

    def score_fn(subset_actions, world_slice):
        w_ids = list(world_slice)
        a_ids = [int(a[1:]) for a in subset_actions]
        seen_slices.append((w_ids, list(subset_actions)))
        return truth[np.ix_(w_ids, a_ids)]

    cfg = GumbelPUCTConfig(
        initial_k=16,
        world_stages=(16, 16, 32),
        keep_counts=(8, 4, 2),
        prior_weight=0.0,
        gumbel_scale=0.0,
    )
    res = paired_sequential_halving(actions, logits, worlds, score_fn, cfg)

    # Exact compute parity with flat W64 x K8: 16*16 + 8*16 + 4*32 = 512.
    assert res.total_evaluations == 512
    assert res.worlds_used == 64
    # Rescues rank-12 true best arm despite +/- 2.0 shared world variance.
    assert res.selected_index == 12
    assert 12 in res.finalists
    assert len(res.finalists) == 2
    # Every stage scored its entire active set on the exact same paired world slice.
    assert [len(w) for w, _ in seen_slices] == [16, 16, 32]
    assert [len(a) for _, a in seen_slices] == [16, 8, 4]
    # Improved policy concentrates on the rescued winner and sums to 1.
    assert np.isclose(res.improved_policy.sum(), 1.0)
    assert int(np.argmax(res.improved_policy)) == 12


# --- Anti-strategy-fusion proof for Info-Set Depth-2 Lookahead ---


def _make_minimal_round(hands: list[list[str]], buried: list[str] | None = None) -> Round:
    r = Round(trump_rank="2", banker=0)
    r.trump_suit = "S"
    r.ordering = Ordering("S", "2")
    r.phase = "play"
    r.turn = 0
    r.trick = Trick(leader=0)
    r.buried = list(buried or ["C3", "C4", "C5", "C6", "C7", "C8", "C9", "C10"])
    r.hands = [list(h) for h in hands]
    return r


def test_infoset_depth2_defeats_strategy_fusion_trap():
    """When two worlds share the same public trick-t outcome, root must choose
    ONE shared trick-(t+1) action across both worlds.

    Trap setup:
      - Candidate A leads to a trick-(t+1) choice between X and Y:
          * world 0: X -> +1.0, Y -> -1.0
          * world 1: X -> -1.0, Y -> +1.0
        A naive determinized depth-2 solver cheats by picking X in world 0 and
        Y in world 1, hallucinating mean +1.0.
        An information-set solver must pick ONE shared action for both worlds,
        correctly scoring A at 0.0.
      - Candidate B scores +0.4 in both worlds under its shared action.
    """
    # Seat 0 (root) holds two trumps (BJ, LJ) to win trick t cleanly, plus two trick-(t+1) leads (HA, DA).
    # World 0 vs World 1 differ only in non-trump cards swapped between seat 1 and seat 3 (H8 vs H9):
    # on trick t (trump led), seat 1 plays C2 (only trump), seat 2 plays D5, seat 3 plays D7 in BOTH worlds,
    # so the public trick-t outcome is IDENTICAL while hidden remaining hands differ.
    hw0 = [
        [BJ, LJ, "HA", "DA"],
        ["D3", "D4", "C2", "H8"],
        ["D5", "D6", "H3", "H4"],
        ["D7", "D8", "H5", "H9"],
    ]
    hw1 = [
        [BJ, LJ, "HA", "DA"],
        ["D3", "D4", "C2", "H9"],
        ["D5", "D6", "H3", "H4"],
        ["D7", "D8", "H5", "H8"],
    ]
    r = _make_minimal_round(hw0)
    worlds = [(hw0, list(r.buried)), (hw1, list(r.buried))]
    cand_a, cand_b = [BJ], [LJ]

    def deterministic_policy(clones):
        out = []
        cache = {}
        for c in clones:
            if c.trick is not None and c.trick.plays:
                legal, _ = legal_replies(SimpleNamespace(cap=64), c, c.turn, cache)
                out.append(list(sorted(legal)[0]))
            else:
                out.append(list(single_component_leads(c.hands[c.turn], c.ordering)[0]))
        return out

    def root_cands(rep, seat, max_k):
        cands = [a for a in single_component_leads(rep.hands[seat], rep.ordering) if len(a) == 1]
        return cands[:max_k]

    def trap_value(clones, root_seat):
        vals = []
        for c in clones:
            trick0_root = c.history[0].plays[0].cards[0]
            trick1_root = c.history[1].plays[0].cards[0]
            # World 0 had H8 in seat 1 originally (not in seat 3); world 1 had H8 in seat 3.
            is_world0 = ("H8" in c.hands[1]) or any(
                p.seat == 1 and "H8" in p.cards for t in c.history for p in t.plays
            )
            if trick0_root == BJ:
                # Candidate A (fusion trap): HA wins in w0 / loses in w1; DA vice versa.
                if trick1_root == "HA":
                    vals.append(1.0 if is_world0 else -1.0)
                elif trick1_root == "DA":
                    vals.append(-1.0 if is_world0 else 1.0)
                else:
                    vals.append(-0.5)
            else:
                # Candidate B (safe shared winner): +0.4 in both worlds on HA.
                vals.append(0.4 if trick1_root == "HA" else -0.2)
        return np.asarray(vals, dtype=np.float64)

    v0 = np.zeros((2, 2), dtype=np.float64)
    res = infoset_depth2_lookahead(
        r,
        0,
        [cand_a, cand_b],
        worlds,
        v0,
        policy_action_fn=deterministic_policy,
        root_candidates_fn=root_cands,
        value_fn=trap_value,
        max_root_k=4,
    )
    # Both worlds must land in ONE shared info-set per root candidate (2 groups total).
    assert res.infoset_groups == 2
    assert res.infoset_max_group_size == 2
    assert res.infoset_shared_decisions == 2
    # Candidate A (fusion trap) cannot cheat per world -> mean is 0.0 (not +1.0).
    assert np.isclose(res.q_final[0], 0.0)
    # Candidate B (safe winner) scores +0.4 and beats A cleanly.
    assert np.isclose(res.q_final[1], 0.4)
    assert int(np.argmax(res.q_final)) == 1


def test_infoset_depth2_adapts_when_public_outcomes_differ():
    """When two worlds produce DIFFERENT public trick-t outcomes, they belong to
    separate information sets and root may legitimately adapt on trick t+1."""
    hw0 = [
        [BJ, "HA", "DA"],
        ["S3", "D3", "H3"],
        ["D5", "H5", "C3"],
        ["D7", "H7", "C4"],
    ]
    # In world 1 seat 1 plays S4 instead of S3 on trick t -> distinct public trick key.
    hw1 = [
        [BJ, "HA", "DA"],
        ["S4", "D3", "H3"],
        ["D5", "H5", "C3"],
        ["D7", "H7", "C4"],
    ]
    r = _make_minimal_round(hw0)
    worlds = [(hw0, list(r.buried)), (hw1, list(r.buried))]

    def deterministic_policy(clones):
        out = []
        cache = {}
        for c in clones:
            legal, _ = legal_replies(SimpleNamespace(cap=64), c, c.turn, cache)
            out.append(list(sorted(legal)[0]))
        return out

    def root_cands(rep, seat, max_k):
        return [a for a in single_component_leads(rep.hands[seat], rep.ordering) if len(a) == 1][:max_k]

    def adaptive_value(clones, root_seat):
        vals = []
        for c in clones:
            saw_s3 = any(p.seat == 1 and "S3" in p.cards for p in c.history[0].plays)
            t1 = c.history[1].plays[0].cards[0]
            if saw_s3:
                vals.append(1.0 if t1 == "HA" else -1.0)
            else:
                vals.append(1.0 if t1 == "DA" else -1.0)
        return np.asarray(vals, dtype=np.float64)

    res = infoset_depth2_lookahead(
        r,
        0,
        [[BJ]],
        worlds,
        np.zeros((2, 1), dtype=np.float64),
        policy_action_fn=deterministic_policy,
        root_candidates_fn=root_cands,
        value_fn=adaptive_value,
        max_root_k=4,
    )
    # Distinct public trick-t outcomes split into 2 info-sets, so root adapts and achieves +1.0.
    assert res.infoset_groups == 2
    assert res.infoset_max_group_size == 1
    assert np.isclose(res.q_final[0], 1.0)


# --- Real-Round integration & paired duel smoke ---


def test_gumbel_puct_bot_plays_legal_moves_on_real_round_lead_and_follow():
    cfg = GumbelPUCTConfig(
        initial_k=12,
        world_stages=(4, 4, 8),
        keep_counts=(6, 4, 2),
        depth2_enabled=True,
        depth2_worlds=8,
        depth2_root_k=3,
    )
    bot = _make_stub_bot(cfg, seed=5)

    # Lead decision
    rnd_lead = _make_live_round(seed=19, tricks_played=4)
    seat = rnd_lead.turn
    action, fields = bot.decide_play_gumbel(rnd_lead, seat)
    rnd_lead.play(seat, action)
    assert fields["gumbel_applied"] is True
    assert fields["gumbel_worlds_used"] == 16
    assert fields["gumbel_depth2_applied"] is True
    assert fields["gumbel_infoset_groups"] >= 1
    assert np.isclose(sum(fields["gumbel_improved_policy"]), 1.0)

    # Follow decision: advance through followers until we hit a non-forced follow.
    tested_non_forced_follow = False
    for _ in range(12):
        if rnd_lead.phase != "play":
            break
        seat_f = rnd_lead.turn
        is_follow = bool(rnd_lead.trick is not None and rnd_lead.trick.plays)
        action_f, fields_f = bot.decide_play_gumbel(rnd_lead, seat_f)
        rnd_lead.play(seat_f, action_f)
        if is_follow and fields_f["gumbel_applied"]:
            tested_non_forced_follow = True
            break
    assert tested_non_forced_follow is True


def test_paired_duel_runner_executes_seat_swapped_deals():
    cfg = GumbelPUCTConfig(
        initial_k=8,
        world_stages=(2, 2),
        keep_counts=(4, 2),
        depth2_enabled=True,
        depth2_worlds=4,
        depth2_root_k=2,
    )
    res = run_paired_duel(
        make_baseline=lambda s: HeuristicBot(),
        make_candidate=lambda s: _make_stub_bot(cfg, seed=s),
        seeds=[301, 302],
        shared_prepare=True,
    )
    assert res["deals"] == 2
    assert res["rounds"] == 4
    assert len(res["deal_rows"]) == 2
    assert np.isfinite(res["mean_paired_delta"])
    assert res["cand_decisions_sampled"] > 0
