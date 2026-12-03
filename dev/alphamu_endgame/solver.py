"""AlphaMu (αμ) Pareto-Vector Endgame Solver for Sheng Ji.

Unlike PIMC exact search (which solves each determinized world independently
and suffers from strategy fusion at 8-11 cards), AlphaMu searches all ``W``
sampled worlds jointly:

- At ``root_seat`` (MAX) nodes inside an information set of worlds sharing the
  same public trick history, MAX must commit to ONE shared legal action across
  all worlds in that information set.
- When worlds diverge in publicly observed plays (e.g. an opponent plays a
  different card or ruffs in one world), the active world set partitions into
  separate public information sets so MAX may legitimately adapt afterward.
- At opponent (MIN) nodes, defenders choose per-world best responses (giving a
  sound conservative bound against opponent omniscience, with Pareto-front
  α-pruning using per-world double-dummy upper bounds).
- Supports both exact terminal solving (to ``round_end``) and bounded-trick
  depth cutoffs with a caller-supplied leaf evaluator (for 9-11 card subgames).
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import Callable, Sequence

import numpy as np

from shengji.ai.cwv_policy import afterstate, child_position
from shengji.engine.round import Round
from shengji.harvest.legal import enumerate_legal
from shengji.rl.value_afterstate import category_signed_level, signed_level_category

from .pareto import OutcomeVector, is_pruned_by_front, pareto_max, pareto_min_product, vector_mean


class AlphaMuBudgetExceeded(RuntimeError):
    """Raised when AlphaMu exceeds its predeclared node expansion cap."""


@dataclass(frozen=True)
class AlphaMuConfig:
    """Configuration for AlphaMu Pareto-vector endgame search."""

    #: Maximum tricks to search before calling ``leaf_value_fn`` (None = exact terminal).
    max_tricks: int | None = None
    #: Maximum distinct legal actions considered per non-root node (caps wide throws).
    action_cap: int = 32
    #: Maximum distinct legal actions considered per root/MAX node.
    root_action_cap: int = 32
    #: Hard node expansion ceiling (raises ``AlphaMuBudgetExceeded`` if exceeded).
    max_nodes: int = 200_000
    #: Enable Pareto α-pruning against already-found MAX strategy fronts.
    enable_pareto_pruning: bool = True
    #: Maximum Pareto vectors retained per node.
    front_cap: int = 32


@dataclass(frozen=True)
class AlphaMuResult:
    """Root decision, expected value, Pareto vector, and search statistics."""

    action: tuple[str, ...]
    expected_value: float
    outcome_vector: OutcomeVector
    action_vectors: dict[tuple[str, ...], OutcomeVector]
    nodes: int
    pruned: int
    infoset_splits: int
    tt_hits: int


@dataclass(frozen=True)
class PIMCResult:
    """Scalar PIMC baseline result over the exact same worlds and root actions."""

    action: tuple[str, ...]
    expected_value: float
    action_means: dict[tuple[str, ...], float]
    per_world_scores: dict[tuple[str, ...], tuple[float, ...]]
    nodes: int


def terminal_signed_level(rnd: Round, root_seat: int) -> float:
    """Exact signed level for ``root_seat``'s team at a completed round."""
    banker_team = {int(rnd.banker), (int(rnd.banker) + 2) % 4}
    root_is_attacker = int(root_seat) not in banker_team
    cat = signed_level_category(int(rnd.attacker_points), root_is_attacker)
    return float(category_signed_level(cat))


def _public_state_key(clone: Round, base_history_len: int) -> tuple:
    """Public plays observed since ``base_history_len`` plus current trick plays."""
    new_tricks = tuple(
        (
            int(t.leader),
            int(t.winner) if t.winner is not None else -1,
            tuple((int(p.seat), tuple(sorted(p.cards))) for p in t.plays),
        )
        for t in clone.history[base_history_len:]
    )
    curr = (
        tuple((int(p.seat), tuple(sorted(p.cards))) for p in clone.trick.plays)
        if clone.trick is not None
        else ()
    )
    return (clone.phase, int(clone.turn) if clone.turn is not None else -1, new_tricks, curr)


def _legal_actions(clone: Round, seat: int, cap: int) -> list[tuple[str, ...]]:
    legal = enumerate_legal(clone, seat, cap=cap)
    return [tuple(a) for a in legal.actions]


def _single_world_minimax(
    clone: Round,
    root_seat: int,
    target_history: int | None,
    action_cap: int,
    leaf_value_fn: Callable[[Round, int], float] | None,
    alpha: float,
    beta: float,
    counters: dict[str, int],
    max_nodes: int,
    tt: dict,
) -> float:
    """Exact alpha-beta minimax for a single determinized world (used both for
    the PIMC baseline and for sound double-dummy upper bounds inside AlphaMu)."""
    counters["nodes"] += 1
    if counters["nodes"] > max_nodes:
        raise AlphaMuBudgetExceeded(f"exceeded max_nodes={max_nodes}")

    if clone.phase != "play":
        return terminal_signed_level(clone, root_seat)
    if target_history is not None and len(clone.history) >= target_history:
        if leaf_value_fn is None:
            raise ValueError("leaf_value_fn is required when max_tricks stops before round_end")
        return float(leaf_value_fn(clone, root_seat))

    seat = int(clone.turn)
    key = (
        seat,
        int(clone.attacker_points),
        tuple(tuple(sorted(h)) for h in clone.hands),
        tuple((int(p.seat), tuple(sorted(p.cards))) for p in clone.trick.plays)
        if clone.trick is not None
        else (),
        len(clone.history),
    )
    if key in tt:
        counters["tt_hits"] += 1
        return tt[key]

    same_team = (seat % 2) == (root_seat % 2)
    actions = _legal_actions(clone, seat, action_cap)
    if same_team:
        best = -float("inf")
        for act in actions:
            child = child_position(clone, seat, list(act))
            val = _single_world_minimax(
                child, root_seat, target_history, action_cap, leaf_value_fn,
                alpha, beta, counters, max_nodes, tt,
            )
            if val > best:
                best = val
            if best > alpha:
                alpha = best
            if alpha >= beta:
                break
        if alpha < beta:
            tt[key] = best
        return best

    best = float("inf")
    for act in actions:
        child = child_position(clone, seat, list(act))
        val = _single_world_minimax(
            child, root_seat, target_history, action_cap, leaf_value_fn,
            alpha, beta, counters, max_nodes, tt,
        )
        if val < best:
            best = val
        if best < beta:
            beta = best
        if alpha >= beta:
            break
    if alpha < beta:
        tt[key] = best
    return best


def solve_pimc_baseline(
    rnd: Round,
    root_seat: int,
    worlds: Sequence[tuple[Sequence[Sequence[str]], Sequence[str]]],
    *,
    root_actions: Sequence[Sequence[str]] | None = None,
    config: AlphaMuConfig | None = None,
    leaf_value_fn: Callable[[Round, int], float] | None = None,
    weights: Sequence[float] | None = None,
) -> PIMCResult:
    """Standard PIMC baseline: solve each world independently and average scores."""
    cfg = config or AlphaMuConfig()
    if rnd.phase != "play" or rnd.turn != root_seat:
        raise ValueError("solve_pimc_baseline requires an active play state at root_seat")
    acts = (
        [tuple(a) for a in root_actions]
        if root_actions is not None
        else _legal_actions(rnd, root_seat, cfg.root_action_cap)
    )
    if not acts:
        raise ValueError("no legal root actions")
    target_history = (
        None if cfg.max_tricks is None else len(rnd.history) + int(cfg.max_tricks)
    )
    counters = {"nodes": 0, "tt_hits": 0}
    per_world: dict[tuple[str, ...], tuple[float, ...]] = {}
    means: dict[tuple[str, ...], float] = {}

    for act in acts:
        scores: list[float] = []
        for hands, buried in worlds:
            tt: dict = {}
            child = afterstate(rnd, root_seat, hands, buried, list(act), finish_trick=False)
            val = _single_world_minimax(
                child, root_seat, target_history, cfg.action_cap, leaf_value_fn,
                -float("inf"), float("inf"), counters, cfg.max_nodes, tt,
            )
            scores.append(val)
        vec = tuple(scores)
        per_world[act] = vec
        means[act] = vector_mean(vec, weights)

    best_act = max(acts, key=lambda a: (means[a], -acts.index(a)))
    return PIMCResult(
        action=best_act,
        expected_value=means[best_act],
        action_means=means,
        per_world_scores=per_world,
        nodes=counters["nodes"],
    )


def solve_alphamu(
    rnd: Round,
    root_seat: int,
    worlds: Sequence[tuple[Sequence[Sequence[str]], Sequence[str]]],
    *,
    root_actions: Sequence[Sequence[str]] | None = None,
    config: AlphaMuConfig | None = None,
    leaf_value_fn: Callable[[Round, int], float] | None = None,
    weights: Sequence[float] | None = None,
) -> AlphaMuResult:
    """Solve an imperfect-information Sheng Ji endgame with AlphaMu Pareto-vector search.

    At every ``root_seat`` MAX node within a public information set (all worlds
    that produced identical public plays since ``rnd``), MAX must play ONE
    shared legal action across every world in that group, eliminating strategy
    fusion.  Opponents minimize per world, and Pareto α-pruning cuts any
    candidate whose double-dummy upper-bound vector is already dominated by a
    found MAX strategy.
    """
    cfg = config or AlphaMuConfig()
    if rnd.phase != "play" or rnd.turn != root_seat:
        raise ValueError("solve_alphamu requires an active play state at root_seat")
    if not worlds:
        raise ValueError("solve_alphamu requires at least one world")
    if weights is not None and len(weights) != len(worlds):
        raise ValueError("weights length must match worlds length")

    acts = (
        [tuple(a) for a in root_actions]
        if root_actions is not None
        else _legal_actions(rnd, root_seat, cfg.root_action_cap)
    )
    if not acts:
        raise ValueError("no legal root actions")

    base_history = len(rnd.history)
    target_history = None if cfg.max_tricks is None else base_history + int(cfg.max_tricks)
    counters = {"nodes": 0, "pruned": 0, "infoset_splits": 0, "tt_hits": 0}
    w_weights = [1.0] * len(worlds) if weights is None else [float(w) for w in weights]
    dd_tts: list[dict] = [{} for _ in range(len(worlds))]

    def _dd_upper_bound(clones: Sequence[Round], world_ids: Sequence[int]) -> OutcomeVector:
        """Sound perfect-information upper bound for each active world."""
        vals = []
        for clone, wid in zip(clones, world_ids):
            vals.append(
                _single_world_minimax(
                    clone, root_seat, target_history, cfg.action_cap, leaf_value_fn,
                    -float("inf"), float("inf"), counters, cfg.max_nodes, dd_tts[wid],
                )
            )
        return tuple(vals)

    def _search_group(
        clones: list[Round],
        world_ids: list[int],
        alpha_front: list[OutcomeVector],
    ) -> list[OutcomeVector]:
        """Return the Pareto front of outcome vectors achievable over ``clones``."""
        counters["nodes"] += 1
        if counters["nodes"] > cfg.max_nodes:
            raise AlphaMuBudgetExceeded(f"exceeded max_nodes={cfg.max_nodes}")

        # Partition by public state: worlds with different public plays split into
        # separate information sets where MAX may legitimately condition its play.
        groups: dict[tuple, list[int]] = {}
        for pos, c in enumerate(clones):
            groups.setdefault(_public_state_key(c, base_history), []).append(pos)

        if len(groups) > 1:
            counters["infoset_splits"] += 1
            sub_fronts: list[tuple[list[int], list[OutcomeVector]]] = []
            for positions in groups.values():
                sub_clones = [clones[p] for p in positions]
                sub_wids = [world_ids[p] for p in positions]
                # Project alpha_front onto the subgroup's coordinates for sound cuts.
                sub_alpha = pareto_max(
                    tuple(v[p] for p in positions) for v in alpha_front
                ) if alpha_front else []
                sf = _search_group(sub_clones, sub_wids, sub_alpha)
                sub_fronts.append((positions, sf))
            # Recombine independent info-set strategies (Cartesian product, Pareto-pruned).
            merged: list[list[float]] = [[0.0] * len(clones)]
            for positions, sf in sub_fronts:
                next_merged: list[list[float]] = []
                for partial in merged:
                    for vec in sf:
                        row = list(partial)
                        for local_i, orig_pos in enumerate(positions):
                            row[orig_pos] = vec[local_i]
                        next_merged.append(row)
                pruned = pareto_max(tuple(r) for r in next_merged)
                if len(pruned) > cfg.front_cap:
                    pruned = pruned[:cfg.front_cap]
                merged = [list(v) for v in pruned]
            return [tuple(r) for r in merged]

        # Single public information set: every clone shares phase, turn, and public plays.
        rep = clones[0]
        if rep.phase != "play":
            return [tuple(terminal_signed_level(c, root_seat) for c in clones)]
        if target_history is not None and len(rep.history) >= target_history:
            if leaf_value_fn is None:
                raise ValueError("leaf_value_fn required when max_tricks stops before round_end")
            return [tuple(float(leaf_value_fn(c, root_seat)) for c in clones)]

        # Sound AlphaMu α-cut via double-dummy upper bound.
        if cfg.enable_pareto_pruning and alpha_front:
            ub = _dd_upper_bound(clones, world_ids)
            if is_pruned_by_front(ub, alpha_front):
                counters["pruned"] += 1
                return []

        seat = int(rep.turn)
        if seat == root_seat:
            # MAX node: root's own hand is identical across every world in the info-set,
            # so root MUST pick ONE shared legal action across all clones.
            cands = _legal_actions(rep, root_seat, cfg.action_cap)
            best_front = list(alpha_front)
            found: list[OutcomeVector] = []
            for act in cands:
                children = [child_position(c, root_seat, list(act)) for c in clones]
                child_front = _search_group(children, world_ids, best_front)
                if child_front:
                    found.extend(child_front)
                    best_front = pareto_max(best_front + child_front)
                    if len(best_front) > cfg.front_cap:
                        best_front = best_front[:cfg.front_cap]
            res = pareto_max(found)
            return res[:cfg.front_cap]

        # Non-root seat (partner or opponent): each world has its own hidden hand for `seat`.
        same_team = (seat % 2) == (root_seat % 2)
        if same_team:
            # Partner acts from its own world's hand: partition by partner's own hand
            # so identical-hand worlds share one action and distinct hands choose legally.
            hand_groups: dict[tuple[str, ...], list[int]] = {}
            for pos, c in enumerate(clones):
                hand_groups.setdefault(tuple(sorted(c.hands[seat])), []).append(pos)
            merged: list[list[float]] = [[0.0] * len(clones)]
            for positions in hand_groups.values():
                sub_clones = [clones[p] for p in positions]
                sub_wids = [world_ids[p] for p in positions]
                cands = _legal_actions(sub_clones[0], seat, cfg.action_cap)
                sub_found: list[OutcomeVector] = []
                for act in cands:
                    children = [child_position(c, seat, list(act)) for c in sub_clones]
                    sub_found.extend(_search_group(children, sub_wids, []))
                sf = pareto_max(sub_found)[:cfg.front_cap]
                next_merged = []
                for partial in merged:
                    for vec in sf:
                        row = list(partial)
                        for local_i, orig_pos in enumerate(positions):
                            row[orig_pos] = vec[local_i]
                        next_merged.append(row)
                merged = [list(v) for v in pareto_max(tuple(r) for r in next_merged)[:cfg.front_cap]]
            return [tuple(r) for r in merged]

        # Opponent MIN node: preserve the joint world group across opponent replies so
        # worlds that produce identical public plays remain coupled in MAX's next info-set.
        # Each joint opponent reply profile yields a Pareto front; opponent minimization
        # combines all profiles via component-wise Pareto min product (Cazenave & Ventos).
        per_world_cands = [_legal_actions(c, seat, cfg.action_cap) for c in clones]
        # Bound joint Cartesian expansion by taking all common replies when identical,
        # or full product when bounded; otherwise fail closed with budget exceeded.
        total_profiles = 1
        for cands in per_world_cands:
            total_profiles *= max(1, len(cands))
            if total_profiles > cfg.max_nodes:
                raise AlphaMuBudgetExceeded(
                    f"opponent MIN product {total_profiles} exceeds max_nodes={cfg.max_nodes}"
                )
        profile_fronts: list[list[OutcomeVector]] = []
        for profile in product(*per_world_cands):
            children = [child_position(c, seat, list(act)) for c, act in zip(clones, profile)]
            sub_front = _search_group(children, world_ids, [])
            if sub_front:
                profile_fronts.append(sub_front)
        if not profile_fronts:
            return []
        return pareto_min_product(profile_fronts, cap=cfg.front_cap)

    # Root MAX loop: score every root action jointly across all W worlds.
    action_vectors: dict[tuple[str, ...], OutcomeVector] = {}
    action_means: dict[tuple[str, ...], float] = {}
    root_alpha: list[OutcomeVector] = []
    all_wids = list(range(len(worlds)))

    for act in acts:
        children = [
            afterstate(rnd, root_seat, hands, buried, list(act), finish_trick=False)
            for hands, buried in worlds
        ]
        # Evaluate without pruning the root candidate itself if we want exact vector,
        # OR allow alpha-pruning while still recording best surviving vector.
        front = _search_group(children, all_wids, root_alpha)
        if not front:
            # Pruned because strictly dominated by an already-evaluated root action.
            continue
        best_vec = max(front, key=lambda v: vector_mean(v, w_weights))
        action_vectors[act] = best_vec
        action_means[act] = vector_mean(best_vec, w_weights)
        root_alpha = pareto_max(root_alpha + [best_vec])[:cfg.front_cap]

    best_act = max(action_vectors.keys(), key=lambda a: (action_means[a], -acts.index(a)))
    return AlphaMuResult(
        action=best_act,
        expected_value=action_means[best_act],
        outcome_vector=action_vectors[best_act],
        action_vectors=action_vectors,
        nodes=counters["nodes"],
        pruned=counters["pruned"],
        infoset_splits=counters["infoset_splits"],
        tt_hits=counters["tt_hits"],
    )
