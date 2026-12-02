"""Read matched R55rsc host timing samples after checking the complete deal pair."""
import argparse
from itertools import zip_longest
import json
from pathlib import Path
import re

import numpy as np


HOST_LIMIT_SECONDS = {"Jerrys-Mac-mini.local": 0.6, "Jerrys-Mac-Studio.local": 4.529 / 2}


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


def summarize(left, right, *, host, base_head, candidate_head, seed0, count):
    check(host in HOST_LIMIT_SECONDS and count > 0, "expected a named host and positive deal count")
    check(base_head != candidate_head and all(re.fullmatch(r"[0-9a-f]{40}", h) for h in (base_head, candidate_head)),
          "expected two distinct full source revisions")
    samples = {arm: {"declare": [], "bury": []} for arm in ("base", "candidate")}
    seen = 0
    for index, (a, b) in enumerate(zip_longest(left, right)):
        check(a is not None and b is not None and index < count, "unpaired or extra deal")
        x = checked_calls(a, host, base_head, seed0, index)
        y = checked_calls(b, host, candidate_head, seed0, index)
        check(a["outcome"] == b["outcome"], f"deal {index} outcome differs")
        for i, (old, new) in enumerate(zip(x, y, strict=True)):
            check(all(old[k] == new[k] for k in ("admitted", "scored_rows", "choice")),
                  f"deal {index} decision {i} choice or coverage differs")
            if old["admitted"]:
                for arm, call in (("base", old), ("candidate", new)):
                    samples[arm][call["site"]].append(call["elapsed_ns"] / 1e9)
        seen += 1
    check(seen == count and samples["base"]["declare"], "missing deals or admitted declares")
    result = {}
    for arm, sites in samples.items():
        result[arm] = {}
        for site, seconds in sites.items():
            median, p90, p99 = np.percentile(seconds, [50, 90, 99])
            result[arm][site] = dict(calls=len(seconds), median=float(median), p90=float(p90), p99=float(p99))
    return dict(host=host, deals=seen, unit="seconds", timing=result, declare_p99_limit=HOST_LIMIT_SECONDS[host])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arm in ("base", "candidate"):
        parser.add_argument(f"--{arm}", required=True, type=Path)
        parser.add_argument(f"--{arm}-head", required=True)
    parser.add_argument("--host", required=True, choices=HOST_LIMIT_SECONDS)
    parser.add_argument("--seed0", required=True, type=int)
    parser.add_argument("--count", required=True, type=int)
    args = parser.parse_args()
    with args.base.open() as a, args.candidate.open() as b:
        result = summarize(map(json.loads, a), map(json.loads, b), host=args.host, base_head=args.base_head,
                           candidate_head=args.candidate_head, seed0=args.seed0, count=args.count)
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
