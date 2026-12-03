"""Unit, privacy, and end-to-end training tests for Asymmetric PPO + R-NaD."""
from __future__ import annotations

import copy
import random

import numpy as np
import torch
import torch.nn.functional as F

from dev.asymmetric_ppo_rnad.features import (
    CRITIC_WORLD_DIM,
    encode_action_candidates,
    encode_actor_obs,
    encode_critic_state,
)
from dev.asymmetric_ppo_rnad.model import AsymmetricActorCritic
from dev.asymmetric_ppo_rnad.trainer import (
    ExploiterPool,
    PPOConfig,
    RolloutBatch,
    RolloutStep,
    collect_asymmetric_rollout,
    compute_gae,
    ppo_rnad_step,
)
from shengji.ai.env import prepare_round
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game


def test_actor_obs_is_bit_invariant_while_critic_sees_true_world():
    """PerfectDou core guarantee: actor receives zero hidden-card information
    while the training-only critic observes the exact 4-hand + kitty world."""
    game = Game(rng=random.Random(53))
    rnd = prepare_round(game, [HeuristicBot() for _ in range(4)])
    for _ in range(8):
        if rnd.phase != "play":
            break
        rnd.play(rnd.turn, HeuristicBot().decide_play(rnd, rnd.turn))
    while rnd.phase == "play" and rnd.turn == rnd.banker:
        rnd.play(rnd.turn, HeuristicBot().decide_play(rnd, rnd.turn))
    actor = rnd.turn
    assert actor != rnd.banker

    clone_a = copy.deepcopy(rnd)
    clone_b = copy.deepcopy(rnd)
    others = [s for s in range(4) if s != actor]
    pool = [c for s in others for c in clone_b.hands[s]] + list(clone_b.buried)
    pool = pool[6:] + pool[:6]
    pos = 0
    for s in others:
        n = len(clone_b.hands[s])
        clone_b.hands[s] = pool[pos:pos + n]
        pos += n
    clone_b.buried = pool[pos:]

    obs_a = encode_actor_obs(clone_a, actor)
    obs_b = encode_actor_obs(clone_b, actor)
    assert np.array_equal(obs_a, obs_b)

    crit_a = encode_critic_state(clone_a, actor)
    crit_b = encode_critic_state(clone_b, actor)
    assert len(crit_a) == len(obs_a) + CRITIC_WORLD_DIM
    assert not np.array_equal(crit_a, crit_b)


def test_compute_gae_exact_identities_and_done_boundaries():
    # Two concatenated episodes of length 2 each.
    rewards = [0.0, 1.0, 0.0, -1.0]
    values = [0.2, 0.5, -0.1, -0.4]
    dones = [False, True, False, True]

    # lam=1.0, gamma=1.0 -> exact MC return minus baseline per episode.
    adv_mc, ret_mc = compute_gae(rewards, values, dones, gamma=1.0, lam=1.0)
    np.testing.assert_allclose(ret_mc, [1.0, 1.0, -1.0, -1.0])
    np.testing.assert_allclose(adv_mc, [0.8, 0.5, -0.9, -0.6])

    # lam=0.0, gamma=1.0 -> exact 1-step TD residuals respecting done boundary at t=1.
    adv_td0, _ = compute_gae(rewards, values, dones, gamma=1.0, lam=0.0)
    np.testing.assert_allclose(adv_td0, [0.3, 0.5, -0.3, -0.6])


def test_ppo_rnad_step_improves_positive_action_and_rnad_constrains_kl():
    torch.manual_seed(7)
    obs_dim = 32
    critic_dim = obs_dim + CRITIC_WORLD_DIM
    cands = encode_action_candidates([["SA"], ["HA"], ["DA"], ["CA"]])
    obs = np.linspace(-0.5, 0.5, obs_dim, dtype=np.float32)
    c_state = np.zeros(critic_dim, dtype=np.float32)

    def run_steps(eta: float) -> tuple[float, float]:
        torch.manual_seed(7)
        model = AsymmetricActorCritic(obs_dim, critic_dim, hidden_dim=32)
        opt = torch.optim.Adam(
            list(model.actor.parameters()) + list(model.critic.parameters()), lr=2e-2
        )
        cfg = PPOConfig(rnad_eta=eta, entropy_coef=0.0)
        with torch.no_grad():
            lp0 = F.log_softmax(
                model.actor.action_logits(torch.from_numpy(obs), torch.from_numpy(cands)),
                dim=-1,
            )
            p_before = float(lp0[1].exp().item())
        for _ in range(15):
            with torch.no_grad():
                lp_cur = F.log_softmax(
                    model.actor.action_logits(torch.from_numpy(obs), torch.from_numpy(cands)),
                    dim=-1,
                )
            step = RolloutStep(
                actor_obs=obs,
                critic_state=c_state,
                candidates=cands,
                action_index=1,
                old_log_prob=float(lp_cur[1].item()),
                value=0.0,
                reward=1.0,
                done=True,
            )
            batch = RolloutBatch(
                steps=[step],
                advantages=np.array([1.0]),
                returns=np.array([1.0]),
            )
            stats = ppo_rnad_step(model, opt, batch, cfg, normalize_advantages=False)
        with torch.no_grad():
            lp1 = F.log_softmax(
                model.actor.action_logits(torch.from_numpy(obs), torch.from_numpy(cands)),
                dim=-1,
            )
            p_after = float(lp1[1].exp().item())
        return p_after - p_before, stats["rnad_kl"]

    gain_free, _ = run_steps(eta=0.0)
    gain_reg, kl_reg = run_steps(eta=1.0)
    assert gain_free > 0.2
    assert gain_reg > 0.0
    # Stronger R-NaD regularization keeps the policy closer to the anchor.
    assert gain_reg < gain_free
    assert kl_reg >= 0.0


def test_real_round_asymmetric_rollout_update_and_exploiter_pool():
    torch.manual_seed(3)
    game = Game(rng=random.Random(61))
    rnd = prepare_round(game, [HeuristicBot() for _ in range(4)])
    obs_dim = len(encode_actor_obs(rnd, 0))
    critic_dim = len(encode_critic_state(rnd, 0))

    model = AsymmetricActorCritic(obs_dim, critic_dim, hidden_dim=32)
    cfg = PPOConfig(action_cap=16, rnad_eta=0.05)
    batch = collect_asymmetric_rollout(model, seeds=[61], config=cfg, train_team=0)
    assert len(batch.steps) > 0
    assert np.isfinite(batch.advantages).all()
    assert np.isfinite(batch.returns).all()

    opt = torch.optim.Adam(
        list(model.actor.parameters()) + list(model.critic.parameters()), lr=1e-3
    )
    stats = ppo_rnad_step(model, opt, batch, cfg)
    assert all(np.isfinite(v) for v in stats.values())

    # Verify ExploiterPool prioritizes higher-win-rate exploiters over weak ones.
    pool = ExploiterPool(main_prob=0.2, historical_prob=0.2, exploiter_prob=0.6)
    pool.register("main", "main", model.actor.state_dict())
    pool.register("hist-1", "historical", model.actor.state_dict())
    pool.register("exp-weak", "exploiter", model.actor.state_dict())
    pool.register("exp-strong", "exploiter", model.actor.state_dict())
    for _ in range(10):
        pool.record_result("exp-weak", 0.1)
        pool.record_result("exp-strong", 0.9)
    rng = random.Random(123)
    draws = [pool.sample_opponent(rng).name for _ in range(400)]
    assert draws.count("exp-strong") > draws.count("exp-weak") * 3
