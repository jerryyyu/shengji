"""Capture and score pinned, rank-mixed Mini DEV duel tapes for Adaptive Refinement."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np

from dev.adaptive_refinement.bot import wrap_with_adaptive_refinement
from dev.adaptive_refinement.refinement import AdaptiveRefinementConfig
from dev.s175 import screen_duel
from dev.s198 import role_replacements as matched
from shengji import releases, seeds
from shengji.engine import fast, rules_profile
from shengji.train.seed_clearance import key_for_seed

SCHEMA = "adaptive-refinement-paired-duel-v1"
ARMS = ("contender_w256", "contender_w256_lcc32")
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
    "lead_confirm_applied",
    "lead_confirm_reused_worlds",
    "soft_stops",
    "errors",
    "fallbacks",
)


def arm_config(arm: str) -> AdaptiveRefinementConfig:
    if arm == "contender_w256":
        return AdaptiveRefinementConfig(lead_confirm_k=0, fail_closed=True)
    if arm == "contender_w256_lcc32":
        return AdaptiveRefinementConfig(lead_confirm_k=32, fail_closed=True)
    raise ValueError(f"unknown arm: {arm!r}")


class Candidate:
    def __init__(self, baseline, arm: str):
        self.baseline = baseline
        self.env = baseline.env
        self.arm = arm
        self.bots = []

    def make(self, seed: int):
        bot = wrap_with_adaptive_refinement(self.baseline.make(seed), arm_config(self.arm))
        self.bots.append(bot)
        return bot

    def telemetry(self) -> dict[str, int]:
        return {
            key: sum(int((bot._ref_totals or {}).get(key, 0)) for bot in self.bots)
            for key in _TELEMETRY
        }


def _baseline(directories):
    manifest = releases.load(55)
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, directory.resolve()))
    if set(paths) != set(manifest["packages"]):
        raise ValueError("all pinned R55 packages must be available locally")
    env = releases.local_env(manifest, paths)
    side = screen_duel.duel.Side(env)
    if side.make(0).serving_budget_seconds != 3:
        raise ValueError("adaptive refinement DEV duel requires R55's 3-second serving budget")
    return side


def _row(arm: str, seed: int, start: int, baseline, policy):
    candidate = Candidate(baseline, arm)
    mirrors = screen_duel.duel.play_deal(
        seed, start, baseline, candidate, PLAY_CAP, record_tricks=True, record_deal=True
    )
    return {
        "schema": SCHEMA,
        "arm": arm,
        "seed": seed,
        "seed0": start,
        "mirrors": mirrors,
        "release_sha256": policy["manifest_sha256"],
        "candidate": candidate.telemetry(),
    }


def _validate(row, arm: str, seed: int, seed0: int, policy):
    if (
        not isinstance(row, dict)
        or row.get("schema") != SCHEMA
        or row.get("arm") != arm
        or type(row.get("seed")) is not int
        or row["seed"] != seed
        or type(row.get("seed0")) is not int
        or row["seed0"] != seed0
        or row.get("release_sha256") != policy["manifest_sha256"]
    ):
        raise ValueError(f"seed {seed}: wrong adaptive-refinement tape identity")
    mirrors = matched.validate_mirrors(seed, seed0, row.get("mirrors"), {"ex": policy, "def": policy})
    if any(mirror["deal_key"] != key_for_seed(seed) for mirror in mirrors):
        raise ValueError(f"seed {seed}: deal differs from the reserved generator")
    if any(mirror.get("play_cap") != PLAY_CAP for mirror in mirrors):
        raise ValueError(f"seed {seed}: wrong play cap")
    observed = sum(play[0] == "ex" for mirror in mirrors for play in mirror["plays"])
    telemetry = row.get("candidate")
    if (
        not isinstance(telemetry, dict)
        or set(telemetry) != set(_TELEMETRY)
        or any(type(n) is not int or n < 0 for n in telemetry.values())
        or telemetry["decisions"] != observed
        or not telemetry["triggered"] <= telemetry["applied"] <= observed
        or telemetry["winner_changed"] > telemetry["triggered"]
        or telemetry["lead_confirm_applied"] > telemetry["lead_confirm_attempted"]
        or telemetry["errors"]
        or telemetry["fallbacks"]
        or (arm == "contender_w256" and (telemetry["lead_confirm_attempted"] or telemetry["lead_confirm_applied"]))
    ):
        raise ValueError(f"seed {seed}: invalid adaptive-refinement telemetry or fault evidence")
    return mirrors


def summarize(slots, arm: str, seed0: int, deals: int, policy):
    deltas, baseline, candidate = [], [], []
    totals = {key: 0 for key in _TELEMETRY}
    for seed, row in zip(range(seed0, seed0 + deals), slots, strict=True):
        mirrors = _validate(row, arm, seed, seed0, policy)
        deltas.append(sum(mirror["ex_levels"] for mirror in mirrors) / 2.0)
        for mirror in mirrors:
            for side, _, _, _, seconds in mirror["plays"]:
                (candidate if side == "ex" else baseline).append(seconds)
        for key in _TELEMETRY:
            totals[key] += row["candidate"][key]
    if not totals["applied"] or not totals["triggered"] or not totals["extra_worlds"]:
        raise ValueError("candidate did not exercise its required contender refinement stage")
    if arm == "contender_w256_lcc32" and not totals["lead_confirm_attempted"]:
        raise ValueError("contender_w256_lcc32 did not exercise held-out lead confirmation")
    levels = screen_duel.readout.boot(deltas)
    base_p90, cand_p90 = [float(np.quantile(samples, 0.9)) for samples in (baseline, candidate)]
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


def capture(arm: str, seed0: int, start: int, count: int, baseline, policy, out: Path):
    with out.open("xb") as tape:
        for seed in range(start, start + count):
            row = _row(arm, seed, seed0, baseline, policy)
            _validate(row, arm, seed, seed0, policy)
            tape.write((json.dumps(row, allow_nan=False, sort_keys=True) + "\n").encode())
            tape.flush()
            os.fsync(tape.fileno())


def main(argv=None):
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
    seed0, deals = matched.reservation(args.window, args.registry)
    if deals != DEALS:
        parser.error("adaptive-refinement DEV duel requires a reserved 1,000-deal window")
    policy = matched.load_policy(55)
    if args.mode == "capture":
        if (
            args.start is None
            or args.count is None
            or args.count <= 0
            or args.start < seed0
            or args.start + args.count > seed0 + deals
            or not args.package_dir
            or args.tape_sha256
        ):
            parser.error("capture requires a bounded chunk in the reservation and R55 package directories")
        if not fast.is_active() or rules_profile.active() != rules_profile.DEFAULT:
            parser.error("capture requires the compiled engine and default rules")
        capture(args.arm, seed0, args.start, args.count, _baseline(args.package_dir), policy, args.tape)
    else:
        if any(v is not None for v in (args.start, args.count, args.package_dir)) or not args.tape_sha256:
            parser.error("read requires one complete, digest-pinned arm tape")
        report = summarize(matched._pinned_slots(args.tape, args.tape_sha256), args.arm, seed0, deals, policy)
        print(json.dumps(report, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
