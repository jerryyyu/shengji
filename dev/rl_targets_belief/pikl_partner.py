"""Human-partner robustness via piKL regularization and mixed-partner evaluation.

Implements:
1. Closed-form piKL (Jacob et al., ICML 2022) policy regularization toward a
   human/reference anchor policy:
       pi*(a) = argmax_pi [ E_pi[Q(a)] - tau * KL(pi || pi_ref) ]
              = softmax(log pi_ref(a) + Q(a) / tau)
2. Seat-swapped mixed-partner benchmark pairing a candidate bot with a diverse
   pool of partners (e.g. heuristic, older checkpoints, human-imitation policy)
   against a fixed opponent pair, exposing brittle self-play conventions.
"""
from __future__ import annotations

import copy
import math
import random
from typing import Callable, Mapping, Sequence

import numpy as np

from shengji.ai.env import play_prepared_round, prepare_round
from shengji.engine.game import Game
from shengji.rl.value_afterstate import category_signed_level, signed_level_category


def _softmax(logits: np.ndarray) -> np.ndarray:
    arr = np.asarray(logits, dtype=np.float64)
    shifted = arr - np.max(arr)
    exps = np.exp(shifted)
    return exps / float(exps.sum())


def kl_divergence(p: Sequence[float] | np.ndarray, q: Sequence[float] | np.ndarray) -> float:
    """Exact KL(p || q) in nats."""
    pa = np.asarray(p, dtype=np.float64)
    qa = np.clip(np.asarray(q, dtype=np.float64), 1e-15, 1.0)
    mask = pa > 1e-15
    return float(np.sum(pa[mask] * (np.log(pa[mask]) - np.log(qa[mask]))))


def pikl_objective(
    pi: Sequence[float] | np.ndarray,
    q_values: Sequence[float] | np.ndarray,
    anchor_probs: Sequence[float] | np.ndarray,
    tau: float,
) -> float:
    """Exact piKL regularized objective ``E_pi[Q] - tau * KL(pi || anchor_probs)``."""
    pa = np.asarray(pi, dtype=np.float64)
    qa = np.asarray(q_values, dtype=np.float64)
    return float(np.dot(pa, qa)) - float(tau) * kl_divergence(pa, anchor_probs)


def pikl_policy(
    q_values: Sequence[float] | np.ndarray,
    anchor_logits: Sequence[float] | np.ndarray,
    *,
    tau: float = 0.25,
) -> np.ndarray:
    """Closed-form piKL optimal policy ``softmax(log_pi_anchor + Q / tau)``."""
    if not math.isfinite(tau) or tau <= 0.0:
        raise ValueError("tau must be finite and > 0")
    q = np.asarray(q_values, dtype=np.float64)
    anchor_log_pi = np.log(np.clip(_softmax(np.asarray(anchor_logits, dtype=np.float64)), 1e-15, 1.0))
    if q.shape != anchor_log_pi.shape or q.ndim != 1 or len(q) == 0:
        raise ValueError("q_values and anchor_logits must be matching non-empty 1D arrays")
    return _softmax(anchor_log_pi + q / float(tau))


def _signed_level(rnd, seat: int) -> float:
    banker_team = {int(rnd.banker), (int(rnd.banker) + 2) % 4}
    cat = signed_level_category(int(rnd.attacker_points), int(seat) not in banker_team)
    return float(category_signed_level(cat))


def evaluate_mixed_partner(
    make_candidate: Callable[[int], object],
    partner_pool: Mapping[str, Callable[[int], object]],
    make_opponent: Callable[[int], object],
    seeds: Sequence[int],
) -> dict:
    """Evaluate ``make_candidate`` paired with each partner in ``partner_pool``.

    For every ``(partner_name, seed)`` plays two seat-swapped rounds (candidate
    at seat 0 with partner at seat 2 vs candidate at seat 1 with partner at
    seat 3) on a shared deal/declare/bury preparation, reporting per-partner
    mean signed level, overall cross-partner mean, and worst-partner floor.
    """
    if not partner_pool:
        raise ValueError("partner_pool must be non-empty")
    per_partner: dict[str, dict] = {}
    for name, make_partner in partner_pool.items():
        deltas: list[float] = []
        for seed in seeds:
            base_game = Game(rng=random.Random(int(seed)))
            prep = [make_opponent(int(seed) * 10 + s) for s in range(4)]
            prepare_round(base_game, prep)

            pair_vals: list[float] = []
            for cand_seat in (0, 1):
                partner_seat = (cand_seat + 2) % 4
                policies = []
                for s in range(4):
                    bseed = int(seed) * 10 + s
                    if s == cand_seat:
                        policies.append(make_candidate(bseed))
                    elif s == partner_seat:
                        policies.append(make_partner(bseed))
                    else:
                        policies.append(make_opponent(bseed))
                game = copy.deepcopy(base_game)
                play_prepared_round(game, policies)
                pair_vals.append(_signed_level(game.round, cand_seat))
            deltas.append(0.5 * (pair_vals[0] + pair_vals[1]))
        arr = np.asarray(deltas, dtype=np.float64)
        mean = float(arr.mean()) if len(arr) else 0.0
        se = float(arr.std(ddof=1) / math.sqrt(len(arr))) if len(arr) >= 2 else math.inf
        per_partner[name] = {"deals": len(arr), "mean_level": mean, "se": se}

    means = [v["mean_level"] for v in per_partner.values()]
    return {
        "partners": per_partner,
        "mean_across_partners": float(np.mean(means)),
        "worst_partner_level": float(np.min(means)),
    }
