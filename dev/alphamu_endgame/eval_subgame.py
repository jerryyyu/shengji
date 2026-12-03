"""Paired endgame subgame benchmark: AlphaMu (αμ) vs PIMC exact on identical worlds.

Fail-closed DEV runner for the #2284 predeclared bar (comparing AlphaMu vs
scalar PIMC exact on matched endgame subgames using the exact same sampled
worlds and root candidate set).
"""
from __future__ import annotations

import math
from typing import Callable, Sequence

import numpy as np

from shengji.engine.round import Round

from .solver import (
    AlphaMuConfig,
    solve_alphamu,
    solve_pimc_baseline,
)


def evaluate_alphamu_vs_pimc(
    cases: Sequence[tuple[Round, int, Sequence[tuple[Sequence[Sequence[str]], Sequence[str]]]]],
    true_value_fn: Callable[[Round, int, Sequence[str]], float],
    *,
    config: AlphaMuConfig | None = None,
    leaf_value_fn: Callable[[Round, int], float] | None = None,
) -> dict:
    """Evaluate AlphaMu vs PIMC exact on identical ``(rnd, seat, worlds)`` cases.

    Reports paired true-value gain (AlphaMu minus PIMC), 95% CI, disagreement
    count, node counts, and Pareto pruning counts. Refuses to publish an
    aggregate on any solver failure.
    """
    cfg = config or AlphaMuConfig()
    deltas: list[float] = []
    disagreements = 0
    alphamu_nodes = 0
    alphamu_pruned = 0
    alphamu_splits = 0
    pimc_nodes = 0
    rows: list[dict] = []

    for idx, (rnd, seat, worlds) in enumerate(cases):
        am = solve_alphamu(rnd, seat, worlds, config=cfg, leaf_value_fn=leaf_value_fn)
        pm = solve_pimc_baseline(rnd, seat, worlds, config=cfg, leaf_value_fn=leaf_value_fn)
        v_am = float(true_value_fn(rnd, seat, am.action))
        v_pm = float(true_value_fn(rnd, seat, pm.action))
        delta = v_am - v_pm
        deltas.append(delta)
        if am.action != pm.action:
            disagreements += 1
        alphamu_nodes += am.nodes
        alphamu_pruned += am.pruned
        alphamu_splits += am.infoset_splits
        pimc_nodes += pm.nodes
        rows.append({
            "index": idx,
            "seat": int(seat),
            "alphamu_action": list(am.action),
            "pimc_action": list(pm.action),
            "alphamu_true_value": v_am,
            "pimc_true_value": v_pm,
            "delta": delta,
        })

    arr = np.asarray(deltas, dtype=np.float64)
    n = len(arr)
    mean = float(arr.mean()) if n else 0.0
    se = float(arr.std(ddof=1) / math.sqrt(n)) if n >= 2 else math.inf
    ci95 = [mean - 1.96 * se, mean + 1.96 * se] if math.isfinite(se) else [math.nan, math.nan]
    lb80 = mean - 0.8416212335729143 * se if math.isfinite(se) else math.nan
    return {
        "cases": n,
        "disagreements": disagreements,
        "mean_delta": mean,
        "se": se,
        "ci95": ci95,
        "lb80": lb80,
        "alphamu_nodes": alphamu_nodes,
        "alphamu_pruned": alphamu_pruned,
        "alphamu_infoset_splits": alphamu_splits,
        "pimc_nodes": pimc_nodes,
        "rows": rows,
    }
