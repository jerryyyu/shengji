"""Paired-Ensemble Sequential Halving (Gumbel-PUCT) and info-set depth-2 lookahead.

This module implements three coupled building blocks under ``dev/``:

1. **Paired-Ensemble Sequential Halving (CRN-Gumbel):**
   Every active candidate in stage *r* is evaluated on the exact same slice of
   sampled worlds, cancelling shared deal/world variance between competing arms.
   At ``gumbel_scale == 0.0`` (serving mode) this is deterministic paired
   successive halving with an optional small prior tie-stabilizer; at
   ``gumbel_scale > 0.0`` it adds Gumbel-Top-k exploration and Gumbel MuZero
   ``sigma`` ranking.

2. **Information-Set Depth-2 Lookahead (finite-sample):**
   Surviving finalists are rolled through trick *t* and trick *t+1* on the
   paired world ensemble using private-view own-sample policy actions for other
   seats. Worlds are partitioned by the public trick-*t* outcome (and, when root
   follows in trick *t+1*, by the public prefix of trick *t+1*). To avoid
   sparse-sample upward bias (max-of-noisy-means on singleton groups), groups
   smaller than ``min_group_size`` skip depth-2 branching (returning zero depth
   delta), and groups meeting ``min_group_size`` optionally use 2-fold held-out
   cross-fitting to pick and score the shared root action on disjoint halves.

3. **Gumbel Completed-Q Policy Improvement Targets:**
   Unvisited or early-pruned arms receive calibrated completed Q-values anchored
   to the surviving ensemble via the Gumbel MuZero ``v_mix`` estimator, and the
   resulting ``softmax(logits + sigma(completed_q))`` target satisfies monotonic
   policy improvement over the full root ballot.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Callable, Sequence

import numpy as np

from shengji.ai.cwv_policy import afterstate, child_position
from shengji.engine.round import Round


@dataclass(frozen=True)
class GumbelPUCTConfig:
    """Configuration for Paired-Ensemble Sequential Halving and Depth-2."""

    #: Wider root ballot size admitted before sequential halving.
    initial_k: int = 16
    #: Incremental paired worlds scored per halving stage (sum <= total worlds).
    world_stages: tuple[int, ...] = (16, 16, 32)
    #: Active arm count kept after each stage (same length as ``world_stages``).
    keep_counts: tuple[int, ...] = (8, 4, 2)
    #: Run info-set depth-2 lookahead on the final surviving arms.
    depth2_enabled: bool = True
    #: Paired worlds used for info-set depth-2 lookahead (capped by available worlds).
    depth2_worlds: int = 32
    #: Maximum shared root candidates considered inside each depth-2 info-set.
    depth2_root_k: int = 4
    #: Number of own-view sampled worlds used to encode each actor's private policy in depth-2.
    depth2_view_worlds: int = 4
    #: Minimum sampled worlds in a public info-set required before branching in depth-2.
    #: Smaller groups skip depth-2 branching (delta = 0) to prevent singleton upward bias.
    depth2_min_group_size: int = 8
    #: When True, select the shared action on one half of each info-set and score on the other.
    depth2_heldout_split: bool = True
    #: Also enforce a shared info-set decision when root follows in trick t+1.
    depth2_follow_infoset: bool = True
    #: When True, unexpected depth-2 exceptions propagate instead of silently falling back.
    fail_closed: bool = True
    #: Scale of root Gumbel(0, 1) noise: 0.0 for deterministic serving, 1.0 for self-play.
    gumbel_scale: float = 0.0
    #: Gumbel MuZero sigma transform visit constant.
    c_visit: float = 50.0
    #: Gumbel MuZero sigma transform value scale.
    c_scale: float = 0.1
    #: Paired z-gate threshold for depth-2 overrides (1.0 default; 0.0 disables).
    zmin: float = 1.0
    #: Weight of root policy log-prior during deterministic halving tie-stabilization.
    prior_weight: float = 0.05
    #: Deterministic RNG seed for Gumbel exploration when ``gumbel_scale > 0``.
    seed: int = 0
    #: Maximum fraction of serving play budget allowed before starting depth-2.
    depth2_budget_fraction: float = 0.5
    #: Fraction of serving play budget at which depth-2 abandons itself cleanly.
    depth2_stop_fraction: float = 0.85

    def __post_init__(self) -> None:
        if self.initial_k < 1:
            raise ValueError("initial_k must be >= 1")
        if not self.world_stages or len(self.world_stages) != len(self.keep_counts):
            raise ValueError("world_stages and keep_counts must be non-empty and equal length")
        if any(w < 1 for w in self.world_stages):
            raise ValueError("every world stage must score at least 1 world")
        if any(k < 1 for k in self.keep_counts):
            raise ValueError("every keep count must be >= 1")
        if list(self.keep_counts) != sorted(self.keep_counts, reverse=True):
            raise ValueError("keep_counts must be non-increasing")
        if (
            self.depth2_worlds < 1
            or self.depth2_root_k < 1
            or self.depth2_view_worlds < 1
            or self.depth2_min_group_size < 1
        ):
            raise ValueError(
                "depth2_worlds, depth2_root_k, depth2_view_worlds and depth2_min_group_size must be >= 1"
            )
        if not math.isfinite(self.gumbel_scale) or self.gumbel_scale < 0:
            raise ValueError("gumbel_scale must be finite and >= 0")
        if not math.isfinite(self.c_visit) or self.c_visit < 0:
            raise ValueError("c_visit must be finite and >= 0")
        if not math.isfinite(self.c_scale) or self.c_scale <= 0:
            raise ValueError("c_scale must be finite and > 0")
        if not math.isfinite(self.zmin) or self.zmin < 0:
            raise ValueError("zmin must be finite and >= 0")
        if not math.isfinite(self.prior_weight) or self.prior_weight < 0:
            raise ValueError("prior_weight must be finite and >= 0")
        if not (0 < self.depth2_budget_fraction <= self.depth2_stop_fraction <= 1.0):
            raise ValueError("depth2 budget fractions must satisfy 0 < start <= stop <= 1")


def _softmax(logits: np.ndarray) -> np.ndarray:
    arr = np.asarray(logits, dtype=np.float64)
    shifted = arr - np.max(arr)
    exps = np.exp(shifted)
    total = float(exps.sum())
    if total <= 0 or not math.isfinite(total):
        return np.full(arr.shape, 1.0 / len(arr), dtype=np.float64)
    return exps / total


def gumbel_top_k_order(
    logits: Sequence[float] | np.ndarray,
    k: int,
    *,
    gumbel_scale: float = 0.0,
    rng: np.random.Generator | None = None,
) -> tuple[list[int], np.ndarray]:
    """Select top-``k`` arm indices by ``g(a) + log_pi(a)`` (Gumbel-Top-k trick).

    With ``gumbel_scale == 0.0``, ``g`` is identically zero and selection is the
    deterministic top-``k`` by ``log_pi`` (ties broken by index order).
    """
    arr = np.asarray(logits, dtype=np.float64)
    if arr.ndim != 1 or len(arr) == 0:
        raise ValueError("logits must be a non-empty 1D array")
    log_pi = np.log(np.clip(_softmax(arr), 1e-12, 1.0))
    if gumbel_scale > 0.0:
        gen = rng if rng is not None else np.random.default_rng()
        u = gen.uniform(1e-12, 1.0 - 1e-12, size=len(arr))
        gumbels = -np.log(-np.log(u)) * float(gumbel_scale)
    else:
        gumbels = np.zeros(len(arr), dtype=np.float64)
    keys = gumbels + log_pi
    count = min(int(k), len(arr))
    order = sorted(range(len(arr)), key=lambda i: (-float(keys[i]), i))[:count]
    return order, gumbels


def sigma_transform(
    q_values: Sequence[float] | np.ndarray,
    visits: Sequence[int] | np.ndarray,
    *,
    c_visit: float = 50.0,
    c_scale: float = 0.1,
) -> np.ndarray:
    """Monotonic Gumbel MuZero value transform ``sigma(q)``.

    Uses ``(c_visit + max_b N(b)) * c_scale * q_norm`` where ``q_norm`` centers
    and rescales ``q_values`` to keep step sizes invariant to absolute level
    offset while preserving strict monotonicity.
    """
    q = np.asarray(q_values, dtype=np.float64)
    n = np.asarray(visits, dtype=np.float64)
    max_n = float(n.max()) if len(n) else 0.0
    q_min = float(np.min(q))
    q_max = float(np.max(q))
    span = q_max - q_min
    if span > 1e-12:
        q_scaled = (q - q_min) / span
    else:
        q_scaled = np.zeros_like(q)
    return (float(c_visit) + max_n) * float(c_scale) * q_scaled


def completed_q_values(
    q_values: Sequence[float] | np.ndarray,
    visits: Sequence[int] | np.ndarray,
    logits: Sequence[float] | np.ndarray,
    *,
    v_pi: float | None = None,
) -> tuple[np.ndarray, float]:
    """Compute Gumbel MuZero completed Q-values and ``v_mix``.

    Visited arms (``visits[a] > 0``) retain ``q_values[a]``; unvisited arms
    receive ``v_mix``, an importance-weighted blend of the root value estimate
    ``v_pi`` and the policy-weighted average of visited Q-values.
    """
    q = np.asarray(q_values, dtype=np.float64)
    n = np.asarray(visits, dtype=np.float64)
    pi = _softmax(np.asarray(logits, dtype=np.float64))
    visited = n > 0
    total_n = float(n.sum())
    if not np.any(visited):
        base = 0.0 if v_pi is None else float(v_pi)
        return np.full_like(q, base, dtype=np.float64), base
    pi_visited = float(pi[visited].sum())
    if pi_visited > 1e-12:
        q_bar = float(np.sum(pi[visited] * q[visited]) / pi_visited)
    else:
        q_bar = float(np.mean(q[visited]))
    root_v = q_bar if v_pi is None else float(v_pi)
    v_mix = (root_v + total_n * q_bar) / (1.0 + total_n)
    out = np.where(visited, q, v_mix)
    return out, float(v_mix)


def improved_policy_target(
    logits: Sequence[float] | np.ndarray,
    q_values: Sequence[float] | np.ndarray,
    visits: Sequence[int] | np.ndarray,
    *,
    c_visit: float = 50.0,
    c_scale: float = 0.1,
    v_pi: float | None = None,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Return ``(pi_target, completed_q, v_mix)`` over the root ballot.

    ``pi_target = softmax(log_pi + sigma(completed_q))`` guarantees monotonic
    policy improvement over the prior whenever ``completed_q`` matches true Q.
    """
    arr = np.asarray(logits, dtype=np.float64)
    log_pi = np.log(np.clip(_softmax(arr), 1e-12, 1.0))
    comp_q, v_mix = completed_q_values(q_values, visits, arr, v_pi=v_pi)
    sig = sigma_transform(comp_q, visits, c_visit=c_visit, c_scale=c_scale)
    target = _softmax(log_pi + sig)
    return target, comp_q, v_mix


@dataclass
class PairedHalvingResult:
    """Outcome and diagnostics of paired-ensemble sequential halving."""

    finalists: list[int]
    selected_index: int
    visits: np.ndarray
    raw_means: np.ndarray
    calibrated_q: np.ndarray
    completed_q: np.ndarray
    improved_policy: np.ndarray
    v_mix: float
    v0_matrix: np.ndarray
    stage_history: list[dict]
    total_evaluations: int
    worlds_used: int


def paired_sequential_halving(
    actions: Sequence,
    logits: Sequence[float] | np.ndarray,
    worlds: Sequence,
    score_fn: Callable[[Sequence, Sequence], np.ndarray],
    config: GumbelPUCTConfig,
    *,
    rng: np.random.Generator | None = None,
    check_budget: Callable[[], None] | None = None,
) -> PairedHalvingResult:
    """Run paired-ensemble sequential halving over ``actions`` and ``worlds``.

    ``score_fn(subset_actions, world_slice)`` returns a finite 2D array of shape
    ``(len(world_slice), len(subset_actions))`` with root-team leaf values.
    Every arm active in a stage is scored on the exact same worlds, so arm
    differences inside every halving cut have zero unpaired deal variance.
    """
    n_actions = len(actions)
    n_worlds = len(worlds)
    if n_actions == 0 or n_worlds == 0:
        raise ValueError("actions and worlds must be non-empty")

    arr_logits = np.asarray(logits, dtype=np.float64)
    if arr_logits.shape != (n_actions,):
        raise ValueError("logits length must match actions length")

    log_pi = np.log(np.clip(_softmax(arr_logits), 1e-12, 1.0))
    gen = rng if rng is not None else np.random.default_rng(config.seed)
    active, gumbels = gumbel_top_k_order(
        arr_logits,
        min(config.initial_k, n_actions),
        gumbel_scale=config.gumbel_scale,
        rng=gen,
    )

    v0_matrix = np.full((n_worlds, n_actions), np.nan, dtype=np.float64)
    visits = np.zeros(n_actions, dtype=np.int64)
    sums = np.zeros(n_actions, dtype=np.float64)
    stage_history: list[dict] = []
    world_cursor = 0
    total_evals = 0

    for stage_idx, (w_inc, keep_k) in enumerate(zip(config.world_stages, config.keep_counts)):
        if world_cursor >= n_worlds or not active:
            break
        if check_budget is not None:
            check_budget()
        w_end = min(n_worlds, world_cursor + int(w_inc))
        world_slice = worlds[world_cursor:w_end]
        subset_actions = [actions[i] for i in active]
        scores = np.asarray(score_fn(subset_actions, world_slice), dtype=np.float64)
        if scores.shape != (len(world_slice), len(active)) or not np.isfinite(scores).all():
            raise ValueError(
                f"score_fn returned shape {scores.shape}; expected {(len(world_slice), len(active))}"
            )
        for col, arm in enumerate(active):
            v0_matrix[world_cursor:w_end, arm] = scores[:, col]
            sums[arm] += float(scores[:, col].sum())
            visits[arm] += len(world_slice)
        total_evals += len(world_slice) * len(active)
        world_cursor = w_end

        active_means = np.array([sums[i] / visits[i] for i in active], dtype=np.float64)
        active_visits = np.array([visits[i] for i in active], dtype=np.int64)
        if config.gumbel_scale > 0.0:
            sig = sigma_transform(
                active_means, active_visits, c_visit=config.c_visit, c_scale=config.c_scale
            )
            rank_scores = np.array(
                [gumbels[arm] + log_pi[arm] + sig[pos] for pos, arm in enumerate(active)],
                dtype=np.float64,
            )
        else:
            if config.prior_weight > 0.0:
                p_span = float(np.ptp(log_pi[active]))
                p_norm = (
                    (log_pi[active] - log_pi[active].min()) / p_span
                    if p_span > 1e-12
                    else np.zeros(len(active), dtype=np.float64)
                )
                rank_scores = active_means + config.prior_weight * 0.01 * p_norm
            else:
                rank_scores = active_means

        order = sorted(range(len(active)), key=lambda p: (-float(rank_scores[p]), active[p]))
        next_count = min(int(keep_k), len(active))
        next_active = [active[p] for p in order[:next_count]]
        stage_history.append({
            "stage": stage_idx,
            "worlds_cumulative": int(world_cursor),
            "evaluated_arms": list(active),
            "kept_arms": list(next_active),
            "means": {int(active[p]): float(active_means[p]) for p in range(len(active))},
        })
        active = next_active
        if len(active) <= 1:
            break

    raw_means = np.where(visits > 0, sums / np.maximum(visits, 1), np.nan)
    finalists = list(active)

    calibrated_q = raw_means.copy()
    if finalists and world_cursor > 0:
        final_ref = np.nanmean(v0_matrix[:world_cursor, finalists], axis=1)
        final_ref_mean = float(final_ref.mean())
        for arm in range(n_actions):
            n_arm = int(visits[arm])
            if 0 < n_arm < world_cursor:
                prefix_ref = float(final_ref[:n_arm].mean())
                calibrated_q[arm] = float(raw_means[arm]) - prefix_ref + final_ref_mean

    q_input = np.where(visits > 0, calibrated_q, 0.0)
    pi_target, comp_q, v_mix = improved_policy_target(
        arr_logits,
        q_input,
        visits,
        c_visit=config.c_visit,
        c_scale=config.c_scale,
    )
    selected = finalists[0] if finalists else int(np.argmax(comp_q))
    return PairedHalvingResult(
        finalists=finalists,
        selected_index=int(selected),
        visits=visits,
        raw_means=raw_means,
        calibrated_q=calibrated_q,
        completed_q=comp_q,
        improved_policy=pi_target,
        v_mix=v_mix,
        v0_matrix=v0_matrix,
        stage_history=stage_history,
        total_evaluations=int(total_evals),
        worlds_used=int(world_cursor),
    )


def public_trick_key(clone: Round) -> tuple:
    """Canonical key for the publicly observed outcome of the last completed trick."""
    if clone.phase != "play" or not clone.history:
        return ("terminal", clone.phase)
    last = clone.history[-1]
    plays = tuple((int(p.seat), tuple(sorted(p.cards))) for p in last.plays)
    return (int(len(clone.history)), int(last.leader), int(last.winner), plays)


def public_prefix_key(clone: Round) -> tuple:
    """Canonical key for the publicly observed plays so far in the current trick."""
    trick_key = public_trick_key(clone)
    if clone.phase != "play" or clone.trick is None:
        return (trick_key, ())
    prefix = tuple((int(p.seat), tuple(sorted(p.cards))) for p in clone.trick.plays)
    return (trick_key, prefix)


@dataclass
class Depth2Result:
    """Paired finite-sample info-set depth-2 lookahead outcome across finalists."""

    deep_values: np.ndarray
    depth_deltas: np.ndarray
    q_final: np.ndarray
    infoset_groups: int
    infoset_shared_decisions: int
    infoset_skipped_sparse_groups: int
    infoset_max_group_size: int
    depth2_evaluations: int


def infoset_depth2_lookahead(
    rnd: Round,
    root_seat: int,
    finalist_actions: Sequence[Sequence[str]],
    worlds: Sequence,
    v0_finalists: np.ndarray,
    *,
    policy_action_fn: Callable[[Sequence[Round]], Sequence[Sequence[str]]],
    root_candidates_fn: Callable[[Round, int, int], Sequence[Sequence[str]]],
    value_fn: Callable[[Sequence[Round], int], np.ndarray],
    full_v0_means: np.ndarray | None = None,
    max_root_k: int = 4,
    min_group_size: int = 1,
    heldout_split: bool = False,
    follow_infoset: bool = True,
    check_budget: Callable[[], None] | None = None,
    eval_counter: list[int] | None = None,
) -> Depth2Result:
    """Evaluate ``finalist_actions`` with finite-sample info-set depth-2 lookahead.

    Groups with fewer than ``min_group_size`` sampled worlds skip depth-2
    branching and keep ``deep = v0`` (zero depth delta) so sparse singleton
    groups cannot inject max-of-noisy-means upward bias. When ``heldout_split``
    is True and a group has at least 2 worlds, candidate selection is 2-fold
    cross-fitted across disjoint halves of the group so the reported group
    values are unbiased out of sample.

    When ``eval_counter`` (a single-element list ``[0]``) is supplied, it is
    incremented immediately after every ``value_fn`` call so attempted work is
    accounted for even if a subsequent budget check interrupts execution.
    """
    n_worlds = len(worlds)
    n_arms = len(finalist_actions)
    v0 = np.asarray(v0_finalists, dtype=np.float64)
    if v0.shape != (n_worlds, n_arms):
        raise ValueError(f"v0_finalists shape {v0.shape} != {(n_worlds, n_arms)}")
    if min_group_size < 1:
        raise ValueError("min_group_size must be >= 1")

    t_after_first = len(rnd.history) + 1
    t_after_second = len(rnd.history) + 2
    deep = np.empty((n_worlds, n_arms), dtype=np.float64)
    total_groups = 0
    shared_decisions = 0
    skipped_sparse_groups = 0
    max_group_size = 0
    eval_count = 0

    def _finish_trick_with_policy(clones: list[Round], target_history: int) -> None:
        active = [c for c in clones if c.phase == "play" and len(c.history) < target_history]
        while active:
            if check_budget is not None:
                check_budget()
            chosen = policy_action_fn(active)
            for c, act in zip(active, chosen):
                c.play(c.turn, list(act))
            active = [c for c in active if c.phase == "play" and len(c.history) < target_history]

    def _advance_to_root_or_end(clones: list[Round], target_history: int) -> None:
        active = [
            c for c in clones
            if c.phase == "play" and len(c.history) < target_history and c.turn != root_seat
        ]
        while active:
            if check_budget is not None:
                check_budget()
            chosen = policy_action_fn(active)
            for c, act in zip(active, chosen):
                c.play(c.turn, list(act))
            active = [
                c for c in active
                if c.phase == "play" and len(c.history) < target_history and c.turn != root_seat
            ]

    def _eval_batch(clones: list[Round]) -> np.ndarray:
        nonlocal eval_count
        if not clones:
            return np.empty(0, dtype=np.float64)
        if check_budget is not None:
            check_budget()
        scores = np.asarray(value_fn(clones, root_seat), dtype=np.float64)
        eval_count += len(clones)
        if eval_counter is not None:
            eval_counter[0] += len(clones)
        if scores.shape != (len(clones),) or not np.isfinite(scores).all():
            raise ValueError("value_fn must return one finite root-team score per clone")
        return scores

    def _solve_root_infoset(group_clones: list[Round], group_v0: np.ndarray) -> np.ndarray:
        """Choose ONE shared action for ``root_seat`` across ``group_clones``."""
        nonlocal shared_decisions, skipped_sparse_groups
        n_g = len(group_clones)
        if n_g < min_group_size:
            skipped_sparse_groups += 1
            return group_v0.copy()
        rep = group_clones[0]
        cands = [list(a) for a in root_candidates_fn(rep, root_seat, max_root_k)]
        if not cands:
            raise ValueError("root_candidates_fn returned no legal candidates")
        if len(cands) == 1:
            children = [child_position(c, root_seat, cands[0]) for c in group_clones]
            _finish_trick_with_policy(children, t_after_second)
            return _eval_batch(children)
        shared_decisions += 1
        all_children: list[Round] = []
        for cand in cands:
            for c in group_clones:
                all_children.append(child_position(c, root_seat, cand))
        _finish_trick_with_policy(all_children, t_after_second)
        scores = _eval_batch(all_children).reshape(len(cands), n_g)
        if heldout_split and n_g >= 2:
            mid = n_g // 2
            pick_a = int(np.argmax(scores[:, :mid].mean(axis=1)))
            pick_b = int(np.argmax(scores[:, mid:].mean(axis=1)))
            out = np.empty(n_g, dtype=np.float64)
            out[:mid] = scores[pick_b, :mid]
            out[mid:] = scores[pick_a, mid:]
            return out
        best_cand = int(np.argmax(scores.mean(axis=1)))
        return scores[best_cand]

    for arm_col, action in enumerate(finalist_actions):
        if check_budget is not None:
            check_budget()
        clones = [
            afterstate(rnd, root_seat, hands, buried, list(action), finish_trick=False)
            for hands, buried in worlds
        ]
        _finish_trick_with_policy(clones, t_after_first)

        terminal_indices: list[int] = []
        terminal_clones: list[Round] = []
        groups: dict[tuple, list[int]] = {}
        for w_idx, clone in enumerate(clones):
            if clone.phase != "play":
                terminal_indices.append(w_idx)
                terminal_clones.append(clone)
            else:
                groups.setdefault(public_trick_key(clone), []).append(w_idx)

        if terminal_clones:
            term_vals = _eval_batch(terminal_clones)
            for w_idx, val in zip(terminal_indices, term_vals):
                deep[w_idx, arm_col] = float(val)

        for w_indices in groups.values():
            total_groups += 1
            if len(w_indices) > max_group_size:
                max_group_size = len(w_indices)
            group_clones = [clones[w_idx] for w_idx in w_indices]
            group_v0 = np.array([v0[w_idx, arm_col] for w_idx in w_indices], dtype=np.float64)
            leader = group_clones[0].turn
            if leader == root_seat:
                vals = _solve_root_infoset(group_clones, group_v0)
                for w_idx, val in zip(w_indices, vals):
                    deep[w_idx, arm_col] = float(val)
            else:
                if follow_infoset:
                    if len(w_indices) < min_group_size:
                        skipped_sparse_groups += 1
                        for w_idx, val in zip(w_indices, group_v0):
                            deep[w_idx, arm_col] = float(val)
                        continue
                    _advance_to_root_or_end(group_clones, t_after_second)
                    done_pos: list[int] = []
                    done_clones: list[Round] = []
                    sub_groups: dict[tuple, list[int]] = {}
                    for local_pos, clone in enumerate(group_clones):
                        if clone.phase != "play" or len(clone.history) >= t_after_second:
                            done_pos.append(local_pos)
                            done_clones.append(clone)
                        else:
                            sub_groups.setdefault(public_prefix_key(clone), []).append(local_pos)
                    if done_clones:
                        d_vals = _eval_batch(done_clones)
                        for local_pos, val in zip(done_pos, d_vals):
                            deep[w_indices[local_pos], arm_col] = float(val)
                    for sub_positions in sub_groups.values():
                        sub_clones = [group_clones[p] for p in sub_positions]
                        sub_v0 = np.array(
                            [v0[w_indices[p], arm_col] for p in sub_positions], dtype=np.float64
                        )
                        s_vals = _solve_root_infoset(sub_clones, sub_v0)
                        for local_pos, val in zip(sub_positions, s_vals):
                            deep[w_indices[local_pos], arm_col] = float(val)
                else:
                    _finish_trick_with_policy(group_clones, t_after_second)
                    vals = _eval_batch(group_clones)
                    for w_idx, val in zip(w_indices, vals):
                        deep[w_idx, arm_col] = float(val)

    deltas = deep - v0
    baseline = (
        np.asarray(full_v0_means, dtype=np.float64)
        if full_v0_means is not None
        else v0.mean(axis=0)
    )
    if baseline.shape != (n_arms,):
        raise ValueError(f"full_v0_means shape {baseline.shape} != {(n_arms,)}")
    q_final = baseline + deltas.mean(axis=0)
    return Depth2Result(
        deep_values=deep,
        depth_deltas=deltas,
        q_final=q_final,
        infoset_groups=int(total_groups),
        infoset_shared_decisions=int(shared_decisions),
        infoset_skipped_sparse_groups=int(skipped_sparse_groups),
        infoset_max_group_size=int(max_group_size),
        depth2_evaluations=int(eval_count),
    )
