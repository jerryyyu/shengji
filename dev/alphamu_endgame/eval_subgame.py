"""Paired endgame subgame benchmark: AlphaMu (αμ) vs PIMC exact on identical worlds.

Fail-closed DEV runner comparing AlphaMu vs scalar PIMC exact on matched
endgame subgames using identical sampled worlds. Refuses approximate/capped
outputs unless ``allow_approximate=True`` is passed explicitly, in which case
the output clearly labels ``exact=False`` and counts approximate cases.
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
    allow_approximate: bool = False,
) -> dict:
    """Evaluate AlphaMu vs PIMC exact on identical ``(rnd, seat, worlds)`` cases.

    Refuses empty cohorts, nonfinite yardsticks, or approximate/capped solver
    outputs (unless ``allow_approximate=True``).
    """
    if not cases:
        raise ValueError("refusing to evaluate empty benchmark case list")
    cfg = config or AlphaMuConfig()
    deltas: list[float] = []
    disagreements = 0
    alphamu_nodes = 0
    alphamu_pruned = 0
    alphamu_splits = 0
    pimc_nodes = 0
    approx_cases = 0
    rows: list[dict] = []

    for idx, (rnd, seat, worlds) in enumerate(cases):
        am = solve_alphamu(rnd, seat, worlds, config=cfg, leaf_value_fn=leaf_value_fn)
        pm = solve_pimc_baseline(rnd, seat, worlds, config=cfg, leaf_value_fn=leaf_value_fn)
        case_exact = bool(am.exact and pm.exact)
        if not case_exact:
            approx_cases += 1
            if not allow_approximate:
                raise ValueError(
                    f"case {idx} produced approximate/capped output "
                    f"(alphamu.exact={am.exact}, pimc.exact={pm.exact}); "
                    f"pass allow_approximate=True to publish approximate benchmarks"
                )
        v_am = float(true_value_fn(rnd, seat, am.action))
        v_pm = float(true_value_fn(rnd, seat, pm.action))
        if not (math.isfinite(v_am) and math.isfinite(v_pm)):
            raise ValueError(f"nonfinite true_value_fn at case {idx}: am={v_am!r}, pm={v_pm!r}")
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
            "exact": case_exact,
            "alphamu_action": list(am.action),
            "pimc_action": list(pm.action),
            "alphamu_true_value": v_am,
            "pimc_true_value": v_pm,
            "delta": delta,
        })

    arr = np.asarray(deltas, dtype=np.float64)
    n = len(arr)
    mean = float(arr.mean())
    se = float(arr.std(ddof=1) / math.sqrt(n)) if n >= 2 else math.inf
    ci95 = [mean - 1.96 * se, mean + 1.96 * se] if math.isfinite(se) else [math.nan, math.nan]
    lb80 = mean - 0.8416212335729143 * se if math.isfinite(se) else math.nan
    return {
        "cases": n,
        "exact": approx_cases == 0,
        "approximate_cases": approx_cases,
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
