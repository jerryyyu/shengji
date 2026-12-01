"""Measure the served declaration phase on the Ultra for S171 BD and A.

The ten rehearsal seeds supply both mirrors of the first/fixed-banker mix.
The summary reports observed latency and sample counts through final
declaration. The paired strength duel has its own readout.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import socket

import declare_duel as dev
from scripts.expert_labels import validity

ULTRA = "Jerrys-Mac-Studio.local"
DEALS = 10


def collect(defender, candidates):
    """Run the real deal and declaration phases over the rehearsal schedule."""
    served = dev.duel.Side(defender)
    slots = {}
    for arm in dev.DEV_ARMS:
        candidate = dev.duel.Side(candidates[arm])
        slots[arm] = {
            seed: [
                dev.duel.play_mirror(seed, dev.SEED0, mirror, served, candidate, declaration_only=True)
                for mirror in (0, 1)
            ]
            for seed in range(dev.SEED0, dev.SEED0 + DEALS)
        }
    return slots


def _validated_rows(arm, slots, names, *, expected_worlds=None):
    if set(slots) != set(range(dev.SEED0, dev.SEED0 + DEALS)):
        raise ValueError(f"{arm}: missing or extra timing seeds")
    rows, completion = [], []
    if expected_worlds is None:
        expected_worlds = dict.fromkeys(dev.readout.SIDES, dev.readout.DECLARE_WORLDS)
    for seed, mirrors in sorted(slots.items()):
        if not isinstance(mirrors, list) or len(mirrors) != 2:
            raise ValueError(f"{arm} seed {seed}: expected two mirrors")
        kind, rank, banker = dev.duel.round_plan(seed - dev.SEED0)
        for mirror, row in enumerate(mirrors):
            where = f"{arm} seed {seed} mirror {mirror}"
            if (not isinstance(row, dict) or row.get("mirror") != mirror or row.get("ex_team") != mirror
                    or row.get("names") != names):
                raise ValueError(f"{where}: mirror or policy names differ from the timing plan")
            if ((row.get("round_kind"), row.get("trump_rank"), row.get("planned_banker"))
                    != (kind, rank, banker) or not dev.readout._seat(row.get("banker"))
                    or (banker is not None and row["banker"] != banker)):
                raise ValueError(f"{where}: round does not match the paired deal plan")
            configured_worlds = row.get("declare_worlds")
            if (configured_worlds != expected_worlds
                    or any(type(worlds) is not int for worlds in configured_worlds.values())):
                raise ValueError(f"{where}: wrong declaration world budget")
            issues = dev.readout._declare_accounting(where, row)
            if not issues:
                issues = list(dev._declare_timing_reasons(arm, where, row))
            if issues:
                raise ValueError(issues[0])
            for declaration in row["declares"]:
                side = "ex" if declaration["seat"] % 2 == mirror else "def"
                if declaration.get("side") != side:
                    raise ValueError(f"{where}: declaration side differs from its seat")
                label = f"{where} {side} declaration {declaration['call']}"
                if declaration.get("evaluated") is not True or declaration.get("fallback_reason") is not None:
                    raise ValueError(f"{label}: declaration fell back or abandoned")
                issues = dev.readout._site_reasons(label, "declare", declaration.get("receipt"), side == "ex")
                if issues:
                    raise ValueError(issues[0])
                completion.append(dict(arm=side, where=label, **{
                    key: declaration.get(key) for key in ("worlds", "completed", "evaluated")
                }))
            rows.append((where, row))
    check = validity.completion_shape(completion, expected_worlds_by_arm=expected_worlds)
    if check["verdict"] != validity.VALID:
        raise ValueError(check["reasons"][0])
    return rows


def timing_report(slots, names, *, expected_worlds=None, bd_only=False):
    """Check all mirrors and declaration receipts before reporting any timings."""
    arms = ("BD",) if bd_only else dev.DEV_ARMS
    if set(slots) != set(arms) or set(names) != set(arms):
        raise ValueError(f"expected declaration timing arms {arms}")
    rows = {arm: _validated_rows(arm, slots[arm], names[arm], expected_worlds=expected_worlds)
            for arm in arms}
    gate_counts = {}
    if not bd_only:
        every_calls = sum(detail["expected_gate"] == "every"
                          for _, row in rows["A"] for detail in row["declare_details"])
        if every_calls == 0:
            raise ValueError("the fixed-banker declaration gate never fired")
        gate_counts["candidate_fixed_gate_calls"] = every_calls
    timing = {arm: dev._latencies(rows[arm]) for arm in arms}
    return dict(deals=DEALS, first_seed=dev.SEED0, names=names, executors=1,
                round_counts={arm: dict(Counter(row["round_kind"] for _, row in rows[arm]))
                              for arm in arms},
                **gate_counts, timing=timing)


def summarize(slots):
    result = timing_report(slots, dev.expected_names())
    admitted = result["timing"]["A"]["ex"]["admitted"]
    return dict(result, declare_p99_limit=dev.BAR_DECLARE_P99,
                declare_p99_within_limit=admitted["p99"] <= dev.BAR_DECLARE_P99)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, action="append", type=Path)
    args = parser.parse_args(argv)
    host = socket.gethostname()
    if host != ULTRA or not dev.fast.is_active():
        parser.error(f"declaration timing requires {ULTRA} with the compiled engine")
    dev.check_seed_window(dev.SEED0)
    defender, mappings = dev.control_env(args.inputs)
    candidates = {arm: dev.candidate_env(arm, defender, mappings) for arm in dev.DEV_ARMS}
    result = summarize(collect(defender, candidates))
    print(json.dumps(dict(host=host, **result), allow_nan=False))
    return 0 if result["declare_p99_within_limit"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
