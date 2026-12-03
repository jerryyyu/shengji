"""Asymmetric Actor-Critic PyTorch networks with frozen R-NaD anchor support."""
from __future__ import annotations

import copy

import torch
import torch.nn as nn
import torch.nn.functional as F

from shengji.rl.encode import N_CARDS


class CandidateActor(nn.Module):
    """Variable-candidate policy over strictly private actor observations.

    Scores each legal candidate ``a_k in R^54`` jointly with ``obs_priv`` so
    the same actor architecture handles play, declare, and bury candidates.
    """

    def __init__(self, obs_dim: int, hidden_dim: int = 256):
        super().__init__()
        self.obs_proj = nn.Linear(obs_dim, hidden_dim)
        self.obs_norm = nn.LayerNorm(hidden_dim)
        self.act_proj = nn.Linear(N_CARDS, hidden_dim)
        self.head = nn.Sequential(
            nn.Linear(hidden_dim * 2, hidden_dim),
            nn.GELU(),
            nn.Linear(hidden_dim, 1),
        )

    def action_logits(
        self, obs: torch.Tensor, cand_matrix: torch.Tensor
    ) -> torch.Tensor:
        """Return ``(K,)`` logits for one decision's ``obs: (D,)`` and ``cand_matrix: (K, 54)``."""
        h_obs = F.gelu(self.obs_norm(self.obs_proj(obs)))
        h_act = F.gelu(self.act_proj(cand_matrix))
        h_obs_exp = h_obs.unsqueeze(0).expand(h_act.shape[0], -1)
        return self.head(torch.cat([h_obs_exp, h_act], dim=-1)).squeeze(-1)


class PrivilegedCritic(nn.Module):
    """Training-only value critic seeing the exact 4-hand + kitty true world."""

    def __init__(self, critic_dim: int, hidden_dim: int = 256):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(critic_dim, hidden_dim),
            nn.LayerNorm(hidden_dim),
            nn.GELU(),
            nn.Linear(hidden_dim, hidden_dim),
            nn.GELU(),
            nn.Linear(hidden_dim, 1),
        )

    def forward(self, critic_state: torch.Tensor) -> torch.Tensor:
        return self.net(critic_state).squeeze(-1)


class AsymmetricActorCritic(nn.Module):
    """Bundles deployment-legal ``CandidateActor``, privileged ``PrivilegedCritic``,
    and a frozen moving ``anchor_actor`` for Regularized Nash Dynamics (R-NaD)."""

    def __init__(self, obs_dim: int, critic_dim: int, hidden_dim: int = 256):
        super().__init__()
        self.actor = CandidateActor(obs_dim, hidden_dim=hidden_dim)
        self.critic = PrivilegedCritic(critic_dim, hidden_dim=hidden_dim)
        self.anchor_actor = copy.deepcopy(self.actor)
        for p in self.anchor_actor.parameters():
            p.requires_grad_(False)

    def sync_anchor(self) -> None:
        """Update the frozen R-NaD regularization anchor to the current actor weights."""
        self.anchor_actor.load_state_dict(self.actor.state_dict())
        for p in self.anchor_actor.parameters():
            p.requires_grad_(False)
