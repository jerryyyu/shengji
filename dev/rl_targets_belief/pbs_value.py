"""Action-conditioned Public Belief State (PBS) value head V_IS(b, a).

Unlike determinized world-conditioned value evaluation E_w[V_world(w, a)]
(which already assumes full hidden-hand knowledge inside each world and is
therefore blind to information-gathering probes), V_IS(h_pub, hand, b_hat, a)
scores an action directly from the acting seat's public observation, belief
marginals, per-card/per-suit belief entropy, and candidate action encoding.
"""
from __future__ import annotations

from typing import Sequence

import numpy as np
import torch
import torch.nn as nn

from shengji.engine.round import Round
from shengji.rl.encode import CARD_INDEX, N_CARDS, encode_obs


def belief_entropy_features(belief_marginals: np.ndarray) -> np.ndarray:
    """Compute per-card Shannon entropy (54,) and summary entropy stats (5,).

    ``belief_marginals`` has shape ``(R, 54)`` where each column is a
    non-negative probability distribution over the ``R`` receivers (e.g.
    ``R=4`` other hands + kitty, or ``R=5`` all receivers).
    """
    b = np.asarray(belief_marginals, dtype=np.float64)
    if b.ndim != 2 or b.shape[1] != N_CARDS:
        raise ValueError(f"expected belief_marginals shape (R, {N_CARDS}), got {b.shape}")
    col_sum = b.sum(axis=0, keepdims=True)
    probs = np.where(col_sum > 1e-12, b / np.maximum(col_sum, 1e-12), 0.0)
    safe = np.clip(probs, 1e-12, 1.0)
    card_h = -np.sum(np.where(probs > 1e-12, probs * np.log(safe), 0.0), axis=0)
    # Normalize by log(R) so entropies lie in [0, 1].
    denom = float(np.log(max(2, b.shape[0])))
    card_h = (card_h / denom).astype(np.float32)
    # 4 suit-block mean entropies (13 cards each) + joker/overall mean entropy.
    summary = np.array(
        [
            float(card_h[0:13].mean()),
            float(card_h[13:26].mean()),
            float(card_h[26:39].mean()),
            float(card_h[39:52].mean()),
            float(card_h.mean()),
        ],
        dtype=np.float32,
    )
    return np.concatenate([card_h, summary])


def encode_pbs_action_input(
    rnd: Round,
    seat: int,
    belief_marginals: np.ndarray,
    action: Sequence[str],
) -> np.ndarray:
    """Strictly actor-private PBS input: ``[public_obs, belief_marginals, entropy, action]``.

    Reads ONLY ``encode_obs(rnd, seat)`` (own hand + public history + banker kitty
    when ``seat == rnd.banker``), the supplied belief marginals, their entropies,
    and the candidate action multihot. Never inspects hidden opponent hands.
    """
    pub = np.asarray(encode_obs(rnd, seat), dtype=np.float32).ravel()
    b = np.asarray(belief_marginals, dtype=np.float32)
    if b.ndim != 2 or b.shape[1] != N_CARDS:
        raise ValueError(f"expected belief_marginals shape (R, {N_CARDS}), got {b.shape}")
    ent = belief_entropy_features(b)
    act = np.zeros(N_CARDS, dtype=np.float32)
    for card in action:
        act[CARD_INDEX[card]] += 0.5
    return np.concatenate([pub, b.ravel(), ent, act]).astype(np.float32)


class PublicBeliefValueHead(nn.Module):
    """Residual MLP predicting imperfect-information action value V_IS(b, a)."""

    def __init__(self, input_dim: int, hidden_dim: int = 256):
        super().__init__()
        self.in_proj = nn.Linear(input_dim, hidden_dim)
        self.norm1 = nn.LayerNorm(hidden_dim)
        self.fc1 = nn.Linear(hidden_dim, hidden_dim)
        self.fc2 = nn.Linear(hidden_dim, hidden_dim)
        self.norm2 = nn.LayerNorm(hidden_dim)
        self.value_out = nn.Linear(hidden_dim, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = torch.nn.functional.gelu(self.norm1(self.in_proj(x)))
        r = self.fc2(torch.nn.functional.gelu(self.fc1(h)))
        h = self.norm2(h + r)
        return self.value_out(h).squeeze(-1)


def blend_world_and_pbs(
    world_q: Sequence[float] | np.ndarray,
    pbs_q: Sequence[float] | np.ndarray,
    *,
    alpha: float = 0.25,
) -> np.ndarray:
    """Convex combination ``(1 - alpha) * E_w[V_world(w, a)] + alpha * V_IS(b, a)``."""
    if not (0.0 <= alpha <= 1.0):
        raise ValueError("alpha must lie in [0, 1]")
    wq = np.asarray(world_q, dtype=np.float64)
    pq = np.asarray(pbs_q, dtype=np.float64)
    if wq.shape != pq.shape:
        raise ValueError(f"shape mismatch: {wq.shape} != {pq.shape}")
    return (1.0 - alpha) * wq + alpha * pq
