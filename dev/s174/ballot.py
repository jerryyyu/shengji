"""Bounded fourth-seat ballot evaluation for the S174 DEV probe.

The caller supplies the already sampled worlds and the value ballot.  The
fourth play is applied to each determinized root before the exact boundary is
checked; this permits a nine-card single ballot and a ten-card pair-or-wider
ballot while refusing a ten-card single that leaves nine cards in the child.
"""

from __future__ import annotations

import time

from shengji.train.pv_exact_follow import (
    ExactFollowRefusal,
    _StageDeadline,
    rerank_child_bound_follow,
    _world_scores_fresh_children,
)


_FULL_SECONDS = 120.0
_POINTS_SECONDS = 60.0


def _full_reference(rnd, seat, admitted, worlds, baseline_index, max_nodes,
                    root_attacker, deadline):
    """Run every world and every arm, returning None only on its time cap."""
    totals = [0.0] * len(admitted)
    completed = 0

    def guard():
        if time.process_time() > deadline:
            raise _StageDeadline

    try:
        for world in worlds:
            guard()
            row, _nodes = _world_scores_fresh_children(
                rnd, seat, admitted, world, 8, max_nodes, guard, root_attacker)
            for index, value in enumerate(row):
                totals[index] += value
            completed += 1
    except _StageDeadline:
        return None
    if completed != len(worlds):
        return None
    means = [value / completed for value in totals]
    winner = max(range(len(means)), key=lambda index: (means[index], -index))
    return baseline_index if means[winner] <= means[baseline_index] else winner


def _true_world_points(rnd, seat, admitted, max_nodes, deadline):
    """Return attacker-point values on the actual hidden-hand root."""
    def guard():
        if time.process_time() > deadline:
            raise TimeoutError("true-world point labels exceeded their CPU limit")

    points, _ = _world_scores_fresh_children(
        rnd, seat, admitted, (rnd.hands, rnd.buried), 8, max_nodes, guard,
        bool(rnd.is_attacker(seat)), points=True)
    return points


def evaluate(rnd, seat, admitted, worlds, *, baseline_index, value_means, max_nodes,
             hard_deadline=None):
    """Evaluate a fourth-seat ballot and return the S174 row fields.

    ``arm`` is the frozen anytime controller's retained-world choice.  ``full``
    is the all-world/all-arm compact reference, and is censored when its
    bounded wall of process CPU time expires.  The returned point values are
    always from the actual hidden hand, never an averaged sampled world.
    """
    started = time.process_time()
    root_attacker = bool(rnd.is_attacker(seat))
    class HardDeadline(Exception):
        pass

    def check_hard():
        if hard_deadline is not None and time.perf_counter() >= hard_deadline:
            raise HardDeadline

    try:
        anytime = rerank_child_bound_follow(rnd, seat, admitted, worlds, baseline_index=baseline_index,
                                           value_means=value_means, max_nodes=max_nodes, check_budget=check_hard)
        arm = anytime.winner
        completed, skipped = len(anytime.completed), len(anytime.skipped)
        abandoned = "soft_budget" if anytime.abandoned else None
    except HardDeadline:
        arm, completed, skipped, abandoned = baseline_index, None, None, "hard_budget"
    stage_seconds = time.process_time() - started
    full = _full_reference(
        rnd, seat, admitted, worlds, baseline_index, max_nodes, root_attacker,
        time.process_time() + _FULL_SECONDS)
    points = _true_world_points(rnd, seat, admitted, 2_000_000_000,
                                time.process_time() + _POINTS_SECONDS)
    return dict(
        arm=arm,
        full=full,
        full_censored=full is None,
        completed_worlds=completed,
        skipped_worlds=skipped,
        abandoned=abandoned,
        stage_seconds=stage_seconds,
        pi_attacker_points=points,
    )
