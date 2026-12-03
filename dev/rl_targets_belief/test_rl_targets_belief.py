"""Unit and invariance tests for TD(lambda), aux heads, PBS V_IS, and piKL."""
from __future__ import annotations

import copy
import random

import numpy as np
import torch

from dev.rl_targets_belief.pbs_value import (
    PublicBeliefValueHead,
    belief_entropy_features,
    blend_world_and_pbs,
    encode_pbs_action_input,
)
from dev.rl_targets_belief.pikl_partner import (
    evaluate_mixed_partner,
    pikl_objective,
    pikl_policy,
)
from dev.rl_targets_belief.targets import (
    AuxValueLoss,
    compute_td_lambda_targets,
    extract_dense_aux_targets,
)
from shengji.ai.env import play_round, prepare_round
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.rl.encode import N_CARDS


def test_td_lambda_boundaries_and_exact_endgame_anchoring():
    v = np.array([0.1, 0.2, 0.4, 0.8])
    mc = 2.0
    # lam=1.0 reproduces pure MC outcome everywhere.
    np.testing.assert_allclose(
        compute_td_lambda_targets(v, mc, lam=1.0, mc_blend=0.0),
        np.full(4, mc),
    )
    # lam=0.0, mc_blend=0.0 reproduces 1-step TD: [v1, v2, v3, mc].
    np.testing.assert_allclose(
        compute_td_lambda_targets(v, mc, lam=0.0, mc_blend=0.0),
        np.array([0.2, 0.4, 0.8, 2.0]),
    )
    # Exact endgame anchor at t=2 isolates earlier tricks from noisy MC outcome z=2.0.
    anchored = compute_td_lambda_targets(
        v, mc, exact_anchors={2: -1.0}, lam=1.0, mc_blend=0.0
    )
    np.testing.assert_allclose(anchored, np.array([-1.0, -1.0, -1.0, 2.0]))
    # With 50/50 mc_blend, anchored t=2 still stays exact (-1.0).
    blended = compute_td_lambda_targets(
        v, mc, exact_anchors={2: -1.0}, lam=1.0, mc_blend=0.5
    )
    assert np.isclose(blended[2], -1.0)
    assert np.isclose(blended[0], 0.5 * (-1.0) + 0.5 * 2.0)


def test_dense_aux_targets_and_loss_backward_on_real_round():
    game = Game(rng=random.Random(17))
    play_round(game, [HeuristicBot() for _ in range(4)])
    rnd = game.round
    assert rnd.phase == "round_end"

    aux_early = extract_dense_aux_targets(rnd, trick_index=0)
    aux_last = extract_dense_aux_targets(rnd, trick_index=len(rnd.history) - 1)
    assert 0.0 <= aux_early.remaining_attacker_points_norm <= 1.0
    assert aux_early.kitty_captured_by_attackers in (0.0, 1.0)
    assert 0.0 <= aux_early.remaining_trump_fraction <= 1.0
    assert aux_last.remaining_attacker_points_norm == 0.0
    assert aux_last.remaining_trump_fraction == 0.0

    # Verify AuxValueLoss produces finite gradients.
    loss_fn = AuxValueLoss()
    pv = torch.tensor([0.1, -0.2], requires_grad=True)
    pp = torch.tensor([0.3, 0.1], requires_grad=True)
    pk = torch.tensor([0.5, -0.5], requires_grad=True)
    pt = torch.tensor([0.25, 0.15], requires_grad=True)
    loss, parts = loss_fn(
        pred_value=pv,
        target_value=torch.tensor([0.5, -0.5]),
        pred_points=pp,
        target_points=torch.tensor([aux_early.remaining_attacker_points_norm, 0.0]),
        pred_kitty_logit=pk,
        target_kitty=torch.tensor([aux_early.kitty_captured_by_attackers, 0.0]),
        pred_trump_frac=pt,
        target_trump_frac=torch.tensor([aux_early.remaining_trump_fraction, 0.0]),
    )
    loss.backward()
    assert np.isfinite(parts["total"])
    assert pv.grad is not None and torch.isfinite(pv.grad).all()


def test_pbs_input_is_bit_invariant_to_hidden_cards_and_trains():
    game = Game(rng=random.Random(29))
    rnd = prepare_round(game, [HeuristicBot() for _ in range(4)])
    for _ in range(8):
        if rnd.phase != "play":
            break
        rnd.play(rnd.turn, HeuristicBot().decide_play(rnd, rnd.turn))
    # Advance to a non-banker actor so both opponent hands and kitty are hidden.
    while rnd.phase == "play" and rnd.turn == rnd.banker:
        rnd.play(rnd.turn, HeuristicBot().decide_play(rnd, rnd.turn))
    actor = rnd.turn
    assert actor != rnd.banker

    clone_a = copy.deepcopy(rnd)
    clone_b = copy.deepcopy(rnd)
    others = [s for s in range(4) if s != actor]
    pool = [c for s in others for c in clone_b.hands[s]] + list(clone_b.buried)
    pool = pool[7:] + pool[:7]
    pos = 0
    for s in others:
        n = len(clone_b.hands[s])
        clone_b.hands[s] = pool[pos:pos + n]
        pos += n
    clone_b.buried = pool[pos:]

    # Uniform belief marginals (same actor belief on both clones).
    belief = np.full((4, N_CARDS), 0.25, dtype=np.float32)
    action = [clone_a.hands[actor][0]]
    x_a = encode_pbs_action_input(clone_a, actor, belief, action)
    x_b = encode_pbs_action_input(clone_b, actor, belief, action)
    assert np.array_equal(x_a, x_b)

    # Entropy of uniform 4-way belief is maximal (= 1.0); deterministic belief has 0.0 entropy.
    ent_uni = belief_entropy_features(belief)
    assert np.allclose(ent_uni, 1.0)
    det_belief = np.zeros((4, N_CARDS), dtype=np.float32)
    det_belief[0, :] = 1.0
    assert np.allclose(belief_entropy_features(det_belief), 0.0)

    # Verify PublicBeliefValueHead trains cleanly and blends with world Q.
    torch.manual_seed(0)
    head = PublicBeliefValueHead(len(x_a), hidden_dim=32)
    opt = torch.optim.Adam(head.parameters(), lr=1e-2)
    xb = torch.from_numpy(np.stack([x_a, x_a * 0.5]))
    yb = torch.tensor([0.75, -0.25], dtype=torch.float32)
    loss0 = float(torch.nn.functional.mse_loss(head(xb), yb).item())
    for _ in range(30):
        opt.zero_grad()
        loss = torch.nn.functional.mse_loss(head(xb), yb)
        loss.backward()
        opt.step()
    loss1 = float(torch.nn.functional.mse_loss(head(xb), yb).item())
    assert loss1 < loss0 * 0.25

    blended = blend_world_and_pbs([0.2, 0.8], [0.6, 0.0], alpha=0.25)
    np.testing.assert_allclose(blended, [0.3, 0.6])


def test_pikl_closed_form_optimality_and_mixed_partner_harness():
    q = np.array([0.2, 0.9, 0.5, -0.3])
    anchor_logits = np.array([1.5, 0.2, 0.8, -0.5])
    anchor_probs = np.exp(anchor_logits - anchor_logits.max())
    anchor_probs /= anchor_probs.sum()

    # Large tau approaches human anchor; small tau concentrates on argmax Q.
    pi_high_tau = pikl_policy(q, anchor_logits, tau=100.0)
    np.testing.assert_allclose(pi_high_tau, anchor_probs, atol=2e-2)
    pi_low_tau = pikl_policy(q, anchor_logits, tau=0.01)
    assert int(np.argmax(pi_low_tau)) == 1 and pi_low_tau[1] > 0.99

    # Closed-form piKL strictly dominates both anchor and near-greedy on the piKL objective.
    tau = 0.5
    pi_star = pikl_policy(q, anchor_logits, tau=tau)
    obj_star = pikl_objective(pi_star, q, anchor_probs, tau)
    assert obj_star > pikl_objective(anchor_probs, q, anchor_probs, tau)
    assert obj_star > pikl_objective(pi_low_tau, q, anchor_probs, tau)

    # Mixed-partner benchmark smoke on real Sheng Ji deals.
    res = evaluate_mixed_partner(
        make_candidate=lambda _s: HeuristicBot(),
        partner_pool={"heuristic_a": lambda _s: HeuristicBot(), "heuristic_b": lambda _s: HeuristicBot()},
        make_opponent=lambda _s: HeuristicBot(),
        seeds=[401, 402],
    )
    assert set(res["partners"]) == {"heuristic_a", "heuristic_b"}
    assert np.isfinite(res["mean_across_partners"])
    assert res["worst_partner_level"] <= res["mean_across_partners"]
