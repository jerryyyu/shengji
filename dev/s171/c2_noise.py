"""Estimate timing false failures from saved ladder-off reports, without opening room logs."""

import json
import sys
from pathlib import Path

import numpy as np


def pooled_p99(rooms: list[list[float]], weights: np.ndarray) -> np.ndarray:
    """Linear p99 of each concatenation of whole room windows, without expanding repeated windows."""
    values = np.concatenate(rooms)
    order = values.argsort()
    labels = np.repeat(np.arange(len(rooms)), list(map(len, rooms)))[order]
    # Per-room cumulative frequencies let each replicate find both ranks by binary search.
    cumulative = np.cumsum(labels[:, None] == np.arange(len(rooms)), axis=0)
    ranks = (weights @ cumulative[-1] - 1) * 0.99

    def select(rank: np.ndarray) -> np.ndarray:
        low = np.zeros(len(weights), dtype=int)
        high = np.full_like(low, len(values) - 1)
        while np.any(low < high):
            mid = (low + high) // 2
            below = (cumulative[mid] * weights).sum(axis=1) <= rank
            low = np.where(below, mid + 1, low)
            high = np.where(below, high, mid)
        return values[order[low]]

    a = select(np.floor(ranks))
    b = select(np.ceil(ranks))
    return a + (b - a) * (ranks % 1)


def estimate(root: Path) -> dict:
    reports = [json.loads((root / "runs" / f"ll1220-off-{i}" / "report.json").read_bytes()) for i in (1, 2)]
    rooms = []
    for i, report in enumerate(reports, 1):
        if (
            (report["run_id"], report["verdict"], report["arm"], report["seconds"], report["rooms"])
            != (f"ll1220-off-{i}", "VALID", "off", 600, 2)
            or len(report["per_room"]) != 2
            or report["expect_bot"] != reports[0]["expect_bot"]
        ):
            raise ValueError("expected the two saved ladder-off controls")
        rooms.extend(report["per_room"])
    rng = np.random.default_rng(217)
    trials = 20000
    # Three concurrent rooms can share host shocks. Contrast independent rooms with
    # repeating the same room three times, and with retaining the two observed roommates.
    pairs = 54
    joint = rng.multinomial(pairs, [0.5, 0.5], 2 * trials)
    cases = {
        "independent": rng.multinomial(3 * pairs, [0.25] * 4, 2 * trials),
        "roommates_plus_one": joint.repeat(2, axis=1) + rng.multinomial(pairs, [0.25] * 4, 2 * trials),
        "shared": 3 * rng.multinomial(pairs, [0.25] * 4, 2 * trials),
    }
    result = {}
    for name, weights in cases.items():
        fails = {}
        for phase in ("play", "bury"):
            blocks = [[s for p, s in zip(r["timing_phases"], r["timings"], strict=True) if p == phase] for r in rooms]
            if not all(blocks):
                raise ValueError("missing phase")
            baseline, candidate = pooled_p99(blocks, weights).reshape(2, trials)
            fails[phase] = candidate > np.maximum(1.1 * baseline, baseline + 0.005)
        fails["either"] = fails["play"] | fails["bury"]
        result[name] = {key: float(np.mean(mask)) for key, mask in fails.items()}
    return result


if __name__ == "__main__":
    print(json.dumps(estimate(Path(sys.argv[1])), indent=2))
