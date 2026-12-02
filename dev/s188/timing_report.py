"""Read matched R55rsc host timing samples after checking the complete deal pair."""
import argparse
from itertools import zip_longest
import json
import math
from pathlib import Path
import re

import numpy as np


MINI = "Jerrys-Mac-mini.local"
LOAD_CEILING = {MINI: 6.0, "Jerrys-Mac-Studio.local": 15.0}
BLOCK_SIZE = 8
DEALS = 160


def check(condition, message):
    if not condition:
        raise ValueError(message)


def checked_calls(row, host, source, seed0, index):
    check((row["schema"], row["source_head"], row["host"]) == ("s188-site-timing-v1", source, host),
          "timing source, schema or host differs")
    check(type(row["index"]) is int and type(row["seed"]) is int
          and (row["index"], row["seed"]) == (index, seed0 + index), "deal schedule differs")
    calls, outcome = row["decisions"], row["outcome"]
    banker = outcome["banker"]
    check(type(banker) is int and banker in range(4) and len(calls) == 105, "incomplete deal")
    check(isinstance(outcome["kitty"], list) and len(outcome["kitty"]) == 8
          and "trump_suit" in outcome and "trump_rank" in outcome, "incomplete deal outcome")
    for i, call in enumerate(calls):
        bury = i == 104
        check(call["site"] == ("bury" if bury else "declare") and call["final"] is (100 <= i < 104)
              and type(call["seat"]) is int and call["seat"] == (banker if bury else i % 4),
              f"decision {i} phase or seat differs")
        check(isinstance(call["choice"], list) and type(call["admitted"]) is bool
              and type(call["scored_rows"]) is int and call["scored_rows"] >= 0
              and (call["scored_rows"] > 0) == call["admitted"], f"decision {i} has invalid coverage")
        if bury:
            check(call["admitted"] and call["choice"] == outcome["kitty"], "inconsistent committed bury")
        check(type(call["elapsed_ns"]) is int and call["elapsed_ns"] > 0, f"decision {i} has invalid timing")
    return calls


def observation(row, run_id):
    check(row["run_id"] == run_id, "mixed runs")
    start, end = row["start_ns"], row["end_ns"]
    check(type(start) is int and type(end) is int and 0 < start < end, "invalid timing interval")
    loads = []
    for sample in (row["load_start"], row["load_end"]):
        check(isinstance(sample, list) and len(sample) == 3
              and all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in sample), "invalid host load")
        loads.append(sample[0])
    return start, end, loads


def summarize(left, right, *, host, base_head, candidate_head, seed0, count, run_id):
    check(host in LOAD_CEILING and 0 < count <= DEALS and bool(run_id.strip()), "expected a named host and positive deal count")
    check(base_head != candidate_head and all(re.fullmatch(r"[0-9a-f]{40}", h) for h in (base_head, candidate_head)),
          "expected two distinct full source revisions")
    samples = {arm: {"declare": [], "bury": []} for arm in ("base", "candidate")}
    intervals = []
    loads = {"base": [], "candidate": []}
    seen = 0
    for index, (a, b) in enumerate(zip_longest(left, right)):
        check(a is not None and b is not None and index < count, "unpaired or extra deal")
        x = checked_calls(a, host, base_head, seed0, index)
        y = checked_calls(b, host, candidate_head, seed0, index)
        check(a["outcome"] == b["outcome"], f"deal {index} outcome differs")
        for arm, row in (("base", a), ("candidate", b)):
            start, end, load = observation(row, run_id)
            intervals.append((start, end, index, arm))
            loads[arm].extend(load)
        for i, (old, new) in enumerate(zip(x, y, strict=True)):
            check(all(old[k] == new[k] for k in ("admitted", "scored_rows", "choice")),
                  f"deal {index} decision {i} choice or coverage differs")
            if old["admitted"]:
                for arm, call in (("base", old), ("candidate", new)):
                    samples[arm][call["site"]].append(call["elapsed_ns"] / 1e9)
        seen += 1
    check(seen == count and samples["base"]["declare"], "missing deals or admitted declares")
    expected = []
    for start in range(0, count, BLOCK_SIZE):
        arms = ("base", "candidate") if start // BLOCK_SIZE % 2 == 0 else ("candidate", "base")
        for arm in arms:
            expected.extend((i, arm) for i in range(start, min(start + BLOCK_SIZE, count)))
    ordered = sorted(intervals)
    check([(i, arm) for _, _, i, arm in ordered] == expected, "wrong timing block order")
    check(all(a[1] <= b[0] for a, b in zip(ordered, ordered[1:])), "overlapping observations")
    result = {}
    for arm, sites in samples.items():
        result[arm] = {}
        for site, seconds in sites.items():
            median, p90, p99 = np.percentile(seconds, [50, 90, 99])
            result[arm][site] = dict(calls=len(seconds), median=float(median), p90=float(p90), p99=float(p99))
    ratios = {}
    for site in ("declare", "bury"):
        paired = np.asarray(samples["candidate"][site]) / samples["base"][site]
        median, p90 = np.percentile(paired, [50, 90])
        ratios[site] = dict(median=float(median), p90=float(p90))
    limits = ({"declare": 0.6, "bury": 0.6} if host == MINI
              else {"declare": result["base"]["declare"]["p99"] * 0.5})
    load_ok = all(max(series) <= LOAD_CEILING[host] for series in loads.values())
    verdict = "FIXTURE"
    if seen == DEALS:
        if not load_ok:
            verdict = "INVALID_LOAD"
        else:
            verdict = "PASS" if all(result["candidate"][site]["p99"] <= limit
                                    for site, limit in limits.items()) else "FAIL"
    return dict(host=host, run_id=run_id, deals=seen, unit="seconds", timing=result,
                candidate_over_base=ratios, candidate_p99_limits=limits, verdict=verdict,
                load_ceiling=LOAD_CEILING[host], load_within_ceiling=load_ok,
                one_minute_load={arm: [min(series), max(series)] for arm, series in loads.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arm in ("base", "candidate"):
        parser.add_argument(f"--{arm}", required=True, type=Path)
        parser.add_argument(f"--{arm}-head", required=True)
    parser.add_argument("--host", required=True, choices=LOAD_CEILING)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--seed0", required=True, type=int)
    parser.add_argument("--count", required=True, type=int)
    args = parser.parse_args()
    with args.base.open() as a, args.candidate.open() as b:
        result = summarize(map(json.loads, a), map(json.loads, b), host=args.host, base_head=args.base_head,
                           candidate_head=args.candidate_head, seed0=args.seed0, count=args.count, run_id=args.run_id)
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
