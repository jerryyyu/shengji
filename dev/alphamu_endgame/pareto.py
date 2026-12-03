"""Pareto-front vector algebra for AlphaMu (αμ) imperfect-information search.

In AlphaMu (Cazenave & Ventos, 2019), a strategy's outcome over ``W`` active
worlds is represented as a vector ``v in R^W``.  A MAX node maintains the
Pareto front of nondominated outcome vectors; a MIN node combines per-world
opponent responses conservatively via component-wise minimum across the
opponent's legal replies in each world.
"""
from __future__ import annotations

from typing import Iterable, Sequence

OutcomeVector = tuple[float, ...]


def dominates(a: OutcomeVector, b: OutcomeVector, *, tol: float = 1e-12) -> bool:
    """True when ``a`` weakly Pareto-dominates ``b`` (``a[w] >= b[w]`` for all ``w``)."""
    if len(a) != len(b):
        raise ValueError(f"vector length mismatch: {len(a)} != {len(b)}")
    return all(x + tol >= y for x, y in zip(a, b))


def strictly_dominates(a: OutcomeVector, b: OutcomeVector, *, tol: float = 1e-12) -> bool:
    """True when ``a`` dominates ``b`` and is strictly better in at least one world."""
    return dominates(a, b, tol=tol) and any(x > y + tol for x, y in zip(a, b))


def pareto_max(vectors: Iterable[OutcomeVector], *, tol: float = 1e-12) -> list[OutcomeVector]:
    """Return the minimal Pareto-nondominated front of ``vectors`` (MAX-node union).

    Preserves deterministic ordering (highest mean first, then lexicographic).
    """
    unique = sorted(
        set(tuple(float(x) for x in v) for v in vectors),
        key=lambda v: (-vector_mean(v), tuple(-x for x in v)),
    )
    front: list[OutcomeVector] = []
    for cand in unique:
        if any(dominates(existing, cand, tol=tol) for existing in front):
            continue
        front = [existing for existing in front if not dominates(cand, existing, tol=tol)]
        front.append(cand)
    return front


def pareto_min_product(
    fronts: Sequence[Sequence[OutcomeVector]],
    *,
    tol: float = 1e-12,
    cap: int | None = None,
) -> list[OutcomeVector]:
    """Combine a list of Pareto fronts under opponent minimization (MIN-node intersection).

    Given ``fronts = [F_1, F_2, ...]`` where each ``F_j`` is the Pareto front
    resulting from opponent choice ``j``, the conservative vector achievable by
    MAX regardless of which choice opponent takes is the component-wise minimum
    ``min(v_1, v_2, ...)`` across choices, pruned to the Pareto-nondominated
    front.  When ``cap`` is ``None`` (exact mode), no nondominated vector is
    dropped; when an explicit ``cap`` is exceeded, retains the highest-mean
    vectors deterministically.
    """
    if not fronts:
        return []
    acc: list[OutcomeVector] = pareto_max(fronts[0], tol=tol)
    for nxt in fronts[1:]:
        nxt_front = pareto_max(nxt, tol=tol)
        if not acc or not nxt_front:
            return []
        combined = [
            tuple(min(a, b) for a, b in zip(va, vb))
            for va in acc
            for vb in nxt_front
        ]
        acc = pareto_max(combined, tol=tol)
        if cap is not None and len(acc) > cap:
            acc = acc[:cap]
    return acc


def is_pruned_by_front(
    upper_bound: OutcomeVector,
    alpha_front: Sequence[OutcomeVector],
    *,
    tol: float = 1e-12,
) -> bool:
    """AlphaMu α-cut: True if some vector in ``alpha_front`` dominates ``upper_bound``."""
    return any(dominates(alpha, upper_bound, tol=tol) for alpha in alpha_front)


def vector_mean(vec: OutcomeVector, weights: Sequence[float] | None = None) -> float:
    """Weighted (or uniform) mean over the worlds in ``vec``."""
    if not vec:
        return 0.0
    if weights is None:
        return float(sum(vec)) / len(vec)
    total_w = float(sum(weights))
    if total_w <= 0:
        raise ValueError("weights must sum to a positive value")
    return float(sum(v * w for v, w in zip(vec, weights))) / total_w
