"""Unit, privacy, R-NaD reward dynamics, league, and device tests for Asymmetric PPO + R-NaD."""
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
    resolve_device,
)
from shengji.ai.env import prepare_round
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game


def test_actor_obs_private_for_nonbanker_and_exposes_known_kitty_for_banker():
    """PerfectDou guarantee: non-banker actor is bit-invariant to hidden hands and
    kitty; banker actor is bit-invariant to hidden opponent/partner hands while
    observing its own known buried kitty; critic sees the full 4-hand + kitty world."""
    game = Game(rng=random.Random(53))
    rnd = prepare_round(game, [HeuristicBot() for _ in range(4)])
    for _ in range(8):
        if rnd.phase != "play":
            break
        rnd.play(rnd.turn, HeuristicBot().decide_play(rnd, rnd.turn))
    banker = int(rnd.banker)
    non_banker = (banker + 1) % 4

    # 1. Non-banker: swap hidden hands + buried kitty -> actor obs bit-identical, critic changes.
    clone_a = copy.deepcopy(rnd)
    clone_b = copy.deepcopy(rnd)
    others = [s for s in range(4) if s != non_banker]
    pool = [c for s in others for c in clone_b.hands[s]] + list(clone_b.buried)
    pool = pool[6:] + pool[:6]
    pos = 0
    for s in others:
        n = len(clone_b.hands[s])
        clone_b.hands[s] = pool[pos:pos + n]
        pos += n
    clone_b.buried = pool[pos:]

    obs_a = encode_actor_obs(clone_a, non_banker)
    obs_b = encode_actor_obs(clone_b, non_banker)
    assert np.array_equal(obs_a, obs_b)
    crit_a = encode_critic_state(clone_a, non_banker)
    crit_b = encode_critic_state(clone_b, non_banker)
    assert len(crit_a) == len(obs_a) + CRITIC_WORLD_DIM
    assert not np.array_equal(crit_a, crit_b)

    # 2. Banker: swap ONLY hidden opponent/partner hands (kitty unchanged) -> bit-identical.
    b_a = copy.deepcopy(rnd)
    b_b = copy.deepcopy(rnd)
    b_others = [s for s in range(4) if s != banker]
    h_pool = [c for s in b_others for c in b_b.hands[s]]
    h_pool = h_pool[5:] + h_pool[:5]
    pos = 0
    for s in b_others:
        n = len(b_b.hands[s])
        b_b.hands[s] = h_pool[pos:pos + n]
        pos += n
    assert np.array_equal(encode_actor_obs(b_a, banker), encode_actor_obs(b_b, banker))

    # 3. Banker: change a card in banker's own buried kitty -> banker actor obs MUST change.
    b_c = copy.deepcopy(rnd)
    other_seat = b_others[0]
    b_c.buried[0], b_c.hands[other_seat][0] = b_c.hands[other_seat][0], b_c.buried[0]
    if sorted(b_c.buried) != sorted(b_a.buried):
        assert not np.array_equal(encode_actor_obs(b_a, banker), encode_actor_obs(b_c, banker))


def test_compute_gae_exact_identities_and_done_boundaries():
    rewards = [0.0, 1.0, 0.0, -1.0]
    values = [0.2, 0.5, -0.1, -0.4]
    dones = [False, True, False, True]

    adv_mc, ret_mc = compute_gae(rewards, values, dones, gamma=1.0, lam=1.0)
    np.testing.assert_allclose(ret_mc, [1.0, 1.0, -1.0, -1.0])
    np.testing.assert_allclose(adv_mc, [0.8, 0.5, -0.9, -0.6])

    adv_td0, _ = compute_gae(rewards, values, dones, gamma=1.0, lam=0.0)
    np.testing.assert_allclose(adv_td0, [0.3, 0.5, -0.3, -0.6])


def test_rnad_reward_transformation_enters_sampled_returns_advantages_and_critic_targets():
    """Distinguishes true R-NaD reward dynamics from fixed-anchor actor-KL PPO:
    with distinct actor and anchor policies on a real Round, eta=0.0 vs eta=0.5
    must yield strictly different intermediate rewards, GAE advantages, and critic targets."""
    torch.manual_seed(11)
    game = Game(rng=random.Random(71))
    rnd = prepare_round(game, [HeuristicBot() for _ in range(4)])
    obs_dim = len(encode_actor_obs(rnd, 0))
    critic_dim = len(encode_critic_state(rnd, 0))

    model = AsymmetricActorCritic(obs_dim, critic_dim, hidden_dim=32)
    # Perturb behavior actor away from frozen anchor so log(pi / pi_reg) != 0.
    with torch.no_grad():
        for p in model.actor.parameters():
            p.add_(0.25 * torch.randn_like(p))

    b_zero = collect_asymmetric_rollout(
        model, seeds=[71], config=PPOConfig(action_cap=16, rnad_eta=0.0), train_team=0
    )
    b_rnad = collect_asymmetric_rollout(
        model, seeds=[71], config=PPOConfig(action_cap=16, rnad_eta=0.5), train_team=0
    )
    assert len(b_zero.steps) == len(b_rnad.steps) > 10
    # Intermediate rewards at eta=0 are identically 0, while eta=0.5 carries -0.5*(lp - anchor_lp).
    inter_zero = [s.reward for s in b_zero.steps if not s.done]
    inter_rnad = [s.reward for s in b_rnad.steps if not s.done]
    assert np.allclose(inter_zero, 0.0)
    assert any(abs(r) > 1e-6 for r in inter_rnad)
    for s in b_rnad.steps:
        if not s.done:
            assert np.isclose(s.reward, -0.5 * (s.old_log_prob - s.anchor_log_prob), atol=1e-6)
    # Advantages and critic targets must strictly differ between eta=0 and eta=0.5.
    assert not np.allclose(b_zero.advantages, b_rnad.advantages)
    assert not np.allclose(b_zero.returns, b_rnad.returns)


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
        cfg = PPOConfig(rnad_eta=eta, entropy_coef=0.0, device="cpu")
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
                anchor_log_prob=float(lp0[1].item()),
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
    assert gain_reg < gain_free
    assert kl_reg >= 0.0


def test_exploiter_pool_wired_into_rollout_and_device_plumbing():
    """collect_asymmetric_rollout selects and plays ExploiterPool checkpoints,
    records win statistics, and supports explicit device plumbing."""
    torch.manual_seed(3)
    game = Game(rng=random.Random(61))
    rnd = prepare_round(game, [HeuristicBot() for _ in range(4)])
    obs_dim = len(encode_actor_obs(rnd, 0))
    critic_dim = len(encode_critic_state(rnd, 0))

    model = AsymmetricActorCritic(obs_dim, critic_dim, hidden_dim=32)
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

    target_dev = "mps" if torch.backends.mps.is_available() else "cpu"
    cfg = PPOConfig(action_cap=16, rnad_eta=0.05, device=target_dev)
    assert resolve_device(cfg.device, model).type == target_dev

    games_before = sum(m.games for m in pool.members)
    batch = collect_asymmetric_rollout(
        model, seeds=[61, 62], config=cfg, train_team=0, opponent_pool=pool
    )
    assert len(batch.steps) > 0
    assert len(batch.opponents_used) == 2
    assert all(name != "heuristic" for name in batch.opponents_used)
    assert sum(m.games for m in pool.members) == games_before + 2

    opt = torch.optim.Adam(
        list(model.actor.parameters()) + list(model.critic.parameters()), lr=1e-3
    )
    stats = ppo_rnad_step(model, opt, batch, cfg)
    assert all(np.isfinite(v) for v in stats.values())
    assert next(model.actor.parameters()).device.type == target_dev
