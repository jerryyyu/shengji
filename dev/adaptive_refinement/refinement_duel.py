"""Capture and score pinned, rank-mixed Mini DEV duel tapes for Adaptive Refinement."""
from __future__ import annotations

import argparse
from collections.abc import Iterable
import json
import os
from pathlib import Path
from typing import Any

import numpy as np

from dev.adaptive_refinement.bot import wrap_with_adaptive_refinement
from dev.adaptive_refinement.refinement import ARMS, SCHEMA, arm_config, validate_tape_identity
from dev.s175 import screen_duel
from dev.s198 import role_replacements as matched
from shengji import releases, seeds
from shengji.engine import fast, rules_profile
from shengji.train.seed_clearance import key_for_seed

DEALS = 1_000
PLAY_CAP = 300
MIN_MEAN = 0.015
MAX_P90_GAP = 0.5
_TELEMETRY = (
    "decisions",
    "applied",
    "triggered",
    "winner_changed",
    "extra_worlds",
    "extra_evals",
    "cached_proposal_draws",
    "fallback_world_draws",
    "lead_confirm_attempted",
    "lead_confirm_completed",
    "lead_confirm_applied",
    "lead_confirm_independent_worlds",
    "soft_stops",
    "errors",
    "fallbacks",
)


class Candidate:
    def __init__(self, baseline: Any, arm: str) -> None:  # noqa: ANN401
        self.baseline = baseline
        self.env = baseline.env
        self.arm = arm
        self.bots: list[Any] = []

    def make(self, seed: int) -> Any:  # noqa: ANN401
        bot = wrap_with_adaptive_refinement(self.baseline.make(seed), arm_config(self.arm))
        self.bots.append(bot)
        return bot

    def take_telemetry(self) -> dict[str, int]:
        totals = dict.fromkeys(_TELEMETRY, 0)
        for bot in self.bots:
            bot_totals = getattr(bot, "_ref_totals", None) or {}
            for key in _TELEMETRY:
                totals[key] += int(bot_totals.get(key, 0))
        self.bots.clear()
        return totals


def _row(arm: str, seed: int, seed0: int, *, baseline: Any, policy: dict[str, Any]) -> dict[str, Any]:  # noqa: ANN401
    candidate = Candidate(baseline, arm)
    mirrors = [
        matched.play_mirror(
            seed, seed0, mirror, baseline, candidate,
            rules=rules_profile.R50_SERVED, play_cap=PLAY_CAP,
        )
        for mirror in (0, 1)
    ]
    return {
        "schema": SCHEMA,
        "arm": arm,
        "seed": seed,
        "seed0": seed0,
        "release_sha256": policy["manifest_sha256"],
        "mirrors": mirrors,
        "candidate": candidate.take_telemetry(),
    }


def _valid_telemetry(telemetry: Any, *, arm: str, observed: int) -> bool:  # noqa: ANN401
    if not isinstance(telemetry, dict) or set(telemetry) != set(_TELEMETRY):
        return False
    if any(type(n) is not int or n < 0 for n in telemetry.values()):
        return False
    counts_ok = (
        telemetry["decisions"] == observed
        and telemetry["triggered"] <= telemetry["applied"] <= observed
        and telemetry["winner_changed"] <= telemetry["triggered"]
    )
    confirm_ok = (
        telemetry["lead_confirm_applied"]
        <= telemetry["lead_confirm_completed"]
        <= telemetry["lead_confirm_attempted"]
    )
    faults_ok = not telemetry["errors"] and not telemetry["fallbacks"]
    arm_ok = arm != "contender_w256" or not (
        telemetry["lead_confirm_attempted"]
        or telemetry["lead_confirm_completed"]
        or telemetry["lead_confirm_applied"]
    )
    return counts_ok and confirm_ok and faults_ok and arm_ok


def _validate(row: dict[str, Any], arm: str, seed: int, *, seed0: int, policy: dict[str, Any]) -> list[dict[str, Any]]:
    validate_tape_identity(row, arm, seed, seed0=seed0, policy=policy)
    mirrors = matched.validate_mirrors(seed, seed0, row.get("mirrors"), {"ex": policy, "def": policy})
    if any(mirror["deal_key"] != key_for_seed(seed) for mirror in mirrors):
        raise ValueError(f"seed {seed}: deal differs from the reserved generator")
    if any(mirror.get("play_cap") != PLAY_CAP for mirror in mirrors):
        raise ValueError(f"seed {seed}: wrong play cap")
    observed = sum(play[0] == "ex" for mirror in mirrors for play in mirror["plays"])
    if not _valid_telemetry(row.get("candidate"), arm=arm, observed=observed):
        raise ValueError(f"seed {seed}: invalid adaptive-refinement telemetry or fault evidence")
    return mirrors


def summarize(
    slots: Iterable[dict[str, Any]],
    arm: str,
    seed0: int,
    *,
    deals: int,
    policy: dict[str, Any],
) -> dict[str, Any]:
    deltas, baseline, candidate = [], [], []
    totals = dict.fromkeys(_TELEMETRY, 0)
    for seed, row in zip(range(seed0, seed0 + deals), slots, strict=True):
        mirrors = _validate(row, arm, seed, seed0=seed0, policy=policy)
        deltas.append(sum(mirror["ex_levels"] for mirror in mirrors) / 2.0)
        for mirror in mirrors:
            for side, _, _, _, seconds in mirror["plays"]:
                (candidate if side == "ex" else baseline).append(seconds)
        for key in _TELEMETRY:
            totals[key] += row["candidate"][key]
    if not totals["applied"] or not totals["triggered"] or not totals["extra_worlds"]:
        raise ValueError("candidate did not exercise its required contender refinement stage")
    if arm == "contender_w256_lcc32" and not totals["lead_confirm_completed"]:
        raise ValueError("contender_w256_lcc32 did not complete a held-out lead confirmation batch")
    levels = screen_duel.readout.boot(deltas)
    base_p90, cand_p90 = (float(np.quantile(samples, 0.9)) for samples in (baseline, candidate))
    passed = (
        levels["mean"] >= MIN_MEAN
        and levels["lb80"] > 0.0
        and cand_p90 <= base_p90 + MAX_P90_GAP
    )
    return {
        "arm": arm,
        "deals": deals,
        "levels": levels,
        "baseline_p90_seconds": base_p90,
        "candidate_p90_seconds": cand_p90,
        "telemetry": totals,
        "dev_pass": passed if deals == DEALS else None,
    }


def capture(
    arm: str,
    seed_range: tuple[int, int, int],
    *,
    baseline: Any,  # noqa: ANN401
    policy: dict[str, Any],
    out: Path,
) -> None:
    seed0, start, count = seed_range
    with out.open("xb") as tape:
        for seed in range(start, start + count):
            row = _row(arm, seed, seed0, baseline=baseline, policy=policy)
            _validate(row, arm, seed, seed0=seed0, policy=policy)
            tape.write((json.dumps(row, allow_nan=False, sort_keys=True) + "\n").encode())
            tape.flush()
            os.fsync(tape.fileno())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("mode", choices=("capture", "read"))
    parser.add_argument("--arm", choices=ARMS, required=True)
    parser.add_argument("--window", required=True)
    parser.add_argument("--registry", type=Path, default=seeds.DEFAULT_REGISTRY)
    parser.add_argument("--start", type=int, help="first seed in the chunk")
    parser.add_argument("--count", type=int)
    parser.add_argument("--package-dir", action="append", type=Path)
    parser.add_argument("--tape", type=Path, required=True)
    parser.add_argument("--tape-sha256")
    args = parser.parse_args(argv)
    if args.mode == "capture" and not fast.ENABLED:
        raise ValueError("capture requires the compiled engine (SHENGJI_FAST=1)")
    seed0, length = matched.window_bounds(args.window, args.registry)
    if length < DEALS:
        raise ValueError(f"{args.window}: needs at least {DEALS} reserved seeds")
    policy = releases.manifest_for("55")
    if args.mode == "capture":
        if args.start is None or args.count is None or args.count < 1:
            raise ValueError("capture requires --start and positive --count")
        if not (seed0 <= args.start and args.start + args.count <= seed0 + DEALS):
            raise ValueError("chunk outside the reserved window")
        baseline = matched.baseline_factory(policy, args.package_dir or [])
        capture(args.arm, (seed0, args.start, args.count), baseline=baseline, policy=policy, out=args.tape)
        return 0
    if not args.tape_sha256:
        raise ValueError("read requires --tape-sha256")
    if matched.sha256_file(args.tape) != args.tape_sha256:
        raise ValueError(f"{args.tape}: sha256 differs from --tape-sha256")
    rows = [json.loads(line) for line in args.tape.read_text().splitlines() if line]
    print(json.dumps(summarize(rows, args.arm, seed0, deals=len(rows), policy=policy), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
