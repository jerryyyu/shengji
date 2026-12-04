"""Record opt-in S179 deals with only the belief preparation clock advancing.

For the paired host run, record the idle and loaded arms against the same
reviewed source, pins and seed block. The supervisor supplies and verifies
the host load. Use the same --host for both arms and supply the loaded arm's
--worker-pid values and common command-line --worker-token after its load has
stabilized. The reader requires evidence before and after each deal. The
recorder measures elapsed time inside instrumented proposal preparation.
A one-deal fixture substitutes 10 ms and 270 ms preparation clocks without
creating host load.
"""
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from itertools import count
import json
import math
from pathlib import Path
import re
import subprocess
import time

from dev.s177 import off_identity
from dev.s179 import load_witness
from dev.s179.decision_trace import HEX_DIGEST, capture_deal, check_trace
from dev.s179.flag_off import FLAG, MIN_DEALS, capture_modules

SCHEMA = "s179-contention-v1"
ARMS = ("idle", "loaded")
WALL_CLOCK = "preparation-only"
FIXTURE_CLOCK = "fixed-preparation-fixture"


def _fixture_clock(arm):
    ticks = count()
    seconds = {"idle": 0.010, "loaded": 0.270}[arm]

    def clock():
        tick = next(ticks)
        return tick // 2 + (seconds if tick % 2 else 0)

    return clock


def _preparation_stats(tape):
    samples = tape.get("preparation")
    rows = tape["decision_trace"]
    if not isinstance(samples, list) or len(samples) != len(rows):
        raise ValueError("missing preparation timings")
    stats = Counter()
    for sample, row in zip(samples, rows, strict=True):
        kind = row["kind"]
        required = kind in ("bury", "play") and row["calls"].get("model.marginals")
        if sample is None:
            if required:
                raise ValueError(f"{kind}: missing belief preparation timing")
            continue
        if not required or not isinstance(sample, dict) or sample.keys() != {"ms", "slow"}:
            raise ValueError("unexpected belief preparation timing")
        ms, slow = sample.get("ms"), sample.get("slow")
        if (type(ms) not in (int, float) or not math.isfinite(ms) or ms < 0
                or type(slow) is not int or slow not in (0, 1)):
            raise ValueError(f"{kind}: invalid belief preparation timing")
        stats[f"{kind}_timed"] += 1
        stats[f"{kind}_slow"] += slow
        stats[f"{kind}_max_ms"] = max(stats[f"{kind}_max_ms"], ms)
    if not stats["bury_timed"] or not stats["play_timed"]:
        raise ValueError("capture needs both bury and play belief preparations")
    return stats


def record(out, source, head, arm, seed0, deals, inputs, *, fixture=False, host=None, worker_pids=(),
           worker_token=None):
    if seed0 < 0 or deals < 1 or (fixture and deals != 1):
        raise ValueError("record requires a nonnegative seed and one deal in fixture mode")
    if fixture:
        if host is not None or worker_pids or worker_token is not None:
            raise ValueError("fixture does not accept a physical host or load workers")
        scope = None
    elif not host:
        raise ValueError("measured capture requires the expected host")
    else:
        scope = load_witness.describe(host, arm, worker_pids, worker_token)
    off_identity._source(source, head)
    census, pv_search_policy = capture_modules(source)
    from shengji import releases

    env = census.served_env(inputs, overrides=("bwpt",))
    side = census.Side(env)
    if env[FLAG] != "1" or side.make(0).belief_prep_telemetry is not True:
        raise ValueError("the served factory did not enable preparation telemetry")
    packages = {name: entry["sha256"] for name, entry in releases.load(census.RELEASE)["packages"].items()}
    header = dict(schema=SCHEMA, head=head, arm=arm, seed0=seed0, deals=deals, release=census.RELEASE,
                  packages=packages, policy=side.name, clock=FIXTURE_CLOCK if fixture else WALL_CLOCK)
    if scope is not None:
        header["load"] = scope
    clock = _fixture_clock(arm) if fixture else time.perf_counter
    last = None
    with out.open("x") as stream:
        print(off_identity._canonical(header), file=stream, flush=True)
        for seed in range(seed0, seed0 + deals):
            if scope is not None:
                before = load_witness.sample(scope)
            tape = capture_deal(census, side, pv_search_policy.PVSearchBot, seed, seed0,
                                preparation_clock=clock)
            if scope is not None:
                tape["load"] = {"before": before, "after": load_witness.sample(scope)}
                last = load_witness.check_window(tape["load"], scope, arm, last)
            _preparation_stats(tape)
            print(off_identity._canonical(tape), file=stream, flush=True)


def compare(idle, loaded, head, *, fixture=False, host=None):
    if not re.fullmatch("[0-9a-f]{40}", head):
        raise ValueError("comparison requires the exact gameplay head")
    streams = (idle, loaded)
    headers = [json.loads(stream.readline()) for stream in streams]
    clock = FIXTURE_CLOCK if fixture else WALL_CLOCK
    for header, arm in zip(headers, ARMS, strict=True):
        if not isinstance(header, dict):
            raise ValueError("capture header must be an object")
        if (header["schema"], header["release"], header["head"], header["arm"], header["clock"]) != (
                SCHEMA, 55, head, arm, clock):
            raise ValueError("capture arm, source or clock does not match the requested comparison")
        packages = header["packages"]
        if (not isinstance(packages, dict) or not packages
                or any(not isinstance(pin, str) or not HEX_DIGEST.fullmatch(pin) for pin in packages.values())):
            raise ValueError("capture needs package pins")
    if fixture:
        if host is not None or any("load" in header for header in headers):
            raise ValueError("fixture cannot carry physical host load evidence")
        load_scopes = None
    elif not host:
        raise ValueError("measured comparison requires the expected host")
    else:
        load_scopes = {arm: header.get("load") for header, arm in zip(headers, ARMS, strict=True)}
        for arm, load in load_scopes.items():
            load_witness.check_scope(load, host, arm)
        left_load, right_load = load_scopes.values()
        if any(left_load[key] != right_load[key] for key in ("schema", "host", "boot", "cpus", "uid")):
            raise ValueError("load captures need the same protocol, host, boot, CPU capacity and operator")
    scope = ("seed0", "deals", "policy", "packages")
    left, right = headers
    if any(left[key] != right[key] for key in scope):
        raise ValueError("capture scopes disagree")
    start, deals = left["seed0"], left["deals"]
    if type(start) is not int or start < 0 or type(deals) is not int:
        raise ValueError("invalid capture cohort")
    if (fixture and deals != 1) or (not fixture and deals < MIN_DEALS):
        raise ValueError("comparison requires one fixture deal or at least 160 measured deals")
    totals = {arm: Counter() for arm in ARMS}
    deal_digests = {}
    seen_decks = set()
    searches = 0
    load_starts, load_ends = {}, {}
    load_ranges = {arm: {} for arm in ARMS}
    load_digests = {arm: sha256() for arm in ARMS}
    for seed in range(start, start + deals):
        normalized = []
        for stream, arm in zip(streams, ARMS, strict=True):
            line = stream.readline()
            if not line:
                raise ValueError(f"{arm}: missing capture row at seed {seed}")
            tape = json.loads(line)
            searched = off_identity._check_tape(tape, seed)
            if any(row["fallback"] for row in tape["plays"]):
                raise ValueError(f"{arm}: a play fell back with its budget lifted")
            check_trace(tape)
            for key, value in _preparation_stats(tape).items():
                if key.endswith("_max_ms"):
                    totals[arm][key] = max(totals[arm][key], value)
                else:
                    totals[arm][key] += value
            del tape["preparation"]
            if load_scopes is None:
                if "load" in tape:
                    raise ValueError("fixture cannot carry a physical host load window")
            else:
                window = tape.pop("load", None)
                load_ends[arm] = load_witness.check_window(window, load_scopes[arm], arm, load_ends.get(arm))
                load_starts.setdefault(arm, window["before"]["monotonic_ns"])
                metrics = ("load1", "load5") if load_scopes[arm]["schema"] == load_witness.SCHEMA else ("load1",)
                for metric in metrics:
                    loads = [row[metric] for row in window.values()]
                    low, high = load_ranges[arm].get(metric, (math.inf, 0))
                    load_ranges[arm][metric] = (min(low, *loads), max(high, *loads))
                evidence = off_identity._canonical([seed, tape["deal_key"], window])
                load_digests[arm].update(evidence.encode() + b"\n")
            normalized.append(tape)
        a, b = normalized
        if a["deal_key"] in seen_decks:
            raise ValueError(f"duplicate deal key at seed {seed}")
        seen_decks.add(a["deal_key"])
        digest = off_identity._digest(a)
        if digest != off_identity._digest(b):
            raise ValueError(f"seed {seed}: gameplay, record or model/world identity failed")
        deal_digests[str(seed)] = digest
        searches += searched
    if any(stream.readline() for stream in streams):
        raise ValueError("capture exceeds the declared cohort")
    for kind in ("bury", "play"):
        timed = f"{kind}_timed"
        slow = f"{kind}_slow"
        if totals["idle"][timed] != totals["loaded"][timed]:
            raise ValueError(f"{kind}: timed-decision coverage differs by arm")
        if fixture and (totals["idle"][slow] or totals["loaded"][slow] != totals["loaded"][timed]):
            raise ValueError(f"{kind}: fixture did not exercise both sides of the slow threshold")
    result = dict(verdict="IDENTICAL", fixture=fixture, deals=deals, searched_plays=searches,
                  preparation=totals, deal_sha256=deal_digests,
                  cohort_sha256=off_identity._digest(dict(headers=headers, deal_sha256=deal_digests)))
    if load_scopes is not None:
        if all(load_starts[arm] < load_ends[other]["monotonic_ns"] for arm, other in (ARMS, ARMS[::-1])):
            raise ValueError("idle and loaded capture windows overlap")
        result["host_load"] = {arm: dict(host=host, cpus=load_scopes[arm]["cpus"],
                                        workers=len(load_scopes[arm]["worker_pids"]),
                                        windows_sha256=load_digests[arm].hexdigest(),
                                        **{f"{metric}_{stat}": value for metric, bounds in load_ranges[arm].items()
                                           for stat, value in zip(("min", "max"), bounds, strict=True)}) for arm in ARMS}
        if load_scopes["loaded"]["schema"] == load_witness.SCHEMA:
            result["host_load_schema"] = load_witness.SCHEMA
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    capture = modes.add_parser("record")
    capture.add_argument("--source", type=Path, required=True)
    capture.add_argument("--head", required=True)
    capture.add_argument("--arm", choices=ARMS, required=True)
    capture.add_argument("--seed0", type=int, required=True)
    capture.add_argument("--deals", type=int, required=True)
    capture.add_argument("--inputs", type=Path, action="append", required=True)
    capture.add_argument("--out", type=Path, required=True)
    capture.add_argument("--worker-pid", type=int, action="append", default=[])
    capture.add_argument("--worker-token")
    check = modes.add_parser("compare")
    check.add_argument("--idle", type=Path, required=True)
    check.add_argument("--loaded", type=Path, required=True)
    check.add_argument("--head", required=True)
    for mode in (capture, check):
        mode.add_argument("--fixture", action="store_true")
        mode.add_argument("--host")
    args = parser.parse_args()
    try:
        if args.mode == "record":
            record(args.out, args.source.resolve(), args.head, args.arm, args.seed0, args.deals, args.inputs,
                   fixture=args.fixture, host=args.host, worker_pids=args.worker_pid,
                   worker_token=args.worker_token)
        else:
            with args.idle.open() as idle, args.loaded.open() as loaded:
                print(json.dumps(compare(idle, loaded, args.head, fixture=args.fixture, host=args.host)))
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"REFUSED: {exc}\n")


if __name__ == "__main__":
    main()
