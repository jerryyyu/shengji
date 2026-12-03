"""Seat-swapped paired DEV duel runner: Paired-Ensemble Gumbel-PUCT vs served baseline.

Runs matched deal pairs (each seed played twice with teams swapped) so deal luck
cancels exactly, and reports paired signed level delta, standard error, 95% CI,
LB80, override rate, and latency/evaluation telemetry.

Example (using a local copy of the served R55 packages):

    python -m dev.gumbel_puct.eval_duel \\
        --deals 40 --seed-start 2990000000 \\
        --map /app/models/pv.npz=/path/to/pv.npz \\
        --initial-k 16 --world-stages 16,16,32 --keep-counts 8,4,2 \\
        --depth2-worlds 32 --out /tmp/gumbel_puct_dev.json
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


def run_paired_duel(
    make_baseline: Callable[[int], object],
    make_candidate: Callable[[int], object],
    seeds: Sequence[int],
    *,
    shared_prepare: bool = True,
) -> dict:
    """Run seat-swapped paired deals comparing ``make_candidate`` against ``make_baseline``.

    For each seed, plays one round with candidate on seats ``(0, 2)`` and one
    round with candidate on seats ``(1, 3)`` using identical cards, dealer, and
    team levels.  When ``shared_prepare`` is True, declare and bury run once
    with the baseline policies so play-search differences are isolated cleanly.
    """
    paired_deltas: list[float] = []
    deal_rows: list[dict] = []
    cand_decisions = 0
    cand_overrides = 0
    cand_depth2_applied = 0
    cand_leaf_evals = 0
    cand_depth2_evals = 0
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
                    cand_leaf_evals += int(totals.get("leaf_evals", 0))
                    cand_depth2_evals += int(totals.get("depth2_evals", 0))
                    cand_seconds += float(totals.get("seconds", 0.0))

        deal_delta = 0.5 * (pair_scores[0] + pair_scores[1])
        paired_deltas.append(deal_delta)
        deal_rows.append({
            "seed": int(seed),
            "cand_even_level": pair_scores[0],
            "cand_odd_level": pair_scores[1],
            "paired_delta": deal_delta,
        })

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
        "mean_paired_delta": mean,
        "se": se,
        "ci95": [ci95_lo, ci95_hi],
        "lb80": lb80,
        "cand_decisions_sampled": cand_decisions,
        "cand_depth2_applied": cand_depth2_applied,
        "cand_depth2_overrides": cand_overrides,
        "cand_leaf_evals": cand_leaf_evals,
        "cand_depth2_evals": cand_depth2_evals,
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
    parser.add_argument("--override", action="append", default=["teacher-unbudgeted"],
                        help="Named served_config overrides")
    parser.add_argument("--initial-k", type=int, default=16)
    parser.add_argument("--world-stages", type=_parse_int_tuple, default=(16, 16, 32))
    parser.add_argument("--keep-counts", type=_parse_int_tuple, default=(8, 4, 2))
    parser.add_argument("--depth2-worlds", type=int, default=32)
    parser.add_argument("--depth2-root-k", type=int, default=4)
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
        zmin=args.zmin,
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
        "zmin": cfg.zmin,
    }
    print(
        f"Paired Gumbel-PUCT vs baseline ({result['deals']} deals / {result['rounds']} rounds): "
        f"delta={result['mean_paired_delta']:+.4f} +/- {result['se']:.4f} "
        f"(LB80={result['lb80']:+.4f}, 95% CI=[{result['ci95'][0]:+.4f}, {result['ci95'][1]:+.4f}])"
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
