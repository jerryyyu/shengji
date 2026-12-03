"""True-deal regret yardstick (Step-1 gate) and seat-swapped paired DEV duel runner.

Provides two clean, fail-closed evaluation entrypoints for Paired-Ensemble
Gumbel-PUCT:

1. ``evaluate_true_deal_regret`` (the predeclared first gate): compares a
   baseline policy and Gumbel-PUCT on the exact same cached decision roots
   against a true-deal action-value yardstick, reporting paired regret drop,
   95% CI, info-set coverage, fault counts, and full evaluation cost (halving +
   depth-2 + policy own-view rows).
2. ``run_paired_duel``: plays seat-swapped paired deals using the actual served
   configuration by default (no unbudgeted override unless explicitly asked),
   refusing to publish an aggregate delta if any depth-2 fault occurred.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
from pathlib import Path
import random
import time
from typing import Callable, Sequence

import numpy as np

from shengji.ai.env import play_prepared_round, play_round, prepare_round
from shengji.engine.game import Game
from shengji.engine.round import Round
from shengji.eval import served_config
from shengji.rl.value_afterstate import category_signed_level, signed_level_category

from .bot import wrap_with_gumbel_puct
from .search import GumbelPUCTConfig


def _parse_int_tuple(raw: str) -> tuple[int, ...]:
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        raise argparse.ArgumentTypeError("expected a comma-separated list of positive integers")
    return tuple(int(p) for p in parts)


def _round_signed_level_for_seat(rnd, seat: int) -> float:
    banker_team = {int(rnd.banker), (int(rnd.banker) + 2) % 4}
    root_is_attacker = int(seat) not in banker_team
    cat = signed_level_category(int(rnd.attacker_points), root_is_attacker)
    return float(category_signed_level(cat))


def evaluate_true_deal_regret(
    roots: Sequence[tuple[Round, int]],
    baseline_fn: Callable[[Round, int], Sequence[str]],
    candidate_fn: Callable[[Round, int], tuple[Sequence[str], dict]],
    true_value_fn: Callable[[Round, int, Sequence[str]], float],
) -> dict:
    """Compare ``candidate_fn`` vs ``baseline_fn`` against ``true_value_fn`` on paired roots.

    ``regret_drop = true_value(cand) - true_value(base)`` (positive means
    candidate has lower regret than baseline). Refuses to publish an aggregate
    if any candidate decision reports an error fault.
    """
    regret_drops: list[float] = []
    rows: list[dict] = []
    faults = 0
    halving_evals = 0
    depth2_evals = 0
    total_evals = 0
    policy_view_rows = 0
    infoset_groups = 0
    infoset_shared = 0
    overrides = 0
    changed = 0

    for idx, (rnd, seat) in enumerate(roots):
        base_act = list(baseline_fn(copy.deepcopy(rnd), seat))
        cand_act, fields = candidate_fn(copy.deepcopy(rnd), seat)
        cand_act = list(cand_act)
        if fields.get("gumbel_depth2_skipped", "").startswith("error:"):
            faults += 1
        base_val = float(true_value_fn(rnd, seat, base_act))
        cand_val = float(true_value_fn(rnd, seat, cand_act))
        drop = cand_val - base_val
        regret_drops.append(drop)
        if sorted(base_act) != sorted(cand_act):
            changed += 1
        halving_evals += int(fields.get("gumbel_halving_evals", 0))
        depth2_evals += int(fields.get("gumbel_depth2_evals", 0))
        total_evals += int(fields.get("gumbel_total_evals", 0))
        policy_view_rows += int(fields.get("gumbel_policy_view_rows", 0))
        infoset_groups += int(fields.get("gumbel_infoset_groups", 0))
        infoset_shared += int(fields.get("gumbel_infoset_shared_decisions", 0))
        overrides += int(bool(fields.get("gumbel_depth2_override")))
        rows.append({
            "index": idx,
            "seat": int(seat),
            "baseline_action": base_act,
            "candidate_action": cand_act,
            "baseline_true_value": base_val,
            "candidate_true_value": cand_val,
            "regret_drop": drop,
        })

    if faults > 0:
        raise RuntimeError(f"refusing to publish regret summary with {faults} candidate faults")

    arr = np.asarray(regret_drops, dtype=np.float64)
    n = len(arr)
    mean = float(arr.mean()) if n else 0.0
    se = float(arr.std(ddof=1) / math.sqrt(n)) if n >= 2 else math.inf
    ci95 = [mean - 1.96 * se, mean + 1.96 * se] if math.isfinite(se) else [math.nan, math.nan]
    return {
        "decisions": n,
        "faults": faults,
        "mean_regret_drop": mean,
        "se": se,
        "ci95": ci95,
        "changed_decisions": changed,
        "depth2_overrides": overrides,
        "halving_evals": halving_evals,
        "depth2_evals": depth2_evals,
        "total_evals": total_evals,
        "policy_view_rows": policy_view_rows,
        "infoset_groups": infoset_groups,
        "infoset_shared_decisions": infoset_shared,
        "rows": rows,
    }


def run_paired_duel(
    make_baseline: Callable[[int], object],
    make_candidate: Callable[[int], object],
    seeds: Sequence[int],
    *,
    shared_prepare: bool = True,
) -> dict:
    """Run seat-swapped paired deals comparing ``make_candidate`` against ``make_baseline``.

    Refuses to publish an aggregate delta if any candidate decision records an
    unexpected depth-2 fault.
    """
    paired_deltas: list[float] = []
    deal_rows: list[dict] = []
    cand_decisions = 0
    cand_overrides = 0
    cand_depth2_applied = 0
    cand_depth2_errors = 0
    cand_halving_evals = 0
    cand_depth2_evals = 0
    cand_total_evals = 0
    cand_policy_view_rows = 0
    cand_seconds = 0.0
    total_seconds = 0.0

    for seed in seeds:
        prepared_game = None
        if shared_prepare:
            base_game = Game(rng=random.Random(int(seed)))
            prep_policies = [make_baseline(int(seed) * 10 + s) for s in range(4)]
            prepare_round(base_game, prep_policies)
            prepared_game = base_game

        pair_scores: list[float] = []
        for swap in (0, 1):
            policies = [
                make_candidate(int(seed) * 10 + s)
                if (s % 2) == swap
                else make_baseline(int(seed) * 10 + s)
                for s in range(4)
            ]
            t0 = time.perf_counter()
            if prepared_game is not None:
                game = copy.deepcopy(prepared_game)
                play_prepared_round(game, policies)
            else:
                game = Game(rng=random.Random(int(seed)))
                play_round(game, policies)
            elapsed = time.perf_counter() - t0
            total_seconds += elapsed
            signed = _round_signed_level_for_seat(game.round, swap)
            pair_scores.append(signed)

            for s in range(4):
                totals = getattr(policies[s], "_gumbel_totals", None)
                if (s % 2) == swap and isinstance(totals, dict):
                    cand_decisions += int(totals.get("applied", 0))
                    cand_overrides += int(totals.get("depth2_overrides", 0))
                    cand_depth2_applied += int(totals.get("depth2_applied", 0))
                    cand_depth2_errors += int(totals.get("depth2_errors", 0))
                    cand_halving_evals += int(totals.get("halving_evals", 0))
                    cand_depth2_evals += int(totals.get("depth2_evals", 0))
                    cand_total_evals += int(totals.get("total_evals", 0))
                    cand_policy_view_rows += int(totals.get("policy_view_rows", 0))
                    cand_seconds += float(totals.get("seconds", 0.0))

        deal_delta = 0.5 * (pair_scores[0] + pair_scores[1])
        paired_deltas.append(deal_delta)
        deal_rows.append({
            "seed": int(seed),
            "cand_even_level": pair_scores[0],
            "cand_odd_level": pair_scores[1],
            "paired_delta": deal_delta,
        })

    if cand_depth2_errors > 0:
        raise RuntimeError(
            f"refusing to publish paired duel summary with {cand_depth2_errors} depth-2 faults"
        )

    arr = np.asarray(paired_deltas, dtype=np.float64)
    n = len(arr)
    mean = float(arr.mean()) if n else 0.0
    se = float(arr.std(ddof=1) / math.sqrt(n)) if n >= 2 else math.inf
    ci95_lo = mean - 1.96 * se if math.isfinite(se) else math.nan
    ci95_hi = mean + 1.96 * se if math.isfinite(se) else math.nan
    lb80 = mean - 0.8416212335729143 * se if math.isfinite(se) else math.nan
    return {
        "deals": n,
        "rounds": 2 * n,
        "faults": cand_depth2_errors,
        "mean_paired_delta": mean,
        "se": se,
        "ci95": [ci95_lo, ci95_hi],
        "lb80": lb80,
        "cand_decisions_sampled": cand_decisions,
        "cand_depth2_applied": cand_depth2_applied,
        "cand_depth2_overrides": cand_overrides,
        "cand_halving_evals": cand_halving_evals,
        "cand_depth2_evals": cand_depth2_evals,
        "cand_total_evals": cand_total_evals,
        "cand_policy_view_rows": cand_policy_view_rows,
        "cand_seconds": cand_seconds,
        "total_wall_seconds": total_seconds,
        "deal_rows": deal_rows,
    }


def _build_served_factories(args, gumbel_cfg: GumbelPUCTConfig):
    mappings = {}
    for item in args.map:
        if "=" not in item:
            raise ValueError(f"expected --map VOLUME=LOCAL, got {item!r}")
        k, v = item.split("=", 1)
        mappings[k] = v
    env = served_config.served_env(
        fly_toml=args.fly_toml,
        mappings=mappings,
        overrides=args.override,
    )

    def make_base(seed: int):
        _, bot = served_config.build_served_bot(env, seed=seed)
        return bot

    def make_cand(seed: int):
        return wrap_with_gumbel_puct(make_base(seed), gumbel_cfg)

    return make_base, make_cand


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deals", type=int, default=20, help="Number of paired deals (2 rounds each)")
    parser.add_argument("--seed-start", type=int, default=2990000000, help="Starting deal seed")
    parser.add_argument("--fly-toml", type=str, default=None, help="Path to fly.toml")
    parser.add_argument("--map", action="append", default=[], help="Volume mapping VOLUME=LOCAL")
    parser.add_argument("--override", action="append", default=[],
                        help="Optional named served_config overrides (default: served fly.toml budgets)")
    parser.add_argument("--initial-k", type=int, default=16)
    parser.add_argument("--world-stages", type=_parse_int_tuple, default=(16, 16, 32))
    parser.add_argument("--keep-counts", type=_parse_int_tuple, default=(8, 4, 2))
    parser.add_argument("--depth2-worlds", type=int, default=32)
    parser.add_argument("--depth2-root-k", type=int, default=4)
    parser.add_argument("--depth2-view-worlds", type=int, default=4)
    parser.add_argument("--no-depth2", action="store_true")
    parser.add_argument("--no-shared-prepare", action="store_true")
    parser.add_argument("--zmin", type=float, default=0.0)
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON summary output path")
    args = parser.parse_args(argv)

    cfg = GumbelPUCTConfig(
        initial_k=args.initial_k,
        world_stages=args.world_stages,
        keep_counts=args.keep_counts,
        depth2_enabled=not args.no_depth2,
        depth2_worlds=args.depth2_worlds,
        depth2_root_k=args.depth2_root_k,
        depth2_view_worlds=args.depth2_view_worlds,
        zmin=args.zmin,
        fail_closed=True,
    )
    make_base, make_cand = _build_served_factories(args, cfg)
    seeds = [args.seed_start + i for i in range(args.deals)]
    result = run_paired_duel(
        make_base,
        make_cand,
        seeds,
        shared_prepare=not args.no_shared_prepare,
    )
    result["config"] = {
        "initial_k": cfg.initial_k,
        "world_stages": list(cfg.world_stages),
        "keep_counts": list(cfg.keep_counts),
        "depth2_enabled": cfg.depth2_enabled,
        "depth2_worlds": cfg.depth2_worlds,
        "depth2_root_k": cfg.depth2_root_k,
        "depth2_view_worlds": cfg.depth2_view_worlds,
        "zmin": cfg.zmin,
        "overrides": list(args.override),
    }
    print(
        f"Paired Gumbel-PUCT vs baseline ({result['deals']} deals / {result['rounds']} rounds): "
        f"delta={result['mean_paired_delta']:+.4f} +/- {result['se']:.4f} "
        f"(LB80={result['lb80']:+.4f}, 95% CI=[{result['ci95'][0]:+.4f}, {result['ci95'][1]:+.4f}], "
        f"evals={result['cand_total_evals']} [halving={result['cand_halving_evals']}, "
        f"depth2={result['cand_depth2_evals']}], view_rows={result['cand_policy_view_rows']})"
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
