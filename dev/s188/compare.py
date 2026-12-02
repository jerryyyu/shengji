"""Compare ordered R55 declare and bury captures from two specified revisions."""
import argparse
from itertools import zip_longest
import json
import math
from pathlib import Path
import re


DEALS = 160
TOLERANCE = 1e-5


def require(condition, message):
    if not condition:
        raise ValueError(message)


def same(left, right):
    # JSON distinguishes a boolean from an integer in a decision or game state.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def inspect(row, head, index, seed):
    require(row["schema"] == "s188-site-deal-v1" and row["source_head"] == head, "wrong capture source or schema")
    require(same([row["index"], row["seed"]], [index, seed]), "wrong deal index or seed")
    decisions = row["decisions"]
    require(len(decisions) == 105, "incomplete declare/bury sequence")
    outcome = row["outcome"]
    require(type(outcome["banker"]) is int and outcome["banker"] in range(4)
            and len(outcome["kitty"]) == 8, "incomplete banker outcome")
    require(isinstance(outcome["kitty"], list) and "trump_rank" in outcome and "trump_suit" in outcome,
            "missing declaration outcome")
    for i, call in enumerate(decisions):
        site = "bury" if i == 104 else "declare"
        require(call["site"] == site and call["final"] is (100 <= i < 104), "wrong decision phase")
        require(type(call["seat"]) is int and call["seat"] in range(4), "invalid decision seat")
        if site == "declare":
            require(call["seat"] == i % 4, "missing or reordered declaration opportunity")
        if site == "bury":
            require(call["seat"] == outcome["banker"] and call["admitted"] is True and sorted(call["choice"]) == sorted(outcome["kitty"]),
                    "bury choice differs from the committed kitty or banker")
        require(type(call["admitted"]) is bool and isinstance(call["choice"], list), "invalid decision")
        require(re.fullmatch("[0-9a-f]{64}", call["leaf_sha256"]) is not None, "invalid leaf identity")
        values = call["values"]
        require(isinstance(values, list) and bool(values) == call["admitted"], "missing or unexpected leaf values")
        require(all(type(v) in (int, float) and math.isfinite(v) for v in values), "nonfinite leaf value")
    return decisions


def compare(base_rows, head_rows, *, base_head, candidate_head, seed0, count):
    require(1 <= count <= DEALS, "expected between 1 and 160 deals")
    require(base_head != candidate_head and all(re.fullmatch("[0-9a-f]{40}", h) for h in (base_head, candidate_head)),
            "specify two distinct full source revisions")
    max_error = 0.0
    leaves = {"declare": 0, "bury": 0}
    admitted = dict.fromkeys(leaves, 0)
    deals = 0
    for index, (a, b) in enumerate(zip_longest(base_rows, head_rows)):
        require(index < count and a is not None and b is not None, "extra or unpaired deal")
        try:
            left = inspect(a, base_head, index, seed0 + index)
            right = inspect(b, candidate_head, index, seed0 + index)
            require(same(a["outcome"], b["outcome"]), "committed outcome differs")
            for i, (x, y) in enumerate(zip(left, right, strict=True)):
                fields = ("site", "seat", "final", "admitted", "choice", "leaf_sha256")
                require(all(same(x[k], y[k]) for k in fields), f"decision {i} choice, coverage or leaf identity differs")
                require(len(x["values"]) == len(y["values"]), f"decision {i} leaf count differs")
                delta = max((abs(v - w) for v, w in zip(x["values"], y["values"], strict=True)), default=0)
                require(delta <= TOLERANCE, f"decision {i} absolute leaf error {delta} exceeds {TOLERANCE}")
                max_error = max(max_error, delta)
                site = x["site"]
                leaves[site] += len(x["values"])
                admitted[site] += int(x["admitted"])
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(f"deal {index} seed {seed0 + index}: {exc}") from exc
        deals += 1
    require(deals == count and all(admitted.values()), "incomplete cohort or missing admitted site")
    return dict(identity="PASS" if deals == DEALS else "FIXTURE", deals=deals, admitted=admitted,
                leaves=leaves, max_absolute_error=max_error)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arm in ("base", "candidate"):
        parser.add_argument(f"--{arm}", required=True, type=Path)
        parser.add_argument(f"--{arm}-head", required=True)
    parser.add_argument("--seed0", type=int, required=True)
    parser.add_argument("--count", type=int, default=DEALS)
    args = parser.parse_args()
    with args.base.open() as left, args.candidate.open() as right:
        result = compare(map(json.loads, left), map(json.loads, right), base_head=args.base_head,
                         candidate_head=args.candidate_head, seed0=args.seed0, count=args.count)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
