"""Bounded fourth-seat ballot evaluation for the S174 DEV probe.

The caller supplies the already sampled worlds and the value ballot.  The
fourth play is applied to each determinized root before the exact boundary is
checked; this permits a nine-card single ballot and a ten-card pair-or-wider
ballot while refusing a ten-card single that leaves nine cards in the child.
"""

from __future__ import annotations

import math
import time
from collections import Counter

from shengji.train.pv_exact_follow import (
    ExactFollowRefusal,
    _StageDeadline,
    _anytime_world_loop,
    _world_scores_fresh_children,
)


_FULL_SECONDS = 120.0
_POINTS_SECONDS = 60.0


def _validate(rnd, seat, admitted, worlds, baseline_index, value_means, max_nodes):
    if (getattr(rnd, "phase", None) != "play" or rnd.turn != seat
            or rnd.trick is None or len(rnd.trick.plays) != 3):
        raise ExactFollowRefusal("fourth-seat evaluation requires three prior plays")
    if len(worlds) != 64:
        raise ExactFollowRefusal("fourth-seat evaluation requires 64 sampled worlds")
    if len(admitted) < 2:
        raise ExactFollowRefusal("fourth-seat evaluation requires at least two actions")
    if not 0 <= baseline_index < len(admitted):
        raise ExactFollowRefusal("baseline index is outside the ballot")
    if len(value_means) != len(admitted) \
            or not all(math.isfinite(float(value)) for value in value_means):
        raise ExactFollowRefusal("value means do not match the ballot")
    if isinstance(max_nodes, bool) or not isinstance(max_nodes, int) or max_nodes < 1:
        raise ExactFollowRefusal("max_nodes must be a positive integer")
    hand_size = len(rnd.hands[seat])
    if hand_size not in (9, 10):
        raise ExactFollowRefusal("fourth-seat evaluation expects a nine- or ten-card hand")
    if any(hand_size - len(action) > 8 for action in admitted):
        raise ExactFollowRefusal("a candidate child exceeds the eight-card boundary")
    for world in worlds:
        try:
            hands, buried = world
        except (TypeError, ValueError) as exc:
            raise ExactFollowRefusal("malformed sampled world") from exc
        if (len(hands) != 4 or len(buried) != len(rnd.buried)
                or [len(hand) for hand in hands] != [len(hand) for hand in rnd.hands]
                or Counter(hands[seat]) != Counter(rnd.hands[seat])):
            raise ExactFollowRefusal("sampled world changes the public root")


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
    _validate(rnd, seat, admitted, worlds, baseline_index, value_means, max_nodes)
    started = time.process_time()
    root_attacker = bool(rnd.is_attacker(seat))
    class HardDeadline(Exception):
        pass

    def check_hard():
        if hard_deadline is not None and time.perf_counter() >= hard_deadline:
            raise HardDeadline

    def score_world(world, guard, retained):
        return _world_scores_fresh_children(
            rnd, seat, [admitted[index] for index in retained], world, 8,
            max_nodes, guard, root_attacker)

    try:
        anytime = _anytime_world_loop(
            worlds, tuple(range(len(admitted))), baseline_index=baseline_index,
            value_means=value_means, score_world=score_world, check_budget=check_hard,
            drop_count=len(admitted) // 5)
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
