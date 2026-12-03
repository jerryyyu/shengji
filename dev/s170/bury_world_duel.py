"""S207 paired Mini DEV for unified bury at 32 and 256 model worlds."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path

import arms
import duel
import readout
from dev.s198 import role_replacements as matched
from shengji import seeds
from shengji.engine import fast, rules_profile
from shengji.eval import served_config
from shengji.train.pv_search_policy import pv_env_recipe
from shengji.train.seed_clearance import key_for_seed

WORLDS = {"B32": 32, "B256": 256}
KIND = "s207-bury-worlds-v1"
DEALS = 1_000
MAX_CANDIDATES = 64
MAX_BURY_SECONDS = 3
MIN_MEAN = 0.01
WORLD_ENV = "SHENGJI_PV_BURY_MODEL_WORLDS"


def expected_names(arm):
    if arm not in WORLDS:
        raise ValueError(f"unknown S207 arm {arm!r}")
    names = arms.expected_names("B")
    if arm == "B256":
        token = "-bwv-bbw-e191a6461fa8-"
        if names["ex"].count(token) != 1:
            raise ValueError("B256 name requires the reviewed R55 bury identity")
        names["ex"] = names["ex"].replace(token, "-bwv-bbw-da2abd1cacb8-")
    return names


def sides(arm, directories):
    baseline, candidate, _ = arms.side_envs("B", directories)
    if arm == "B256":
        candidate[WORLD_ENV] = str(WORLDS[arm])
        candidate["SHENGJI_BOT"] = served_config.registry_name(candidate)
    names = expected_names(arm)
    for side, env, worlds in (("def", baseline, WORLDS["B32"]), ("ex", candidate, WORLDS[arm])):
        recipe = pv_env_recipe(env)
        if (env["SHENGJI_BOT"] != names[side] or recipe["bury_config"].model_worlds != worlds
                or recipe["bury_wide_k"] != MAX_CANDIDATES
                or recipe["bury_serving_budget_seconds"] != MAX_BURY_SECONDS):
            raise ValueError(f"{side}: wrong S207 policy, candidate cap, model worlds or bury budget")
    return duel.Side(baseline), duel.Side(candidate)


def _validate_work(mirrors, arm, seed, seed0):
    deck = key_for_seed(seed)
    kind, rank, banker = duel.round_plan(seed - seed0)
    for mirror in mirrors:
        if (mirror["deal_key"] != deck
                or (mirror["round_kind"], mirror["trump_rank"], mirror["planned_banker"]) != (kind, rank, banker)
                or (banker is not None and mirror["banker"] != banker)):
            raise ValueError(f"seed {seed}: wrong deck or round plan")
        bury = mirror["bury"]
        worlds = WORLDS[arm] if bury["side"] == "ex" else WORLDS["B32"]
        work = bury["receipt"].get("work", {})
        count = work.get("candidate_count")
        if (type(count) is not int or not 1 <= count <= MAX_CANDIDATES
                or any(type(work[key]) is not int or work[key] != worlds
                       for key in ("model_worlds", "sampled_model_worlds"))
                or any(type(work[key]) is not int or work[key] != 0
                       for key in ("belief_fallbacks", "leaf_fallbacks"))
                or bury["fallback_reason"] is not None
                or bury["receipt"].get("expected_rows") != count * worlds):
            raise ValueError(f"seed {seed}: incomplete or mismatched bury work")


def _checked_mirrors(slots, arm, seed0, deals, names, *, single_deal=False):
    # A single deal may have no admitted declaration on a side. Require
    # the denominators across the whole tape and reject every observed fault at capture.
    cohort = {side: Counter() for side in readout.SIDES} if single_deal else None
    check, mirrors = readout.validate_mirrors(
        slots, arm=arm, kind=KIND, seed0=seed0, deals=deals, names=names,
        sites={"bury"}, suffix=None, play_cap=arms.PLAY_CAP_SECONDS, cohort_counts=cohort,
    )
    if mirrors is None:
        raise ValueError(f"S207 evidence invalid: {check['reasons']}")
    if single_deal and any(counts[fault] for counts in check["counts"].values() for fault in readout.CEILINGS):
        raise ValueError(f"seed {seed0}: S207 arm recorded a fallback")
    return mirrors


def capture(arm, seed0, start, count, baseline, candidate, out):
    names = expected_names(arm)
    with out.open("x") as tape:
        for seed in range(start, start + count):
            mirrors = duel.play_deal(seed, seed0, baseline, candidate, arms.PLAY_CAP_SECONDS,
                                     record_deal=True)
            _validate_work(mirrors, arm, seed, seed0)
            row = dict(status="complete", arm=arm, kind=KIND, seed=seed, seed0=seed0,
                       names=dict(ex=names["ex"], defender=names["def"]), mirrors=mirrors)
            _checked_mirrors({seed: row}, arm, seed, 1, names, single_deal=True)
            print(json.dumps(row, sort_keys=True, allow_nan=False), file=tape, flush=True)
            os.fsync(tape.fileno())


def summarize(rows, arm, seed0, deals):
    slots = {}
    for seed, row in zip(range(seed0, seed0 + deals), rows, strict=True):
        if (type(row.get("seed")) is not int or row["seed"] != seed
                or type(row.get("seed0")) is not int or row["seed0"] != seed0):
            raise ValueError("timing tape differs from the ordered S207 reservation")
        _validate_work(row["mirrors"], arm, seed, seed0)
        slots[seed] = row
    mirrors = _checked_mirrors(slots, arm, seed0, deals, expected_names(arm))
    samples = {side: [] for side in readout.SIDES}
    for _, mirror in mirrors:
        bury = mirror["bury"]
        samples[bury["side"]].append(bury["seconds"])
    if not all(samples.values()):
        raise ValueError("S207 requires bury timings on each side")
    ex_p99 = readout.latency(samples["ex"])["p99"]
    def_p99 = readout.latency(samples["def"])["p99"]
    levels = readout.boot([sum(m["ex_levels"] for m in row["mirrors"]) / 2 for row in slots.values()])
    passed = levels["mean"] >= MIN_MEAN and levels["lb80"] > 0 and ex_p99 <= MAX_BURY_SECONDS
    return dict(arm=arm, deals=deals, model_worlds=WORLDS[arm], levels=levels,
                ex_bury_p99_seconds=ex_p99, def_bury_p99_seconds=def_p99,
                dev_pass=passed if deals == DEALS else None)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("mode", choices=("capture", "read"))
    parser.add_argument("--arm", choices=WORLDS, required=True)
    parser.add_argument("--window", required=True)
    parser.add_argument("--registry", type=Path, default=seeds.DEFAULT_REGISTRY)
    parser.add_argument("--start", type=int)
    parser.add_argument("--count", type=int)
    parser.add_argument("--package-dir", action="append", type=Path)
    parser.add_argument("--tape", type=Path, required=True)
    parser.add_argument("--tape-sha256")
    args = parser.parse_args(argv)
    seed0, deals = matched.reservation(args.window, args.registry)
    if deals != DEALS:
        parser.error("S207 requires a registered 1,000-deal window")
    if args.mode == "capture":
        if (args.start is None or args.count is None or args.count <= 0 or args.start < seed0
                or args.start + args.count > seed0 + deals or not args.package_dir or args.tape_sha256):
            parser.error("capture requires a bounded chunk in the reservation and pinned packages")
        if not fast.is_active() or rules_profile.active() != rules_profile.DEFAULT:
            parser.error("capture requires the compiled engine and default rules")
        baseline, candidate = sides(args.arm, args.package_dir)
        capture(args.arm, seed0, args.start, args.count, baseline, candidate, args.tape)
    else:
        if any(v is not None for v in (args.start, args.count, args.package_dir)) or not args.tape_sha256:
            parser.error("read requires a complete digest-pinned tape")
        result = summarize(matched._pinned_slots(args.tape, args.tape_sha256), args.arm, seed0, deals)
        print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
