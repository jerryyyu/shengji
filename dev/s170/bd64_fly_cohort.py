"""Verify and pool the reserved RT5 A+ubv Fly timing shards."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
import re

from bd64_fly_admit import admit

PHASE = "rt5-cohort"
WINDOW = "s175-rt5-ubv-fly-paced-cohort"
SEED0 = 2_941_150_004
DEALS = 100
PACE = 6
MAX_SHARD_BYTES = 3 << 20
SPANS = tuple((start, min(6, DEALS - start)) for start in range(0, DEALS, 6))


def pinned_bytes(path, digest, limit):
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("expected SHA-256")
    with path.open("rb") as stream:
        payload = stream.read(limit + 1)
    if len(payload) > limit or sha256(payload).hexdigest() != digest:
        raise ValueError(f"size or digest differs: {path}")
    return payload


def freeze_map(inventory, bundle_sha, pair):
    machines = sorted(inventory, key=lambda guest: guest["id"])
    if len(machines) != len(SPANS) or len({guest["id"] for guest in machines}) != len(machines):
        raise ValueError("expected seventeen distinct Fly guests")
    for guest in machines:
        admit([guest], guest["id"])
    if not re.fullmatch(r"[0-9a-f]{64}", bundle_sha):
        raise ValueError("expected bundle SHA-256")
    return dict(window=WINDOW, seed0=SEED0, deals=DEALS, pace=PACE, bundle_sha256=bundle_sha,
                pair_sha256=sha256(pair).hexdigest(),
                spans=[dict(machine=guest["id"], start=start, count=count)
                       for guest, (start, count) in zip(machines, SPANS, strict=True)])


def load_map(path, digest):
    plan = json.loads(pinned_bytes(path, digest, 8192))
    spans = plan["spans"]
    if (plan.keys() != {"window", "seed0", "deals", "pace", "bundle_sha256", "pair_sha256", "spans"}
            or (plan["window"], plan["seed0"], plan["deals"], plan["pace"]) != (WINDOW, SEED0, DEALS, PACE)
            or any(not re.fullmatch(r"[0-9a-f]{64}", plan[key]) for key in ("bundle_sha256", "pair_sha256"))
            or len(spans) != 17):
        raise ValueError("wrong Fly cohort plan")
    actual, machines = [], set()
    for row in spans:
        machine, start, count = row["machine"], row["start"], row["count"]
        if (row.keys() != {"machine", "start", "count"} or not re.fullmatch(r"[a-f0-9]+", machine)
                or machine in machines or type(start) is not int or type(count) is not int):
            raise ValueError("duplicate machine or malformed Fly span")
        machines.add(machine)
        actual.append((start, count))
    if tuple(actual) != SPANS:
        raise ValueError("Fly spans must partition the reserved cohort in order")
    return plan


def steal(samples, start, end):
    if (not isinstance(samples, list) or len(samples) < 2
            or type(start) is not int or type(end) is not int or start >= end):
        raise ValueError("invalid CPU observation")
    for sample in samples:
        if (not isinstance(sample, list) or len(sample) != 9
                or any(type(value) is not int or value < 0 for value in sample)):
            raise ValueError("malformed aggregate CPU counters")
    if not samples[0][0] <= start < end <= samples[-1][0]:
        raise ValueError("CPU observations do not bracket collection")
    used = stolen = 0
    for old, new in zip(samples, samples[1:]):
        delta = [b - a for a, b in zip(old[1:], new[1:], strict=True)]
        total = sum(delta)
        if (not 0 < new[0] - old[0] <= 90 or min(delta) < 0 or total <= 0
                or 4 * delta[-1] > total):
            raise ValueError("invalid CPU interval or steal exceeds 25%")
        used += total
        stolen += delta[-1]
    if 10 * stolen > used:
        raise ValueError("aggregate CPU steal exceeds 10%")
    return stolen / used


def checked_shards(root, plan, map_sha):
    expected = {row["machine"] for row in plan["spans"]}
    if {path.name for path in root.iterdir()} != expected:
        raise ValueError("missing or unexpected Fly shard directory")
    results = []
    for span in plan["spans"]:
        machine = span["machine"]
        directory = root / machine
        if directory.resolve() != directory or not directory.is_dir():
            raise ValueError("noncanonical Fly shard directory")
        inventory = json.loads((directory / "inventory.json").read_bytes())
        admit(inventory, machine)
        terminal = (directory / "producer.done").read_text().split()
        if (len(terminal) != 9 or terminal[:7] != [
                plan["bundle_sha256"], machine, PHASE, str(PACE), str(span["start"]),
                str(span["count"]), map_sha] or terminal[-1] != "rc=0"):
            raise ValueError("Fly shard terminal differs from its reservation")
        result = json.loads(pinned_bytes(directory / "result.json", terminal[-2], 16384))
        wanted = dict(phase=PHASE, seed0=SEED0, deals=span["count"], map_sha256=map_sha,
                      machine=machine, start_index=span["start"], human_turn_seconds=PACE,
                      shard=dict(start_index=span["start"], reservation_seed0=SEED0,
                                 reservation_deals=DEALS))
        if any(result.get(key) != value for key, value in wanted.items()):
            raise ValueError("Fly shard result differs from its reservation")
        cpu = json.loads((directory / "cpu.json").read_bytes())
        if cpu.get("machine") != machine:
            raise ValueError("CPU observations came from another guest")
        ratio = steal(cpu["samples"], result["started_epoch"], result["finished_epoch"])
        results.append((directory, result, ratio))
    return results


def _no_hold(root):
    hold = root.with_name(root.name + ".READOUT.HOLD")
    if hold.exists() or hold.is_symlink():
        raise ValueError("Fly cohort readout HOLD")


def read(root, plan_path, map_sha, inputs, pair_path, *, claim=None):
    import bd64_timing as timing

    root = root.resolve()
    _no_hold(root)
    plan = load_map(plan_path, map_sha)
    checked = checked_shards(root, plan, map_sha)
    pair = json.loads(pinned_bytes(pair_path, plan["pair_sha256"], 8192))
    for model in ("UNIFIED", "BELIEF"):
        key = f"SHENGJI_PV_{model}_CKPT"
        guest_path = Path(pair[key])
        matches = [directory / guest_path.name for directory in inputs
                   if (directory / guest_path.name).is_file()]
        if guest_path.parent != Path("/tmp/shengji-bd64/models") or len(matches) != 1:
            raise ValueError("expected one local copy of the pinned Fly model")
        pair[key] = str(matches[0].absolute())
    envs = timing.rt5_envs(inputs, pair)

    _no_hold(root)
    if claim is not None:
        with claim.open("x") as marker:
            print(map_sha, file=marker)

    def records():
        for directory, result, _ in checked:
            _no_hold(root)
            raw = pinned_bytes(directory / "tape.jsonl", result["tape_sha256"], MAX_SHARD_BYTES)
            lines = raw.splitlines()
            if len(lines) != 2 * result["deals"] or not raw.endswith(b"\n"):
                raise ValueError("Fly shard tape does not cover its entire span")
            yield from map(json.loads, lines)

    report = timing.summarize(records(), SEED0, DEALS, human_turn_seconds=PACE, rt5_env=envs)
    control, candidate = (report["timing"][arm] for arm in ("R55", timing.RT5_ARM))
    bars = latency_bars(control, candidate)
    report.pop("play_p99_within_limit")
    report.pop("p99_limit_seconds")
    report.update(map_sha256=map_sha, bars=bars, verdict="PASS" if all(bars.values()) else "FAIL",
                  shards=[dict(machine=result["machine"], start=result["start_index"], steal_share=ratio)
                          for _, result, ratio in checked])
    return report


def latency_bars(control, candidate):
    return {
        "declare_median": candidate["declare"]["median"] <= 1.15 * control["declare"]["median"],
        "declare_p90": candidate["declare"]["p90"] <= 1.15 * control["declare"]["p90"],
        "bury_p99": candidate["bury"]["p99"] <= 3,
        "play_p90": candidate["play"]["p90"] - control["play"]["p90"] <= 0.05,
        "play_p99": candidate["play"]["p99"] - control["play"]["p99"] <= 0.15,
    }

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shards", type=Path)
    parser.add_argument("--map", type=Path, required=True)
    parser.add_argument("--map-sha256", required=True)
    parser.add_argument("--inputs", type=Path, required=True, action="append")
    parser.add_argument("--rt5-bury-pair", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        raise ValueError("Fly cohort report already exists")
    shards = args.shards.resolve()
    report = read(shards, args.map, args.map_sha256, args.inputs, args.rt5_bury_pair,
                  claim=shards.with_name(shards.name + ".read.claim"))
    _no_hold(shards)
    with args.output.open("x") as stream:
        print(json.dumps(report, allow_nan=False, sort_keys=True), file=stream)
