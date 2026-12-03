"""PerfectDou-style Asymmetric PPO + GAE(lambda) + R-NaD trainer and Exploiter League."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import random
from typing import Callable, Sequence

import numpy as np
import torch
import torch.nn.functional as F

from shengji.ai.env import prepare_round
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.harvest.legal import enumerate_legal
from shengji.rl.value_afterstate import category_signed_level, signed_level_category

from .features import encode_action_candidates, encode_actor_obs, encode_critic_state
from .model import AsymmetricActorCritic, CandidateActor


@dataclass(frozen=True)
class PPOConfig:
    """Hyperparameters for Asymmetric PPO + GAE(lambda) + R-NaD."""

    gamma: float = 1.0
    gae_lambda: float = 0.95
    clip_eps: float = 0.2
    value_coef: float = 0.5
    entropy_coef: float = 0.01
    #: R-NaD reward-transformation coefficient ``r_t -= eta * log(pi / pi_reg)``
    #: (enters both sampled trajectory returns/GAE/critic targets and actor KL).
    rnad_eta: float = 0.1
    max_grad_norm: float = 1.0
    action_cap: int = 32
    #: Optional execution device (e.g. "cpu", "mps", "cuda"); None uses model's device.
    device: str | None = None


def resolve_device(device: str | torch.device | None, model: torch.nn.Module) -> torch.device:
    """Resolve training/rollout device, defaulting to ``model``'s current parameter device."""
    if device is not None:
        return torch.device(device)
    try:
        return next(model.parameters()).device
    except StopIteration:
        return torch.device("cpu")


@dataclass
class RolloutStep:
    """Single actor decision stored with private obs, privileged critic state, and R-NaD terms."""

    actor_obs: np.ndarray
    critic_state: np.ndarray
    candidates: np.ndarray
    action_index: int
    old_log_prob: float
    anchor_log_prob: float
    value: float
    reward: float
    done: bool


@dataclass
class RolloutBatch:
    """Rollout steps with GAE advantages, R-NaD shaped returns, and league metadata."""

    steps: list[RolloutStep]
    advantages: np.ndarray
    returns: np.ndarray
    opponents_used: list[str] = field(default_factory=list)


def compute_gae(
    rewards: Sequence[float] | np.ndarray,
    values: Sequence[float] | np.ndarray,
    dones: Sequence[bool] | np.ndarray,
    *,
    gamma: float = 1.0,
    lam: float = 0.95,
) -> tuple[np.ndarray, np.ndarray]:
    """Exact Generalized Advantage Estimation respecting episode ``done`` boundaries."""
    r = np.asarray(rewards, dtype=np.float64)
    v = np.asarray(values, dtype=np.float64)
    d = np.asarray(dones, dtype=bool)
    if not (len(r) == len(v) == len(d)) or len(r) == 0:
        raise ValueError("rewards, values, and dones must be non-empty equal-length sequences")

    n = len(r)
    adv = np.zeros(n, dtype=np.float64)
    gae = 0.0
    for t in range(n - 1, -1, -1):
        non_terminal = 0.0 if d[t] else 1.0
        next_v = 0.0 if (t == n - 1 or d[t]) else float(v[t + 1])
        delta = float(r[t]) + float(gamma) * next_v * non_terminal - float(v[t])
        gae = delta + float(gamma) * float(lam) * non_terminal * gae
        adv[t] = gae
    returns = adv + v
    return adv, returns


@dataclass
class LeagueMember:
    """One frozen checkpoint or exploiter tracked by ``ExploiterPool``."""

    name: str
    role: str  # "main" | "historical" | "exploiter"
    state_dict: dict
    win_rate_vs_main: float = 0.5
    games: int = 0


@dataclass
class ExploiterPool:
    """Manages self-play, historical snapshots, and best-response exploiters."""

    main_prob: float = 0.5
    historical_prob: float = 0.25
    exploiter_prob: float = 0.25
    members: list[LeagueMember] = field(default_factory=list)

    def register(self, name: str, role: str, state_dict: dict) -> None:
        if role not in ("main", "historical", "exploiter"):
            raise ValueError(f"unknown league role: {role!r}")
        cpu_sd = {k: v.detach().cpu().clone() for k, v in state_dict.items()}
        self.members.append(LeagueMember(name=name, role=role, state_dict=cpu_sd))

    def record_result(self, name: str, win: float) -> None:
        for m in self.members:
            if m.name == name:
                m.games += 1
                m.win_rate_vs_main += (float(win) - m.win_rate_vs_main) / m.games
                return
        raise KeyError(f"unknown league member: {name!r}")

    def sample_opponent(self, rng: random.Random) -> LeagueMember:
        """Prioritize stronger exploiters while retaining main and historical diversity."""
        if not self.members:
            raise ValueError("ExploiterPool is empty")
        by_role = {
            r: [m for m in self.members if m.role == r]
            for r in ("main", "historical", "exploiter")
        }
        available = [
            (r, p)
            for r, p in (
                ("main", self.main_prob),
                ("historical", self.historical_prob),
                ("exploiter", self.exploiter_prob),
            )
            if by_role[r] and p > 0
        ]
        total_p = sum(p for _, p in available)
        draw = rng.random() * total_p
        chosen_role = available[-1][0]
        acc = 0.0
        for r, p in available:
            acc += p
            if draw <= acc:
                chosen_role = r
                break
        pool = by_role[chosen_role]
        if chosen_role == "exploiter" and len(pool) > 1:
            weights = [max(0.05, m.win_rate_vs_main) for m in pool]
            return rng.choices(pool, weights=weights, k=1)[0]
        return rng.choice(pool)


def ppo_rnad_step(
    model: AsymmetricActorCritic,
    optimizer: torch.optim.Optimizer,
    batch: RolloutBatch,
    config: PPOConfig,
    *,
    normalize_advantages: bool = True,
) -> dict[str, float]:
    """Run one Asymmetric PPO + R-NaD gradient step on ``resolve_device(config.device, model)``."""
    if not batch.steps:
        raise ValueError("RolloutBatch must contain at least one step")

    dev = resolve_device(config.device, model)
    model.to(dev)

    adv = np.asarray(batch.advantages, dtype=np.float64)
    if normalize_advantages and len(adv) > 1:
        std = float(adv.std())
        if std > 1e-8:
            adv = (adv - float(adv.mean())) / std
    adv_t = torch.tensor(adv, dtype=torch.float32, device=dev)
    ret_t = torch.tensor(batch.returns, dtype=torch.float32, device=dev)

    policy_losses = []
    entropies = []
    rnad_kls = []
    critic_states = []

    for idx, step in enumerate(batch.steps):
        obs_t = torch.from_numpy(step.actor_obs).to(dev)
        cands_t = torch.from_numpy(step.candidates).to(dev)
        logits = model.actor.action_logits(obs_t, cands_t)
        log_probs = F.log_softmax(logits, dim=-1)
        probs = log_probs.exp()
        chosen_lp = log_probs[step.action_index]
        old_lp = torch.tensor(step.old_log_prob, dtype=torch.float32, device=dev)

        ratio = torch.exp(chosen_lp - old_lp)
        a_i = adv_t[idx]
        unclipped = ratio * a_i
        clipped = torch.clamp(ratio, 1.0 - config.clip_eps, 1.0 + config.clip_eps) * a_i
        policy_losses.append(-torch.minimum(unclipped, clipped))
        entropies.append(-(probs * log_probs).sum())

        if config.rnad_eta > 0.0:
            with torch.no_grad():
                anchor_lp = F.log_softmax(
                    model.anchor_actor.action_logits(obs_t, cands_t), dim=-1
                )
            kl = (probs * (log_probs - anchor_lp)).sum()
            rnad_kls.append(kl)
        critic_states.append(step.critic_state)

    critic_batch = torch.from_numpy(np.stack(critic_states).astype(np.float32)).to(dev)
    pred_values = model.critic(critic_batch)

    policy_loss = torch.stack(policy_losses).mean()
    value_loss = F.mse_loss(pred_values, ret_t)
    entropy = torch.stack(entropies).mean()
    rnad_kl = torch.stack(rnad_kls).mean() if rnad_kls else torch.tensor(0.0, device=dev)

    total_loss = (
        policy_loss
        + config.value_coef * value_loss
        - config.entropy_coef * entropy
        + config.rnad_eta * rnad_kl
    )

    optimizer.zero_grad()
    total_loss.backward()
    torch.nn.utils.clip_grad_norm_(
        list(model.actor.parameters()) + list(model.critic.parameters()),
        config.max_grad_norm,
    )
    optimizer.step()

    return {
        "total_loss": float(total_loss.detach().item()),
        "policy_loss": float(policy_loss.detach().item()),
        "value_loss": float(value_loss.detach().item()),
        "entropy": float(entropy.detach().item()),
        "rnad_kl": float(rnad_kl.detach().item()),
    }


def _sample_actor_action(
    actor: CandidateActor,
    obs: np.ndarray,
    cands: np.ndarray,
    device: torch.device,
    rng: torch.Generator,
) -> tuple[int, torch.Tensor]:
    obs_t = torch.from_numpy(obs).to(device)
    cands_t = torch.from_numpy(cands).to(device)
    logits = actor.action_logits(obs_t, cands_t)
    log_probs = F.log_softmax(logits, dim=-1)
    probs_cpu = log_probs.exp().detach().cpu()
    pick = int(torch.multinomial(probs_cpu, num_samples=1, generator=rng).item())
    return pick, log_probs


def collect_asymmetric_rollout(
    model: AsymmetricActorCritic,
    seeds: Sequence[int],
    config: PPOConfig,
    *,
    train_team: int = 0,
    opponent_pool: ExploiterPool | None = None,
    prepare_bots_fn: Callable[[int], list] | None = None,
    update_pool_results: bool = True,
) -> RolloutBatch:
    """Play real Sheng Ji rounds collecting private actor obs + privileged critic states.

    - Applies the R-NaD reward transformation directly to each actor step:
      ``r_t = -config.rnad_eta * (log_pi(a_t | x_t) - log_pi_reg(a_t | x_t))``
      before adding the terminal signed-level team outcome on the final step,
      so R-NaD shaping genuinely enters sampled returns, GAE advantages, and
      critic value targets.
    - When ``opponent_pool`` is provided, samples a league opponent per deal
      via ``opponent_pool.sample_opponent``, plays opponent seats with that
      checkpoint actor on ``device``, and updates league win statistics.
    - Supports explicit ``config.device`` plumbing (``cpu`` / ``mps`` / ``cuda``).
    """
    dev = resolve_device(config.device, model)
    model.to(dev)
    model.eval()

    steps: list[RolloutStep] = []
    opponents_used: list[str] = []
    heuristic = HeuristicBot()
    opp_actor: CandidateActor | None = None
    if opponent_pool is not None:
        opp_actor = copy.deepcopy(model.actor).to(dev)
        opp_actor.eval()

    with torch.no_grad():
        for seed in seeds:
            s_int = int(seed)
            py_rng = random.Random(s_int)
            game = Game(rng=py_rng)
            prep_bots = (
                prepare_bots_fn(s_int)
                if prepare_bots_fn is not None
                else [HeuristicBot() for _ in range(4)]
            )
            rnd = prepare_round(game, prep_bots)

            selected_member: LeagueMember | None = None
            if opponent_pool is not None and opp_actor is not None:
                selected_member = opponent_pool.sample_opponent(random.Random(s_int + 17))
                opp_actor.load_state_dict(selected_member.state_dict)
                opp_actor.to(dev)
                opp_actor.eval()
                opponents_used.append(selected_member.name)
            else:
                opponents_used.append("heuristic")

            per_seat: dict[int, list[RolloutStep]] = {s: [] for s in range(4) if s % 2 == train_team}
            t_rng = torch.Generator().manual_seed(s_int + 1)

            while rnd.phase == "play":
                seat = int(rnd.turn)
                if seat % 2 != train_team:
                    if opp_actor is not None:
                        anc = heuristic.decide_play(rnd, seat)
                        leg = enumerate_legal(rnd, seat, cap=config.action_cap, must_include=[anc])
                        acts = [list(a) for a in leg.actions]
                        opp_obs = encode_actor_obs(rnd, seat)
                        opp_cands = encode_action_candidates(acts)
                        opp_pick, _ = _sample_actor_action(opp_actor, opp_obs, opp_cands, dev, t_rng)
                        rnd.play(seat, acts[opp_pick])
                    else:
                        rnd.play(seat, heuristic.decide_play(rnd, seat))
                    continue

                anchor = heuristic.decide_play(rnd, seat)
                legal = enumerate_legal(rnd, seat, cap=config.action_cap, must_include=[anchor])
                actions = [list(a) for a in legal.actions]
                obs = encode_actor_obs(rnd, seat)
                c_state = encode_critic_state(rnd, seat)
                cands = encode_action_candidates(actions)

                pick, log_probs = _sample_actor_action(model.actor, obs, cands, dev, t_rng)
                obs_t = torch.from_numpy(obs).to(dev)
                cands_t = torch.from_numpy(cands).to(dev)
                anchor_lps = F.log_softmax(model.anchor_actor.action_logits(obs_t, cands_t), dim=-1)

                old_lp = float(log_probs[pick].item())
                anc_lp = float(anchor_lps[pick].item())
                # R-NaD reward transformation enters the trajectory return directly.
                rnad_step_reward = -float(config.rnad_eta) * (old_lp - anc_lp)
                val = float(model.critic(torch.from_numpy(c_state).to(dev).unsqueeze(0)).item())

                per_seat[seat].append(
                    RolloutStep(
                        actor_obs=obs,
                        critic_state=c_state,
                        candidates=cands,
                        action_index=pick,
                        old_log_prob=old_lp,
                        anchor_log_prob=anc_lp,
                        value=val,
                        reward=rnad_step_reward,
                        done=False,
                    )
                )
                rnd.play(seat, actions[pick])

            banker_team = {int(rnd.banker), (int(rnd.banker) + 2) % 4}
            train_outcome = 0.0
            for seat, seat_steps in per_seat.items():
                if not seat_steps:
                    continue
                cat = signed_level_category(int(rnd.attacker_points), seat not in banker_team)
                outcome = float(category_signed_level(cat))
                train_outcome = outcome
                seat_steps[-1].reward += outcome
                seat_steps[-1].done = True
                steps.extend(seat_steps)

            if selected_member is not None and opponent_pool is not None and update_pool_results:
                opp_win = 1.0 if train_outcome < 0.0 else (0.5 if train_outcome == 0.0 else 0.0)
                opponent_pool.record_result(selected_member.name, opp_win)

    model.train()
    adv, ret = compute_gae(
        [s.reward for s in steps],
        [s.value for s in steps],
        [s.done for s in steps],
        gamma=config.gamma,
        lam=config.gae_lambda,
    )
    return RolloutBatch(steps=steps, advantages=adv, returns=ret, opponents_used=opponents_used)
