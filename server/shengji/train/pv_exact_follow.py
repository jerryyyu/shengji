"""Bounded DEV exact reranking for policy-value follow roots.

The stage is deliberately independent of the serving factory.  It consumes the
already sampled worlds and admitted ballot, applies each submitted follow
through the real engine, and solves the remaining game exactly.  A stage is
published only after every candidate in every world completed.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from collections import Counter

from ..ai.endgame import ExactEndgameRefusal, ExactWorldSession
from ..ai.endgame_compact import CompactWorldSession
from ..rl.value_afterstate import category_signed_level, signed_level_category
from .cwv_prior_admission import root_clone


#: ``reference``: ``ExactWorldSession`` (full minimax); ``compact-level``: the
#: compiled level-mode ``CompactWorldSession`` (alpha-beta, values resolved to
#: the signed-level steps, which is all the scores use, so the scores are equal)
SOLVERS = ("reference", "compact-level")
EIGHT_MIN_COMPLETED_WORLDS = 12


class ExactFollowRefusal(RuntimeError):
    """The root or one of its worlds is outside the exact follow boundary."""


@dataclass
class ExactFollowProgress:
    """Solver work only. A world counts once every admitted action has a score."""
    completed_worlds: int = 0


@dataclass(frozen=True)
class ExactFollowResult:
    winner: int
    scores: tuple[float, ...]
    worlds: int
    nodes: int


def rerank_follow(rnd, seat: int, admitted, worlds, *, baseline_index: int = 0,
                  max_hand_cards: int = 4, max_nodes: int = 250_000,
                  check_budget=None, solver: str = "reference",
                  progress: ExactFollowProgress | None = None) -> ExactFollowResult:
    """Return a complete exact reranking, or raise without a partial result.

    Scores are the value head's signed-level category utility from the acting
    seat's team's perspective; conversion is performed separately per world.
    """
    if getattr(rnd, "phase", None) != "play" or rnd.trick is None \
            or not rnd.trick.plays:
        raise ExactFollowRefusal("exact follow requires a follow root")
    if rnd.turn != seat:
        raise ExactFollowRefusal("exact follow root is not the acting seat")
    if not admitted or not worlds:
        raise ExactFollowRefusal("exact follow requires a non-empty ballot")
    if any(len(hand) > max_hand_cards for hand in rnd.hands):
        raise ExactFollowRefusal("a world exceeds the exact hand-card boundary")
    if solver not in SOLVERS:
        raise ExactFollowRefusal(f"unknown exact follow solver {solver!r}")
    if not 0 <= baseline_index < len(admitted):
        raise ExactFollowRefusal("baseline index is outside the ballot")
    scores = [0.0] * len(admitted)
    nodes = 0
    root_attacker = bool(rnd.is_attacker(seat))
    for world in worlds:
        row, solved = _world_scores(
            rnd, seat, admitted, world, max_hand_cards, max_nodes,
            check_budget, solver, root_attacker)
        for index, value in enumerate(row):
            scores[index] += value
        nodes += solved
        if progress is not None:
            progress.completed_worlds += 1
    means = tuple(score / len(worlds) for score in scores)
    baseline = means[baseline_index]
    winner = max(range(len(means)), key=lambda i: (means[i], -i))
    if means[winner] <= baseline:
        winner = baseline_index
    return ExactFollowResult(winner=winner, scores=means, worlds=len(worlds), nodes=nodes)


@dataclass(frozen=True)
class AnytimeFollowResult:
    winner: int
    retained: tuple[int, ...]
    completed: tuple[int, ...]
    skipped: tuple[int, ...]
    abandoned: bool
    scores: tuple[float, ...]
    nodes: int


class _StageDeadline(Exception):
    pass


class _WorldDeadline(Exception):
    pass


def _anytime_world_loop(worlds, retained, *, baseline_index, value_means,
                        score_world, check_budget=None,
                        clock=None, drop_count=None):
    """Average only completely priced worlds, retaining the baseline on ties."""
    clock = time.process_time if clock is None else clock
    stage_deadline = clock() + 1.95
    world_seconds = 0.25

    def world_guard():
        if check_budget is not None:
            check_budget()
        now = clock()
        if now > stage_deadline:
            raise _StageDeadline
        if now > world_start + world_seconds:
            raise _WorldDeadline

    by_value = sorted((i for i in range(len(value_means)) if i != baseline_index),
                      key=lambda i: (value_means[i], -i))
    if drop_count is None:
        drop_count = round(0.2 * len(retained))
    dropped = set(by_value[:drop_count])
    kept = tuple(i for i in retained if i not in dropped)
    totals = dict.fromkeys(kept, 0.0)
    completed, skipped = [], []
    nodes = 0
    for w, world in enumerate(worlds):
        world_start = clock()
        try:
            row, solved_nodes = score_world(world, world_guard, kept)
            world_guard()
        except _WorldDeadline:
            skipped.append(w)
            continue
        except _StageDeadline:
            break
        for index, value in zip(kept, row, strict=True):
            totals[index] += value
        nodes += solved_nodes
        completed.append(w)
    abandoned = len(completed) < EIGHT_MIN_COMPLETED_WORLDS
    best = max(kept, key=totals.__getitem__)
    winner = baseline_index if abandoned or totals[best] <= totals[baseline_index] else best
    if check_budget is not None:
        check_budget()
    scores = () if abandoned else tuple(totals[i] / len(completed) for i in kept)
    return AnytimeFollowResult(winner, kept, tuple(completed), tuple(skipped), abandoned,
                               scores, nodes)


def rerank_eight_card_follow(rnd, seat, admitted, worlds, *, baseline_index,
                            value_means, max_nodes, check_budget=None, clock=None,
                            independent_prefix=None):
    """Rerank a finalized 64-world ballot under a CPU-time stage cap.

    The optional independent prefix excludes worlds copied by valid fill.
    When that prefix falls below the evidence floor, skip exact pricing.
    """
    if (rnd.phase != "play" or rnd.turn != seat or not rnd.trick or not rnd.trick.plays
            or max(map(len, rnd.hands)) != 8 or len(worlds) != 64 or len(admitted) < 2
            or not 0 <= baseline_index < len(admitted) or len(value_means) != len(admitted)
            or not all(math.isfinite(x) for x in value_means)):
        raise ExactFollowRefusal("expected an eight-card follow with a finalized 64-world ballot")
    if independent_prefix is not None:
        if type(independent_prefix) is not int or not 1 <= independent_prefix <= len(worlds):
            raise ExactFollowRefusal("independent evidence prefix is outside the ballot")
        worlds = (worlds[:independent_prefix]
                  if independent_prefix >= EIGHT_MIN_COMPLETED_WORLDS else ())

    attacker = bool(rnd.is_attacker(seat))

    def score_world(world, guard, retained):
        actions = [admitted[i] for i in retained]
        return _world_scores(rnd, seat, actions, world, 8, max_nodes, guard,
                             "compact-level", attacker)

    return _anytime_world_loop(
        worlds, tuple(range(len(admitted))), baseline_index=baseline_index,
        value_means=value_means, score_world=score_world, check_budget=check_budget,
        clock=clock)


def _world_scores(rnd, seat, admitted, world, max_hand_cards, max_nodes,
                  check_budget, solver, root_attacker):
    """Score every admitted play in one world, reusing equivalent children."""
    scores = [0.0] * len(admitted)
    nodes = 0
    if check_budget is not None:
        check_budget()
    hands, buried = world
    if len(hands) != 4 or len(buried) != len(rnd.buried) \
            or [len(hand) for hand in hands] != [len(hand) for hand in rnd.hands]:
        raise ExactFollowRefusal("sampled world changes public hand or kitty sizes")
    if Counter(hands[seat]) != Counter(rnd.hands[seat]):
        raise ExactFollowRefusal("sampled world changes the acting hand")
    if any(len(hand) > max_hand_cards for hand in hands):
        raise ExactFollowRefusal("a sampled world exceeds the exact hand-card boundary")
    world_root = root_clone(rnd, hands, buried)
    if solver == "reference":
        session = ExactWorldSession(world_root, max_hand_cards=max_hand_cards,
                                    max_nodes=max_nodes, check_budget=check_budget)
    else:
        session = CompactWorldSession(world_root, max_hand_cards=max_hand_cards,
                                      max_nodes=max_nodes, check_budget=check_budget,
                                      alpha_beta=True, level=True)
    keys = {}
    for index, action in enumerate(admitted):
        if check_budget is not None:
            check_budget()
        # Validate every submitted action through the real engine before key
        # reuse, so a malformed action cannot inherit a valid candidate's score.
        child = root_clone(rnd, hands, buried)
        child._trusted_rollout = False
        try:
            child.play(seat, list(action))
            if child.phase == "round_end":
                points = child.attacker_points
                signed = category_signed_level(
                    signed_level_category(points, root_attacker))
                scores[index] = float(signed)
                continue
            if solver != "reference":
                key = session.play_key(world_root, action)
                if key is not None and key in keys:
                    scores[index] = scores[keys[key]]
                    continue
                if key is not None:
                    keys[key] = index
            if solver == "reference":
                result = session.solve(child)
                points, solved = result.attacker_points, result.nodes
            else:
                before = session.nodes
                points = session.solve_level(child)
                solved = session.nodes - before
        except ExactEndgameRefusal as exc:
            raise ExactFollowRefusal(str(exc)) from exc
        # Convert the terminal attacker score into the value head's closed
        # category support; points are not linear signed-level utility.
        signed = category_signed_level(
            signed_level_category(points, root_attacker))
        scores[index] = float(signed)
        nodes += solved
    if check_budget is not None:
        check_budget()
    return scores, nodes
