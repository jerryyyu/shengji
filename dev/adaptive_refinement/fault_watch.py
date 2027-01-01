"""Tell a running lane when no completed run could still meet the fault ceilings.

Reads the ``.counts`` files the captures write beside their tapes; these hold play and fault counts only.  Every deal
not yet counted is credited with the most plays it could have and no fault, so a refusal here is final.
"""
from __future__ import annotations

import argparse
from collections.abc import Sequence
import json
from pathlib import Path
import sys
from typing import Any

from dev.adaptive_refinement.refinement_duel import (
    MAX_SIDE_PLAYS_PER_DEAL,
    add_counts,
    fault_counts,
    fault_validity,
    screen_duel,
)

EXCEEDED_EXIT = 10


def best_case(paths: Sequence[Path], total_deals: int) -> dict[str, Any]:
    counts = fault_counts(())
    seen = 0
    for path in paths:
        if not path.exists():
            continue
        # a line still being written has no newline yet
        for line in path.read_text().splitlines(keepends=True):
            if line.endswith("\n"):
                add_counts(counts, json.loads(line))
                seen += 1
    if seen > total_deals:
        raise ValueError(f"{seen} counted deals exceed the run's {total_deals}")
    for side in counts.values():
        for key in ("decisions", "search"):
            side[key] += (total_deals - seen) * MAX_SIDE_PLAYS_PER_DEAL
    return fault_validity(counts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--total-deals", type=int, required=True)
    parser.add_argument("counts", type=Path, nargs="+")
    args = parser.parse_args(argv)
    validity = best_case(args.counts, args.total_deals)
    if validity["verdict"] == screen_duel.readout.va.VALID:
        return 0
    print("; ".join(validity["reasons"]), file=sys.stderr)
    return EXCEEDED_EXIT


if __name__ == "__main__":
    raise SystemExit(main())
