"""Unit and real-Round integration tests for Paired-Ensemble Gumbel-PUCT."""
from __future__ import annotations

import copy
import json
import random
from types import SimpleNamespace

import numpy as np
import pytest

from dev.gumbel_puct.bot import GumbelPUCTMixin, _Depth2BudgetExceeded, actor_information_key, wrap_with_gumbel_puct
from dev.gumbel_puct.eval_duel import (
    _is_eligible_early_lead,
    deserialize_root,
    evaluate_s166_two_seed_gate,
    evaluate_true_deal_regret,
    load_cached_roots,
    run_matched_root_gate,
    run_paired_duel,
    serialize_root,
)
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
    assert res["faults"] == 0
    assert res["cand_total_evals"] == res["cand_halving_evals"] + res["cand_depth2_evals"]


def test_halving_stages_and_consecutive_roots_do_not_reuse_stale_greedy_cache():
    """Through the real PVSearchBot._score_leaves / _leaf_greedy cache contract,
    Stage 1 must score world[1] (marker 22) rather than reusing Stage 0's cached
    world_index=0 leaf (marker 11), and consecutive roots must not leak caches."""
    from shengji.train.pv_search_policy import PVSearchBot

    rnd = _make_live_round(seed=23, tricks_played=5)
    seat = rnd.turn
    hand = list(rnd.hands[seat])
    assert len(hand) >= 4

    # Construct two distinct sampled worlds tagged by their buried marker card,
    # plus a third world for a consecutive root decision.
    marker_to_value = {"HA": 11.0, "DA": 22.0, "CA": 33.0}

    def tagged_world(marker: str):
        return ([list(h) for h in rnd.hands], [marker] + list(rnd.buried[1:]))

    class _MarkerEval:
        def score(self, leaves, _seat):
            return np.array([marker_to_value[leaf.buried[0]] for leaf in leaves], dtype=np.float64)

    class _GreedyCacheBot(GumbelPUCTMixin, PolicyValueBot):
        leaf_greedy_finish = True
        encode_prefix_cache = False
        _two_trick = None
        _leaf_greedy = None
        _leaf_greedy_exact_skipped = False
        _leaf_greedy_plain_pass = False
        _leaf_greedy_pruned = frozenset()

        def _greedy_prefill(self, r, s, actions, worlds, check_budget=None):
            cache = {}
            for w_idx, (hands, buried) in enumerate(worlds):
                for act in actions:
                    cache[(tuple(act), w_idx)] = self._leaf(r, s, hands, buried, act, w_idx)
            self._leaf_greedy = {"cache": cache}

        def _scored_leaf(self, r, s, hands, buried, action, world_index):
            if self._leaf_greedy is not None:
                hit = self._leaf_greedy["cache"].get((tuple(action), world_index))
                if hit is not None:
                    return hit
            return self._leaf(r, s, hands, buried, action, world_index)

        # Bind the REAL served PVSearchBot._score_leaves loop.
        _score_leaves = PVSearchBot._score_leaves

    def _stub_predict(rows):
        arr = np.asarray(rows, dtype=np.float32)
        return np.zeros((len(arr), N_CARDS), dtype=np.float32)

    cfg = GumbelPUCTConfig(
        initial_k=4,
        world_stages=(1, 1),
        keep_counts=(2, 2),
        depth2_enabled=False,
        prior_weight=0.0,
    )
    bot = _GreedyCacheBot(
        predict=_stub_predict, evaluator=_MarkerEval(), worlds=2, candidates=4, seed=7
    )
    bot.version = 5
    bot.gumbel_config = cfg

    # Decision 1: Stage 0 has marker 11, Stage 1 has marker 22.
    _, _ = bot.decide_play_gumbel(rnd, seat, worlds=[tagged_world("HA"), tagged_world("DA")])
    halving1 = bot._gumbel_halving
    assert halving1 is not None
    kept = halving1.finalists
    assert np.allclose(halving1.v0_matrix[0, kept], 11.0)
    assert np.allclose(halving1.v0_matrix[1, kept], 22.0)

    # Consecutive Decision 2: marker 33 must never hit Decision 1's cache.
    _, _ = bot.decide_play_gumbel(rnd, seat, worlds=[tagged_world("CA"), tagged_world("CA")])
    halving2 = bot._gumbel_halving
    assert halving2 is not None
    assert np.allclose(halving2.v0_matrix[:, halving2.finalists], 33.0)


def test_depth2_private_policy_invariant_to_hidden_swap():
    """Depth-2 policy inputs and actions (both rollout replies and root shortlist)
    must be bit-invariant to any swap of hidden opponent hands and non-banker kitty."""
    rnd = _make_live_round(seed=31, tricks_played=6)
    # Pick a non-banker acting seat so both opponent hands AND kitty are hidden.
    while rnd.phase == "play" and rnd.turn == rnd.banker:
        rnd.play(rnd.turn, HeuristicBot().decide_play(rnd, rnd.turn))
    assert rnd.phase == "play"
    actor = rnd.turn
    assert actor != rnd.banker

    # Build a second clone identical in actor hand + public history, with hidden
    # opponent hands and buried kitty permuted.
    clone_a = copy.deepcopy(rnd)
    clone_b = copy.deepcopy(rnd)
    others = [s for s in range(4) if s != actor]
    # Rotate hidden cards across the 3 other hands + buried while preserving exact lengths.
    pool = [c for s in others for c in clone_b.hands[s]] + list(clone_b.buried)
    pool = pool[5:] + pool[:5]
    pos = 0
    for s in others:
        n = len(clone_b.hands[s])
        clone_b.hands[s] = pool[pos:pos + n]
        pos += n
    clone_b.buried = pool[pos:]
    assert actor_information_key(clone_a, actor) == actor_information_key(clone_b, actor)

    seen_inputs_a: list[np.ndarray] = []
    seen_inputs_b: list[np.ndarray] = []

    def make_recording_bot(sink: list[np.ndarray]):
        cfg = GumbelPUCTConfig(depth2_view_worlds=4, seed=19)
        bot = _make_stub_bot(cfg, seed=19)

        def rec_predict(rows):
            arr = np.asarray(rows, dtype=np.float32).copy()
            sink.append(arr)
            # Use a non-trivial deterministic weight vector sensitive to EVERY input cell.
            w = np.linspace(-1.0, 1.0, arr.shape[1], dtype=np.float64)
            proj = arr.astype(np.float64) @ w
            return np.outer(proj, np.linspace(-0.5, 0.5, N_CARDS))

        bot.predict = rec_predict
        return bot

    bot_a = make_recording_bot(seen_inputs_a)
    bot_b = make_recording_bot(seen_inputs_b)

    # 1. Rollout private policy action invariance.
    act_a = bot_a._private_policy_actions([clone_a])[0]
    act_b = bot_b._private_policy_actions([clone_b])[0]
    assert act_a == act_b
    assert len(seen_inputs_a) == len(seen_inputs_b) >= 1
    for xa, xb in zip(seen_inputs_a, seen_inputs_b):
        assert np.array_equal(xa, xb)

    # 2. Root depth-2 shortlist candidate invariance (fresh caches).
    seen_inputs_a.clear()
    seen_inputs_b.clear()
    bot_a._gumbel_view_cache = {}
    bot_b._gumbel_view_cache = {}
    cands_a = bot_a._root_infoset_candidates(clone_a, actor, 4)
    cands_b = bot_b._root_infoset_candidates(clone_b, actor, 4)
    assert cands_a == cands_b
    assert len(seen_inputs_a) == len(seen_inputs_b) >= 1
    for xa, xb in zip(seen_inputs_a, seen_inputs_b):
        assert np.array_equal(xa, xb)


def test_true_deal_regret_yardstick_and_fail_closed_fault_gate():
    rnd1 = _make_live_round(seed=41, tricks_played=5)
    rnd2 = _make_live_round(seed=42, tricks_played=5)
    cfg = GumbelPUCTConfig(
        initial_k=8,
        world_stages=(2, 2),
        keep_counts=(4, 2),
        depth2_enabled=True,
        depth2_worlds=4,
        depth2_root_k=2,
        depth2_view_worlds=2,
        depth2_min_group_size=1,
    )
    bot = _make_stub_bot(cfg, seed=11)

    res = evaluate_true_deal_regret(
        roots=[(rnd1, rnd1.turn), (rnd2, rnd2.turn)],
        baseline_fn=lambda r, s: HeuristicBot().decide_play(r, s),
        candidate_fn=lambda r, s: bot.decide_play_gumbel(r, s),
        true_value_fn=lambda _r, _s, act: float(len(act)) * 0.1,
    )
    assert res["decisions"] == 2
    assert res["distinct_roots"] == 2
    assert res["faults"] == 0
    assert res["passes_s166_gate"] is False
    assert res["total_evals"] == res["halving_evals"] + res["depth2_evals"]
    assert res["policy_view_rows"] > 0

    # Fault gate refuses to publish an aggregate if any decision reported an error.
    with pytest.raises(RuntimeError, match="refusing to publish regret summary"):
        evaluate_true_deal_regret(
            roots=[(rnd1, rnd1.turn)],
            baseline_fn=lambda r, s: HeuristicBot().decide_play(r, s),
            candidate_fn=lambda r, s: (
                HeuristicBot().decide_play(r, s),
                {"gumbel_depth2_skipped": "error:ValueError"},
            ),
            true_value_fn=lambda _r, _s, _a: 0.0,
        )


def test_wrap_preserves_served_mro_and_zero_budget_falls_back_with_zero_evals():
    """wrap_with_gumbel_puct must keep served mixins in MRO, and serving_budget_seconds=0
    must trigger FALLBACK_SCHEMA immediately with zero halving leaves scored."""
    from shengji.train.pv_search_policy import FALLBACK_SCHEMA, PVSearchBot

    class _DummyServedMixin:
        sentinel_mixin = True

    class _DummyServedBot(_DummyServedMixin, PVSearchBot):
        pass

    base = object.__new__(_DummyServedBot)
    wrapped = wrap_with_gumbel_puct(base, GumbelPUCTConfig(depth2_enabled=False))
    assert isinstance(wrapped, _DummyServedMixin)
    assert isinstance(wrapped, PVSearchBot)
    assert getattr(wrapped, "sentinel_mixin", False) is True

    # Zero-second budget on stub decide_play must immediately fall back with 0 evals.
    cfg = GumbelPUCTConfig(
        initial_k=8,
        world_stages=(4, 4),
        keep_counts=(4, 2),
        depth2_enabled=False,
    )
    bot = _make_stub_bot(cfg, seed=9)
    bot.serving_budget_seconds = 0.0
    rnd = _make_live_round(seed=51, tricks_played=4)
    seat = rnd.turn
    act = bot.decide_play(rnd, seat)
    assert act
    assert bot.last_decision_record["schema"] == FALLBACK_SCHEMA
    assert bot._gumbel_totals["halving_evals"] == 0
    assert bot._gumbel_totals["fallbacks"] == 1


def test_short_own_view_draw_fails_closed_and_truncated_depth2_counts_attempted_evals(monkeypatch):
    """Short own-view draws fail closed, and depth-2 interrupted by budget still
    accounts for all attempted value evaluations."""
    import dev.gumbel_puct.bot as gbot

    rnd = _make_live_round(seed=53, tricks_played=5)
    seat = rnd.turn
    cfg = GumbelPUCTConfig(
        initial_k=4,
        world_stages=(2, 2),
        keep_counts=(2, 2),
        depth2_enabled=True,
        depth2_worlds=4,
        depth2_root_k=2,
        depth2_view_worlds=4,
        depth2_min_group_size=1,
    )
    bot = _make_stub_bot(cfg, seed=13)

    # 1. Short own-view draw (returns 1 of 4 requested worlds) must raise RuntimeError.
    orig_sample = gbot.sample_worlds
    monkeypatch.setattr(
        gbot,
        "sample_worlds",
        lambda sampler, r, s, n, mem=None: (orig_sample(sampler, r, s, 1, mem=mem)[0], 1),
    )
    with pytest.raises(RuntimeError, match="1/4 worlds"):
        bot._private_policy_logits_for_clones([rnd])
    monkeypatch.setattr(gbot, "sample_worlds", orig_sample)

    # 2. Truncated depth-2 cut at the final gate must still count attempted evals.
    orig_score = bot.evaluator.score
    scored_during_d2 = {"flag": False}

    def _tracking_score(leaves, s):
        scored_during_d2["flag"] = True
        return orig_score(leaves, s)

    orig_gate = bot._depth2_gate

    def _cut_after_first_eval(hard_check=None):
        scored_during_d2["flag"] = False

        def gate():
            if scored_during_d2["flag"]:
                raise _Depth2BudgetExceeded("cut after depth2 value batch")
        return gate

    monkeypatch.setattr(bot.evaluator, "score", _tracking_score)
    monkeypatch.setattr(bot, "_depth2_gate", _cut_after_first_eval)
    _, fields = bot.decide_play_gumbel(rnd, seat)
    monkeypatch.setattr(bot, "_depth2_gate", orig_gate)
    monkeypatch.setattr(bot.evaluator, "score", orig_score)
    assert fields["gumbel_depth2_skipped"] == "budget"
    assert fields["gumbel_depth2_applied"] is False
    assert fields["gumbel_depth2_evals"] > 0
    assert fields["gumbel_total_evals"] == fields["gumbel_halving_evals"] + fields["gumbel_depth2_evals"]


def test_depth2_sparse_group_skip_and_heldout_split_eliminate_upward_bias():
    """Singleton groups skip depth-2 branching when min_group_size > 1, and
    heldout_split eliminates max-of-noisy-means upward bias."""
    hw0 = [
        [BJ, "HA", "DA"],
        ["S3", "D3", "H3"],
        ["D5", "H5", "C3"],
        ["D7", "H7", "C4"],
    ]
    hw1 = [
        [BJ, "HA", "DA"],
        ["S4", "D3", "H3"],
        ["D5", "H5", "C3"],
        ["D7", "H7", "C4"],
    ]
    r = _make_minimal_round(hw0)
    worlds = [(hw0, list(r.buried)), (hw1, list(r.buried))]

    def det_pol(clones):
        out = []
        cache = {}
        for c in clones:
            legal, _ = legal_replies(SimpleNamespace(cap=64), c, c.turn, cache)
            out.append(list(sorted(legal)[0]))
        return out

    def root_cands(rep, seat, max_k):
        return [a for a in single_component_leads(rep.hands[seat], rep.ordering) if len(a) == 1][:max_k]

    # With min_group_size=2, the two singleton groups skip branching -> zero delta, zero evals.
    res_skip = infoset_depth2_lookahead(
        r,
        0,
        [[BJ]],
        worlds,
        np.full((2, 1), 0.25, dtype=np.float64),
        policy_action_fn=det_pol,
        root_candidates_fn=root_cands,
        value_fn=lambda clones, _s: np.ones(len(clones), dtype=np.float64),
        max_root_k=4,
        min_group_size=2,
    )
    assert res_skip.infoset_skipped_sparse_groups == 2
    assert res_skip.depth2_evaluations == 0
    np.testing.assert_allclose(res_skip.depth_deltas, 0.0)

    # Held-out split on a large shared group with zero-mean noise removes upward bias.
    rng = np.random.default_rng(77)
    n_w = 16
    shared_worlds = [(hw0, list(r.buried)) for _ in range(n_w)]
    noise_scores = rng.normal(0.0, 1.0, size=(2, n_w))
    # Center each candidate's noise to exact zero mean across the two halves separately.
    noise_scores[:, :8] -= noise_scores[:, :8].mean(axis=1, keepdims=True)
    noise_scores[:, 8:] -= noise_scores[:, 8:].mean(axis=1, keepdims=True)
    # Give half A opposite sign to half B so in-sample max overfits while cross-fit averages 0.
    noise_scores[0, :8] += 0.5
    noise_scores[0, 8:] -= 0.5
    noise_scores[1, :8] -= 0.5
    noise_scores[1, 8:] += 0.5

    def noise_val(clones, _s):
        return noise_scores.reshape(-1)[:len(clones)]

    res_in = infoset_depth2_lookahead(
        r, 0, [[BJ]], shared_worlds, np.zeros((n_w, 1)),
        policy_action_fn=det_pol, root_candidates_fn=root_cands,
        value_fn=noise_val, max_root_k=2, min_group_size=8, heldout_split=False,
    )
    res_ho = infoset_depth2_lookahead(
        r, 0, [[BJ]], shared_worlds, np.zeros((n_w, 1)),
        policy_action_fn=det_pol, root_candidates_fn=root_cands,
        value_fn=noise_val, max_root_k=2, min_group_size=8, heldout_split=True,
    )
    assert float(res_ho.q_final[0]) < float(res_in.q_final[0])


def test_step1_regret_gate_refuses_empty_nonfinite_and_runs_cached_fixture(tmp_path):
    """Empty cohorts and nonfinite yardsticks fail closed; cached-root JSONL gate
    runs matched baseline vs candidate on identical worlds; duel refuses baseline fallbacks."""
    from shengji.train.pv_search_policy import FALLBACK_SCHEMA

    rnd = _make_live_round(seed=61, tricks_played=5)
    seat = rnd.turn
    with pytest.raises(ValueError, match="empty root cohort"):
        evaluate_true_deal_regret(
            [], lambda r, s: [], lambda r, s: ([], {}), lambda r, s, a: 0.0
        )
    with pytest.raises(ValueError, match="nonfinite"):
        evaluate_true_deal_regret(
            [(rnd, seat)],
            lambda r, s: HeuristicBot().decide_play(r, s),
            lambda r, s: (HeuristicBot().decide_play(r, s), {}),
            lambda _r, _s, _a: float("nan"),
        )

    # Exercise full cached-root JSONL -> load_cached_roots -> run_matched_root_gate path.
    roots_file = tmp_path / "cached_roots.jsonl"
    items = [serialize_root(_make_live_round(seed=61 + i, tricks_played=5), _make_live_round(seed=61 + i, tricks_played=5).turn) for i in range(3)]
    roots_file.write_text("\n".join(json.dumps(it) for it in items) + "\n")
    loaded = load_cached_roots(roots_file)

    cfg = GumbelPUCTConfig(
        initial_k=8,
        world_stages=(8, 8),
        keep_counts=(4, 2),
        depth2_enabled=False,
    )
    res = run_matched_root_gate(
        loaded,
        make_baseline=lambda s: _make_stub_bot(cfg, seed=s),
        make_candidate=lambda s: _make_stub_bot(cfg, seed=s),
        true_value_fn=lambda _r, _s, act: float(len(act)) * 0.1,
        expected_worlds=16,
        seed=5,
    )
    assert res["decisions"] == 3
    assert res["faults"] == 0
    assert "disagreement_rate" in res and "passes_s166_gate" in res

    # Symmetric validity: a baseline that emits FALLBACK_SCHEMA must fail the duel.
    class _FailingBaseline(HeuristicBot):
        last_decision_record = None
        def decide_play(self, r, s):
            act = super().decide_play(r, s)
            self.last_decision_record = {"schema": FALLBACK_SCHEMA, "reason": "budget"}
            return act

    with pytest.raises(RuntimeError, match="DEV_INVALID"):
        run_paired_duel(
            make_baseline=lambda _s: _FailingBaseline(),
            make_candidate=lambda s: _make_stub_bot(cfg, seed=s),
            seeds=[401],
            shared_prepare=True,
        )


def test_s166_gate_rejects_duplicates_missing_evidence_and_requires_two_seeds():
    """S166 gate refuses duplicate roots, missing evidence on either arm with expected_worlds=64,
    unchecked diagnostic runs (expected_worlds=None), trick-9 leads (8 completed tricks),
    and applies the registered disagreeing-leads 95% upper bound < 0 criterion on two seeds."""
    rnd1 = _make_live_round(seed=61, tricks_played=2)
    rnd2 = _make_live_round(seed=62, tricks_played=2)

    # Seed 61 early-lead boundary: tricks 1..8 (0..7 completed tricks) eligible, trick 9 (8 completed) ineligible.
    rnd_t8 = _make_live_round(seed=61, tricks_played=7)
    rnd_t9 = _make_live_round(seed=61, tricks_played=8)
    assert len(rnd_t8.history) == 7 and _is_eligible_early_lead(rnd_t8, rnd_t8.turn) is True
    assert len(rnd_t9.history) == 8 and _is_eligible_early_lead(rnd_t9, rnd_t9.turn) is False

    # Duplicate root must raise ValueError.
    with pytest.raises(ValueError, match="duplicate root"):
        evaluate_true_deal_regret(
            [(rnd1, rnd1.turn), (rnd1, rnd1.turn)],
            lambda r, s: HeuristicBot().decide_play(r, s),
            lambda r, s: (HeuristicBot().decide_play(r, s), {}),
            lambda _r, _s, _a: 0.0,
        )

    # Missing evidence on BOTH baseline and candidate with expected_worlds=64 fails closed.
    with pytest.raises(RuntimeError, match="baseline_evidence=2.*evidence_faults=2"):
        evaluate_true_deal_regret(
            [(rnd1, rnd1.turn), (rnd2, rnd2.turn)],
            lambda r, s: HeuristicBot().decide_play(r, s),
            lambda r, s: (HeuristicBot().decide_play(r, s), {}),
            lambda _r, _s, _a: 0.0,
            expected_worlds=64,
        )

    # Unchecked diagnostic run (expected_worlds=None) is marked diagnostic_only and cannot pass S166 gate.
    diag = evaluate_true_deal_regret(
        [(rnd1, rnd1.turn), (rnd2, rnd2.turn)],
        lambda r, s: HeuristicBot().decide_play(r, s),
        lambda r, s: (HeuristicBot().decide_play(r, s), {}),
        lambda _r, _s, _a: 0.0,
        seed=1,
    )
    assert diag["gate_eligible"] is False
    assert diag["diagnostic_only"] is True
    fake_unchecked_a = dict(
        diag, seed=1, distinct_roots=600, eligible_early_leads=600,
        disagreement_rate=0.20, disagree_regret_change_ci95=[-0.05, -0.01],
    )
    fake_unchecked_b = dict(fake_unchecked_a, seed=2)
    unchecked_verdict = evaluate_s166_two_seed_gate(fake_unchecked_a, fake_unchecked_b)
    assert unchecked_verdict["passes_s166_gate"] is False
    assert any("gate_eligible" in r or "expected_worlds" in r for r in unchecked_verdict["reasons"])

    # Two-seed gate checks registered criteria: distinct seeds, gate_eligible, matched expected_worlds,
    # >= 600 distinct eligible early leads, >= 10% disagreement, disagreeing-leads 95% upper bound < 0.
    # Overall regret_change_ci95 is kept in the readout without blocking a lane that clears the registered bar.
    good_a = {
        "seed": 1, "expected_worlds": 64, "gate_eligible": True, "total_evals": 307200,
        "faults": 0, "distinct_roots": 600, "eligible_early_leads": 600,
        "disagreement_rate": 0.15, "disagree_regret_change_ci95": [-0.08, -0.02],
        "regret_change_ci95": [-0.01, 0.002],
    }
    good_b = dict(good_a, seed=2)
    assert evaluate_s166_two_seed_gate(good_a, good_b)["passes_s166_gate"] is True
    assert evaluate_s166_two_seed_gate(good_a, dict(good_a))["passes_s166_gate"] is False
    assert evaluate_s166_two_seed_gate(dict(good_a, distinct_roots=599), good_b)["passes_s166_gate"] is False
    assert evaluate_s166_two_seed_gate(
        dict(good_a, disagree_regret_change_ci95=[-0.05, 0.01]), good_b
    )["passes_s166_gate"] is False


def test_serialize_deserialize_root_preserves_seed61_declarations_last_trick_and_points():
    """Seed 61 serialize -> JSON -> deserialize must preserve public declarations,
    last_trick, and resolved trick points losslessly."""
    rnd = _make_live_round(seed=61, tricks_played=5)
    seat = rnd.turn
    payload = json.loads(json.dumps(serialize_root(rnd, seat)))
    restored, restored_seat = deserialize_root(payload)
    assert restored_seat == seat
    assert restored.declarations == rnd.declarations
    assert restored.declaration == rnd.declaration
    assert restored.first_round == rnd.first_round
    assert restored.last_trick == rnd.last_trick
    assert [t.points for t in restored.history] == [t.points for t in rnd.history]
    assert [t.winner for t in restored.history] == [t.winner for t in rnd.history]
    assert restored.attacker_points == rnd.attacker_points
    assert restored.hands == rnd.hands
    assert restored.buried == rnd.buried
    assert actor_information_key(restored, seat) == actor_information_key(rnd, seat)


def test_hard_deadline_cutoff_preserves_incurred_evals_and_duel_rejects_missing_worlds(monkeypatch):
    """Hard PVSearchBudgetExceeded mid-depth-2 preserves incurred halving and depth-2 evals,
    and run_paired_duel enforces world delivery by default without dropping 0/None worlds."""
    from shengji.train.pv_search_policy import FALLBACK_SCHEMA, PVSearchBudgetExceeded

    rnd = _make_live_round(seed=53, tricks_played=5)
    seat = rnd.turn
    cfg = GumbelPUCTConfig(
        initial_k=4,
        world_stages=(2, 2),
        keep_counts=(2, 2),
        depth2_enabled=True,
        depth2_worlds=4,
        depth2_root_k=2,
        depth2_view_worlds=2,
        depth2_min_group_size=1,
    )
    bot = _make_stub_bot(cfg, seed=13)
    orig_score = bot.evaluator.score
    d2_scored = {"flag": False}

    def _track_score(leaves, s):
        d2_scored["flag"] = True
        return orig_score(leaves, s)

    def _hard_cut(hard_check=None):
        d2_scored["flag"] = False

        def gate():
            if d2_scored["flag"]:
                raise PVSearchBudgetExceeded("hard cutoff mid depth-2")
        return gate

    monkeypatch.setattr(bot.evaluator, "score", _track_score)
    monkeypatch.setattr(bot, "_depth2_gate", _hard_cut)
    act = bot.decide_play(rnd, seat)
    assert act
    assert bot.last_decision_record["schema"] == FALLBACK_SCHEMA
    gp = bot.last_decision_record["gumbel_puct"]
    assert gp["gumbel_halving_evals"] > 0
    assert gp["gumbel_depth2_evals"] > 0
    assert gp["gumbel_total_evals"] == gp["gumbel_halving_evals"] + gp["gumbel_depth2_evals"]

    # run_paired_duel auto-enables worlds_delivered and rejects zero/missing worlds.
    def _make_zero_worlds_cand(s):
        b = _make_stub_bot(
            GumbelPUCTConfig(initial_k=4, world_stages=(2, 2), keep_counts=(4, 2), depth2_enabled=False),
            seed=s,
        )
        orig_decide = b.decide_play

        def _bad_decide(r, st):
            a = orig_decide(r, st)
            if isinstance(b.last_decision_record, dict):
                b.last_decision_record["gumbel_worlds_used"] = 0
            return a

        b.decide_play = _bad_decide
        return b

    with pytest.raises(RuntimeError, match="worlds_delivered"):
        run_paired_duel(
            make_baseline=lambda _s: HeuristicBot(),
            make_candidate=_make_zero_worlds_cand,
            seeds=[405],
            shared_prepare=True,
        )
