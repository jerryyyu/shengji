"""AlphaMu (αμ) Pareto-Vector Endgame Solver for Sheng Ji.

Unlike PIMC exact search (which solves each determinized world independently
and suffers from strategy fusion), AlphaMu searches all ``W`` sampled worlds
jointly:

- At ``root_seat`` (MAX) nodes inside a public information set of worlds
  sharing the same public trick history and public refused-throw events, MAX
  commits to ONE shared legal action across every world in that information set.
- At partner nodes, partner may condition its own action on its own private
  hand, after which ALL successor worlds rejoin and partition strictly by
  publicly observed plays and refused-throw events before root's next turn.
- At opponent (MIN) nodes, defenders choose per-world best responses combined
  via component-wise Pareto min product over the joint world set.
- Exact mode (``exact=True``, default) validates caller-supplied root actions
  with full engine rules before trusted rollout, refuses silent legal-action or
  Pareto-front truncation, uses bound-tagged alpha-beta transposition entries
  (``EXACT`` / ``LOWER`` / ``UPPER``), disables the transposition cache for
  custom history-dependent leaf callbacks, and never drops a candidate on
  subgroup-only projection dominance.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from itertools import product
from typing import Callable, Sequence

from shengji.ai.cwv_policy import afterstate, child_position
from shengji.engine.round import Round
from shengji.harvest.legal import enumerate_legal
from shengji.rl.value_afterstate import category_signed_level, signed_level_category

from .pareto import OutcomeVector, is_pruned_by_front, pareto_max, pareto_min_product, vector_mean

_TT_EXACT = 0
_TT_LOWER = 1
_TT_UPPER = 2
_UNBOUNDED_LEGAL_CAP = 100_000

PublicEvent = tuple[int, int, tuple[str, ...], tuple[str, ...]]


class AlphaMuBudgetExceeded(RuntimeError):
    """Raised when AlphaMu exceeds its node cap or hits truncation under exact=True."""


@dataclass(frozen=True)
class AlphaMuConfig:
    """Configuration for AlphaMu Pareto-vector endgame search."""

    #: Maximum tricks to search before calling ``leaf_value_fn`` (None = exact terminal).
    max_tricks: int | None = None
    #: Optional cap on legal actions per non-root node (None = exhaustive).
    action_cap: int | None = None
    #: Optional cap on legal actions per root node (None = exhaustive).
    root_action_cap: int | None = None
    #: Hard node expansion ceiling (raises ``AlphaMuBudgetExceeded`` if exceeded).
    max_nodes: int = 200_000
    #: Enable sound full-vector Pareto α-pruning against already-found MAX fronts.
    enable_pareto_pruning: bool = True
    #: Optional cap on retained Pareto vectors per node (None = exhaustive).
    front_cap: int | None = None
    #: When True, refuse any silent legal-action or Pareto-front truncation.
    exact: bool = True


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
    exact: bool = True


@dataclass(frozen=True)
class PIMCResult:
    """Scalar PIMC baseline result over the exact same worlds and root actions."""

    action: tuple[str, ...]
    expected_value: float
    action_means: dict[tuple[str, ...], float]
    per_world_scores: dict[tuple[str, ...], tuple[float, ...]]
    nodes: int
    exact: bool = True


def terminal_signed_level(rnd: Round, root_seat: int) -> float:
    """Exact signed level for ``root_seat``'s team at a completed round."""
    banker_team = {int(rnd.banker), (int(rnd.banker) + 2) % 4}
    root_is_attacker = int(root_seat) not in banker_team
    cat = signed_level_category(int(rnd.attacker_points), root_is_attacker)
    return float(category_signed_level(cat))


def _validate_root_actions(rnd: Round, root_seat: int, acts: Sequence[tuple[str, ...]]) -> None:
    """Validate every caller-supplied root action with full untrusted engine rules."""
    if not acts:
        raise ValueError("no legal root actions")
    for act in acts:
        probe = copy.deepcopy(rnd)
        probe._trusted_rollout = False
        probe.play(root_seat, list(act))


def _advance_with_public_event(
    clone: Round,
    seat: int,
    attempted: Sequence[str],
    events: tuple[PublicEvent, ...],
    *,
    is_root_afterstate: bool = False,
    hands: Sequence[Sequence[str]] | None = None,
    buried: Sequence[str] | None = None,
) -> tuple[Round, tuple[PublicEvent, ...]]:
    """Advance ``clone`` by ``seat`` playing ``attempted`` and record any public
    refused-throw downgrade ``(trick_idx, seat, attempted_sorted, forced_sorted)``."""
    was_lead = clone.trick is not None and not clone.trick.plays
    trick_idx = len(clone.history)
    if is_root_afterstate:
        assert hands is not None and buried is not None
        child = afterstate(clone, seat, hands, buried, list(attempted), finish_trick=False)
    else:
        child = child_position(clone, seat, list(attempted))
    if was_lead:
        if len(child.history) > trick_idx:
            forced = tuple(sorted(child.history[trick_idx].plays[0].cards))
        elif child.trick is not None and child.trick.plays:
            forced = tuple(sorted(child.trick.plays[0].cards))
        else:
            forced = tuple(sorted(attempted))
        att_sorted = tuple(sorted(attempted))
        if forced != att_sorted:
            events = events + ((trick_idx, int(seat), att_sorted, forced),)
    return child, events


def _public_state_key(
    clone: Round,
    events: tuple[PublicEvent, ...],
    base_history_len: int,
) -> tuple:
    """Public plays AND public refused-throw events observed since ``base_history_len``."""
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
    return (
        clone.phase,
        int(clone.turn) if clone.turn is not None else -1,
        new_tricks,
        curr,
        events,
    )


def _legal_actions(
    clone: Round,
    seat: int,
    cap: int | None,
    *,
    exact: bool,
    truncation_flag: list[bool],
) -> list[tuple[str, ...]]:
    req_cap = _UNBOUNDED_LEGAL_CAP if cap is None else int(cap)
    legal = enumerate_legal(clone, seat, cap=req_cap)
    if not legal.complete:
        if exact:
            raise AlphaMuBudgetExceeded(
                f"legal enumeration truncated at cap={req_cap} under exact=True"
            )
        truncation_flag[0] = True
    return [tuple(a) for a in legal.actions]


def _cap_front(
    front: list[OutcomeVector],
    front_cap: int | None,
    *,
    exact: bool,
    truncation_flag: list[bool],
) -> list[OutcomeVector]:
    if front_cap is None or len(front) <= front_cap:
        return front
    if exact:
        raise AlphaMuBudgetExceeded(
            f"Pareto front size {len(front)} exceeded front_cap={front_cap} under exact=True"
        )
    truncation_flag[0] = True
    return front[:front_cap]


def _single_world_minimax(
    clone: Round,
    root_seat: int,
    target_history: int | None,
    action_cap: int | None,
    leaf_value_fn: Callable[[Round, int], float] | None,
    alpha: float,
    beta: float,
    counters: dict[str, int],
    max_nodes: int,
    tt: dict,
    *,
    exact: bool,
    truncation_flag: list[bool],
) -> float:
    """Exact alpha-beta minimax for a single determinized world.

    Uses bound-tagged TT entries (EXACT/LOWER/UPPER) so fail-low MAX or
    fail-high MIN returns are never cached as exact values. Disables TT when
    a custom ``leaf_value_fn`` is supplied so history-dependent leaf callbacks
    cannot collide across transpositions.
    """
    counters["nodes"] += 1
    if counters["nodes"] > max_nodes:
        raise AlphaMuBudgetExceeded(f"exceeded max_nodes={max_nodes}")

    if clone.phase != "play":
        return terminal_signed_level(clone, root_seat)
    if target_history is not None and len(clone.history) >= target_history:
        if leaf_value_fn is None:
            raise ValueError("leaf_value_fn is required when max_tricks stops before round_end")
        return float(leaf_value_fn(clone, root_seat))

    orig_alpha = alpha
    orig_beta = beta
    use_tt = leaf_value_fn is None
    seat = int(clone.turn)
    key = None
    if use_tt:
        key = (
            seat,
            int(clone.attacker_points),
            tuple(tuple(sorted(h)) for h in clone.hands),
            tuple((int(p.seat), tuple(sorted(p.cards))) for p in clone.trick.plays)
            if clone.trick is not None
            else (),
            len(clone.history),
        )
        entry = tt.get(key)
        if entry is not None:
            tt_val, tt_flag = entry
            if tt_flag == _TT_EXACT:
                counters["tt_hits"] += 1
                return tt_val
            if tt_flag == _TT_LOWER:
                if tt_val >= beta:
                    counters["tt_hits"] += 1
                    return tt_val
                if tt_val > alpha:
                    alpha = tt_val
            elif tt_flag == _TT_UPPER:
                if tt_val <= alpha:
                    counters["tt_hits"] += 1
                    return tt_val
                if tt_val < beta:
                    beta = tt_val

    same_team = (seat % 2) == (root_seat % 2)
    actions = _legal_actions(clone, seat, action_cap, exact=exact, truncation_flag=truncation_flag)
    if same_team:
        best = -float("inf")
        for act in actions:
            child = child_position(clone, seat, list(act))
            val = _single_world_minimax(
                child, root_seat, target_history, action_cap, leaf_value_fn,
                alpha, beta, counters, max_nodes, tt,
                exact=exact, truncation_flag=truncation_flag,
            )
            if val > best:
                best = val
            if best > alpha:
                alpha = best
            if alpha >= beta:
                break
    else:
        best = float("inf")
        for act in actions:
            child = child_position(clone, seat, list(act))
            val = _single_world_minimax(
                child, root_seat, target_history, action_cap, leaf_value_fn,
                alpha, beta, counters, max_nodes, tt,
                exact=exact, truncation_flag=truncation_flag,
            )
            if val < best:
                best = val
            if best < beta:
                beta = best
            if alpha >= beta:
                break

    if use_tt and key is not None:
        if best <= orig_alpha:
            tt[key] = (best, _TT_UPPER)
        elif best >= orig_beta:
            tt[key] = (best, _TT_LOWER)
        else:
            tt[key] = (best, _TT_EXACT)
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
    truncated = [False]
    if root_actions is not None:
        acts = [tuple(a) for a in root_actions]
        _validate_root_actions(rnd, root_seat, acts)
    else:
        acts = _legal_actions(
            rnd, root_seat, cfg.root_action_cap, exact=cfg.exact, truncation_flag=truncated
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
                exact=cfg.exact, truncation_flag=truncated,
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
        exact=bool(cfg.exact and not truncated[0]),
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
    """Solve an imperfect-information Sheng Ji endgame with AlphaMu Pareto-vector search."""
    cfg = config or AlphaMuConfig()
    if rnd.phase != "play" or rnd.turn != root_seat:
        raise ValueError("solve_alphamu requires an active play state at root_seat")
    if not worlds:
        raise ValueError("solve_alphamu requires at least one world")
    if weights is not None and len(weights) != len(worlds):
        raise ValueError("weights length must match worlds length")

    truncated = [False]
    if root_actions is not None:
        acts = [tuple(a) for a in root_actions]
        _validate_root_actions(rnd, root_seat, acts)
    else:
        acts = _legal_actions(
            rnd, root_seat, cfg.root_action_cap, exact=cfg.exact, truncation_flag=truncated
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
                    exact=cfg.exact, truncation_flag=truncated,
                )
            )
        return tuple(vals)

    def _search_group(
        clones: list[Round],
        world_ids: list[int],
        events_list: list[tuple[PublicEvent, ...]],
        alpha_front: list[OutcomeVector],
    ) -> list[OutcomeVector]:
        """Return the Pareto front of outcome vectors achievable over ``clones``."""
        counters["nodes"] += 1
        if counters["nodes"] > cfg.max_nodes:
            raise AlphaMuBudgetExceeded(f"exceeded max_nodes={cfg.max_nodes}")

        if cfg.enable_pareto_pruning and alpha_front:
            ub = _dd_upper_bound(clones, world_ids)
            if is_pruned_by_front(ub, alpha_front):
                counters["pruned"] += 1
                return []

        # Partition strictly by public plays AND public refused-throw events since root.
        groups: dict[tuple, list[int]] = {}
        for pos, (c, ev) in enumerate(zip(clones, events_list)):
            groups.setdefault(_public_state_key(c, ev, base_history), []).append(pos)

        if len(groups) > 1:
            counters["infoset_splits"] += 1
            sub_fronts: list[tuple[list[int], list[OutcomeVector]]] = []
            for positions in groups.values():
                sub_clones = [clones[p] for p in positions]
                sub_wids = [world_ids[p] for p in positions]
                sub_events = [events_list[p] for p in positions]
                sf = _search_group(sub_clones, sub_wids, sub_events, [])
                if not sf:
                    return []
                sub_fronts.append((positions, sf))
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
                pruned = _cap_front(pruned, cfg.front_cap, exact=cfg.exact, truncation_flag=truncated)
                merged = [list(v) for v in pruned]
            return [tuple(r) for r in merged]

        rep = clones[0]
        if rep.phase != "play":
            return [tuple(terminal_signed_level(c, root_seat) for c in clones)]
        if target_history is not None and len(rep.history) >= target_history:
            if leaf_value_fn is None:
                raise ValueError("leaf_value_fn required when max_tricks stops before round_end")
            return [tuple(float(leaf_value_fn(c, root_seat)) for c in clones)]

        seat = int(rep.turn)
        if seat == root_seat:
            cands = _legal_actions(
                rep, root_seat, cfg.action_cap, exact=cfg.exact, truncation_flag=truncated
            )
            best_front = list(alpha_front)
            found: list[OutcomeVector] = []
            for act in cands:
                children: list[Round] = []
                next_events: list[tuple[PublicEvent, ...]] = []
                for c, ev in zip(clones, events_list):
                    ch, nev = _advance_with_public_event(c, root_seat, act, ev)
                    children.append(ch)
                    next_events.append(nev)
                child_front = _search_group(children, world_ids, next_events, best_front)
                if child_front:
                    found.extend(child_front)
                    best_front = pareto_max(best_front + child_front)
                    best_front = _cap_front(
                        best_front, cfg.front_cap, exact=cfg.exact, truncation_flag=truncated
                    )
            res = pareto_max(found)
            return _cap_front(res, cfg.front_cap, exact=cfg.exact, truncation_flag=truncated)

        same_team = (seat % 2) == (root_seat % 2)
        if same_team:
            hand_groups_map: dict[tuple[str, ...], list[int]] = {}
            for pos, c in enumerate(clones):
                hand_groups_map.setdefault(tuple(sorted(c.hands[seat])), []).append(pos)
            group_positions = list(hand_groups_map.values())
            group_cands = [
                _legal_actions(
                    clones[positions[0]], seat, cfg.action_cap,
                    exact=cfg.exact, truncation_flag=truncated,
                )
                for positions in group_positions
            ]
            total_profiles = 1
            for cands in group_cands:
                total_profiles *= max(1, len(cands))
                if total_profiles > cfg.max_nodes:
                    raise AlphaMuBudgetExceeded(
                        f"partner action product {total_profiles} exceeds max_nodes={cfg.max_nodes}"
                    )
            best_front = list(alpha_front)
            found: list[OutcomeVector] = []
            for profile in product(*group_cands):
                children_opt: list[Round | None] = [None] * len(clones)
                next_events_opt: list[tuple[PublicEvent, ...] | None] = [None] * len(clones)
                for positions, act in zip(group_positions, profile):
                    for pos in positions:
                        ch, nev = _advance_with_public_event(clones[pos], seat, act, events_list[pos])
                        children_opt[pos] = ch
                        next_events_opt[pos] = nev
                child_front = _search_group(
                    [c for c in children_opt if c is not None],
                    world_ids,
                    [e for e in next_events_opt if e is not None],
                    best_front,
                )
                if child_front:
                    found.extend(child_front)
                    best_front = pareto_max(best_front + child_front)
                    best_front = _cap_front(
                        best_front, cfg.front_cap, exact=cfg.exact, truncation_flag=truncated
                    )
            res = pareto_max(found)
            return _cap_front(res, cfg.front_cap, exact=cfg.exact, truncation_flag=truncated)

        per_world_cands = [
            _legal_actions(c, seat, cfg.action_cap, exact=cfg.exact, truncation_flag=truncated)
            for c in clones
        ]
        total_profiles = 1
        for cands in per_world_cands:
            total_profiles *= max(1, len(cands))
            if total_profiles > cfg.max_nodes:
                raise AlphaMuBudgetExceeded(
                    f"opponent MIN product {total_profiles} exceeds max_nodes={cfg.max_nodes}"
                )
        profile_fronts: list[list[OutcomeVector]] = []
        for profile in product(*per_world_cands):
            children = []
            next_events = []
            for c, act, ev in zip(clones, profile, events_list):
                ch, nev = _advance_with_public_event(c, seat, act, ev)
                children.append(ch)
                next_events.append(nev)
            sub_front = _search_group(children, world_ids, next_events, [])
            if not sub_front:
                return []
            profile_fronts.append(sub_front)
        min_front = pareto_min_product(profile_fronts, cap=None)
        return _cap_front(min_front, cfg.front_cap, exact=cfg.exact, truncation_flag=truncated)

    action_vectors: dict[tuple[str, ...], OutcomeVector] = {}
    action_means: dict[tuple[str, ...], float] = {}
    root_alpha: list[OutcomeVector] = []
    all_wids = list(range(len(worlds)))

    for act in acts:
        children = []
        init_events: list[tuple[PublicEvent, ...]] = []
        for hands, buried in worlds:
            ch, nev = _advance_with_public_event(
                rnd, root_seat, act, (), is_root_afterstate=True, hands=hands, buried=buried
            )
            children.append(ch)
            init_events.append(nev)
        front = _search_group(children, all_wids, init_events, root_alpha)
        if not front:
            continue
        best_vec = max(front, key=lambda v: vector_mean(v, w_weights))
        action_vectors[act] = best_vec
        action_means[act] = vector_mean(best_vec, w_weights)
        root_alpha = pareto_max(root_alpha + [best_vec])
        root_alpha = _cap_front(
            root_alpha, cfg.front_cap, exact=cfg.exact, truncation_flag=truncated
        )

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
        exact=bool(cfg.exact and not truncated[0]),
    )
