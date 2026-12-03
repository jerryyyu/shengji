"""Asymmetric Actor-Critic (PerfectDou-style PPO + GAE + R-NaD) + Exploiter League (#2285)."""
from __future__ import annotations

from .features import (
    CRITIC_WORLD_DIM,
    encode_action_candidates,
    encode_actor_obs,
    encode_critic_state,
)
from .model import AsymmetricActorCritic, CandidateActor, PrivilegedCritic
from .trainer import (
    ExploiterPool,
    PPOConfig,
    RolloutBatch,
    RolloutStep,
    collect_asymmetric_rollout,
    compute_gae,
    ppo_rnad_step,
)

__all__ = [
    "AsymmetricActorCritic",
    "CRITIC_WORLD_DIM",
    "CandidateActor",
    "ExploiterPool",
    "PPOConfig",
    "PrivilegedCritic",
    "RolloutBatch",
    "RolloutStep",
    "collect_asymmetric_rollout",
    "compute_gae",
    "encode_action_candidates",
    "encode_actor_obs",
    "encode_critic_state",
    "ppo_rnad_step",
]
