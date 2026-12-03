"""TD(lambda) + exact-endgame value bootstrapping and KataGo dense auxiliary targets.

Replaces pure Monte Carlo round-outcome supervision on early-trick states with:
1. Backwards TD(lambda) targets anchored by exact-endgame ground-truth values
   at <= 7-card states (eliminating late-game MC variance from early tricks)
   and blended with the realized round outcome.
2. Lightweight dense auxiliary targets extracted directly from completed rounds:
   remaining attacker points, attacker kitty capture, and remaining trump ratio.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from shengji.engine.cards import Ordering, total_points
from shengji.engine.round import Round


def compute_td_lambda_targets(
    predicted_values: Sequence[float] | np.ndarray,
    mc_outcome: float,
    *,
    exact_anchors: Mapping[int, float] | None = None,
    lam: float = 0.8,
    mc_blend: float = 0.5,
) -> np.ndarray:
    """Compute TD(lambda) value targets blended with ``mc_outcome``.

    For a trajectory of ``T`` trick-end predictions ``v_0, ..., v_{T-1}`` and
    final round outcome ``z = mc_outcome``:
      - Backward recursion starts at ``G_T = z``.
      - At any step ``t`` present in ``exact_anchors``, the zero-variance exact
        solver value ``exact_anchors[t]`` overrides both ``G_t`` and the
        continuation backed up to earlier tricks ``< t`` (blocking noisy
        endgame rollouts from contaminating earlier tricks).
      - Otherwise ``G_t = (1 - lam) * v_{t+1} + lam * G_{t+1}`` (with ``G_{T-1} = z``).
      - Final target at non-anchored steps is ``(1 - mc_blend) * G_t + mc_blend * z``;
        anchored steps retain their exact ground-truth value ``exact_anchors[t]``.
    """
    if not (0.0 <= lam <= 1.0):
        raise ValueError("lam must lie in [0, 1]")
    if not (0.0 <= mc_blend <= 1.0):
        raise ValueError("mc_blend must lie in [0, 1]")
    v = np.asarray(predicted_values, dtype=np.float64)
    if v.ndim != 1 or len(v) == 0:
        raise ValueError("predicted_values must be a non-empty 1D array")
    if not np.isfinite(v).all() or not np.isfinite(mc_outcome):
        raise ValueError("predicted_values and mc_outcome must be finite")

    anchors = dict(exact_anchors or {})
    t_len = len(v)
    td = np.empty(t_len, dtype=np.float64)
    next_g = float(mc_outcome)
    for t in range(t_len - 1, -1, -1):
        if t in anchors:
            val = float(anchors[t])
            td[t] = val
            next_g = val
        elif t == t_len - 1:
            td[t] = float(mc_outcome)
            next_g = float(mc_outcome)
        else:
            g_t = (1.0 - lam) * float(v[t + 1]) + lam * next_g
            td[t] = g_t
            next_g = g_t

    out = (1.0 - mc_blend) * td + mc_blend * float(mc_outcome)
    for t, val in anchors.items():
        if 0 <= t < t_len:
            out[t] = float(val)
    return out


@dataclass(frozen=True)
class AuxTargets:
    """Dense trick-boundary auxiliary supervision extracted from a completed round."""

    #: Attacker points scored strictly after ``trick_index`` (normalized by 200.0).
    remaining_attacker_points_norm: float
    #: 1.0 if attackers won the final trick (capturing the kitty bonus), else 0.0.
    kitty_captured_by_attackers: float
    #: Fraction of cards still unplayed after ``trick_index`` that are trump.
    remaining_trump_fraction: float


def extract_dense_aux_targets(completed_round: Round, trick_index: int) -> AuxTargets:
    """Extract dense auxiliary targets at completed trick ``trick_index`` (0-based).

    Uses only the recorded trick history and ordering of ``completed_round``.
    """
    if completed_round.phase != "round_end" or not completed_round.history:
        raise ValueError("extract_dense_aux_targets requires a completed round")
    n_tricks = len(completed_round.history)
    if not (0 <= trick_index < n_tricks):
        raise ValueError(f"trick_index {trick_index} out of range [0, {n_tricks})")
    ordering = completed_round.ordering
    if ordering is None:
        ordering = Ordering(completed_round.trump_suit, completed_round.trump_rank)

    banker_team = {int(completed_round.banker), (int(completed_round.banker) + 2) % 4}
    rem_attacker_pts = 0
    rem_cards = 0
    rem_trumps = 0
    for trick in completed_round.history[trick_index + 1:]:
        if trick.winner is not None and int(trick.winner) not in banker_team:
            rem_attacker_pts += int(trick.points)
        for play in trick.plays:
            for card in play.cards:
                rem_cards += 1
                if ordering.is_trump(card):
                    rem_trumps += 1

    last_winner = completed_round.history[-1].winner
    kitty_captured = 1.0 if (last_winner is not None and int(last_winner) not in banker_team) else 0.0
    if kitty_captured > 0.0 and trick_index < n_tricks - 1:
        rem_attacker_pts += int(completed_round.kitty_bonus)

    pts_norm = min(1.0, max(0.0, float(rem_attacker_pts) / 200.0))
    trump_frac = float(rem_trumps) / rem_cards if rem_cards > 0 else 0.0
    return AuxTargets(
        remaining_attacker_points_norm=pts_norm,
        kitty_captured_by_attackers=kitty_captured,
        remaining_trump_fraction=trump_frac,
    )


@dataclass(frozen=True)
class AuxLossConfig:
    """Loss weights for combined value + dense auxiliary supervision."""

    value_weight: float = 1.0
    points_weight: float = 0.25
    kitty_weight: float = 0.15
    trump_weight: float = 0.10


class AuxValueLoss(nn.Module):
    """Joint loss for scalar value regression plus KataGo-style dense aux heads."""

    def __init__(self, config: AuxLossConfig | None = None):
        super().__init__()
        self.config = config or AuxLossConfig()

    def forward(
        self,
        *,
        pred_value: torch.Tensor,
        target_value: torch.Tensor,
        pred_points: torch.Tensor,
        target_points: torch.Tensor,
        pred_kitty_logit: torch.Tensor,
        target_kitty: torch.Tensor,
        pred_trump_frac: torch.Tensor,
        target_trump_frac: torch.Tensor,
    ) -> tuple[torch.Tensor, dict[str, float]]:
        l_val = F.mse_loss(pred_value, target_value)
        l_pts = F.smooth_l1_loss(pred_points, target_points)
        l_kit = F.binary_cross_entropy_with_logits(pred_kitty_logit, target_kitty)
        l_trp = F.mse_loss(pred_trump_frac, target_trump_frac)
        c = self.config
        total = (
            c.value_weight * l_val
            + c.points_weight * l_pts
            + c.kitty_weight * l_kit
            + c.trump_weight * l_trp
        )
        return total, {
            "total": float(total.detach().item()),
            "value": float(l_val.detach().item()),
            "points": float(l_pts.detach().item()),
            "kitty": float(l_kit.detach().item()),
            "trump": float(l_trp.detach().item()),
        }
