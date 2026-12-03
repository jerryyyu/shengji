"""Capture and score the pinned, rank-mixed S205 Mini duel tapes."""

import argparse
import json
import os
from pathlib import Path

import numpy as np

from dev.gumbel_puct.bot import wrap_with_gumbel_puct
from dev.gumbel_puct.search import GumbelPUCTConfig
from dev.s175 import screen_duel
from dev.s198 import role_replacements as matched
from shengji import releases, seeds
from shengji.engine import fast, rules_profile
from shengji.train.seed_clearance import key_for_seed

SCHEMA = "s205-paired-duel-v1"
ARMS = ("halving", "depth2")
DEALS = 1_000
PLAY_CAP = 300
MIN_MEAN = 0.015
MAX_P90_GAP = 0.5
_TELEMETRY = ("decisions", "applied", "depth2_applied", "depth2_errors", "fallbacks")


class Candidate:
    def __init__(self, baseline, arm):
        self.baseline = baseline
        self.env = baseline.env
        self.arm = arm
        self.bots = []

    def make(self, seed):
        recipe = GumbelPUCTConfig(depth2_enabled=self.arm == "depth2", fail_closed=True)
        bot = wrap_with_gumbel_puct(self.baseline.make(seed), recipe)
        self.bots.append(bot)
        return bot

    def telemetry(self):
        return {key: sum((bot._gumbel_totals or {}).get(key, 0) for bot in self.bots) for key in _TELEMETRY}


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
        raise ValueError("S205 requires R55's 3-second serving budget")
    return side


def _row(arm, seed, start, baseline, policy):
    candidate = Candidate(baseline, arm)
    mirrors = screen_duel.duel.play_deal(seed, start, baseline, candidate, PLAY_CAP,
                                         record_tricks=True, record_deal=True)
    return dict(schema=SCHEMA, arm=arm, seed=seed, seed0=start, mirrors=mirrors,
                release_sha256=policy["manifest_sha256"], candidate=candidate.telemetry())


def _validate(row, arm, seed, seed0, policy):
    if (not isinstance(row, dict) or row.get("schema") != SCHEMA or row.get("arm") != arm
            or type(row.get("seed")) is not int or row["seed"] != seed
            or type(row.get("seed0")) is not int or row["seed0"] != seed0
            or row.get("release_sha256") != policy["manifest_sha256"]):
        raise ValueError(f"seed {seed}: wrong S205 tape identity")
    mirrors = matched.validate_mirrors(seed, seed0, row.get("mirrors"), {"ex": policy, "def": policy})
    if any(mirror["deal_key"] != key_for_seed(seed) for mirror in mirrors):
        raise ValueError(f"seed {seed}: deal differs from the reserved generator")
    if any(mirror.get("play_cap") != PLAY_CAP for mirror in mirrors):
        raise ValueError(f"seed {seed}: wrong play cap")
    observed = sum(play[0] == "ex" for mirror in mirrors for play in mirror["plays"])
    telemetry = row.get("candidate")
    if (not isinstance(telemetry, dict) or set(telemetry) != set(_TELEMETRY)
            or any(type(n) is not int or n < 0 for n in telemetry.values())
            or telemetry["decisions"] != observed
            or not telemetry["depth2_applied"] <= telemetry["applied"] <= observed
            or telemetry["depth2_errors"] or telemetry["fallbacks"]
            or (arm == "halving" and telemetry["depth2_applied"])):
        raise ValueError(f"seed {seed}: invalid Gumbel application or fault evidence")
    return mirrors


def summarize(slots, arm, seed0, deals, policy):
    deltas, baseline, candidate = [], [], []
    applied = deep = 0
    for seed, row in zip(range(seed0, seed0 + deals), slots, strict=True):
        mirrors = _validate(row, arm, seed, seed0, policy)
        deltas.append(sum(mirror["ex_levels"] for mirror in mirrors) / 2)
        for mirror in mirrors:
            for side, _, _, _, seconds in mirror["plays"]:
                (candidate if side == "ex" else baseline).append(seconds)
        applied += row["candidate"]["applied"]
        deep += row["candidate"]["depth2_applied"]
    if not applied or (arm == "depth2" and not deep):
        raise ValueError("candidate did not exercise its required search stages")
    levels = screen_duel.readout.boot(deltas)
    base_p90, cand_p90 = [float(np.quantile(samples, .9)) for samples in (baseline, candidate)]
    passed = (levels["mean"] >= MIN_MEAN and levels["lb80"] > 0
              and cand_p90 <= base_p90 + MAX_P90_GAP)
    return dict(arm=arm, deals=deals, levels=levels, candidate_applications=applied,
                depth2_applications=deep, baseline_p90_seconds=base_p90,
                candidate_p90_seconds=cand_p90, dev_pass=passed if deals == DEALS else None)


def capture(arm, seed0, start, count, baseline, policy, out):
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
        parser.error("S205 requires the full reserved 1,000-deal window")
    policy = matched.load_policy(55)
    if args.mode == "capture":
        if (args.start is None or args.count is None or args.count <= 0 or args.start < seed0
                or args.start + args.count > seed0 + deals or not args.package_dir or args.tape_sha256):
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
