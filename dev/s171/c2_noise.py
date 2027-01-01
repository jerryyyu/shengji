"""Estimate timing-bar outcomes from twelve saved ladder-off control windows."""

import argparse
import json
import re
from hashlib import sha256
from pathlib import Path
from typing import Any

import numpy as np

from c2_phase import DRAWS, SEED, PooledP99, pair_multiplicities, tolerance, verdict
from c2_phase import pooled_p99 as pooled_p99
from scripts.ladder_capacity_bench import room_timings

PHASES = ("play", "bury")
OUTCOMES = ("PASS", "INCONCLUSIVE", "FAIL")
PAIRS = 54
TRIALS = 5000


def _dec22_rooms(archive: Path, bot: str) -> list[dict[str, Any]]:
    extracts = archive / "2026-12-22-ladder-deal-speed-aa-extracts"
    manifest = (extracts / "SHA256SUMS").read_bytes()
    if sha256(manifest).hexdigest() != "b928bb0440638f6a23edefb4a30a382d6a7333ed37fc6181884c75ad368da389":
        raise ValueError("unexpected control extract manifest")
    pins = {path: digest for digest, path in (line.split(maxsplit=1) for line in manifest.decode().splitlines())}
    rooms = []
    for index in (1, 2, 3, 4):
        run = f"A-{index}"
        path = archive / "2026-12-22-ladder-deal-speed" / "runs" / run / f"{run}.humans.json"
        report = json.loads(path.read_bytes())
        if report["arm"] != "off" or not 600 <= report["elapsed"] < 601 or report["crashed"]:
            raise ValueError(f"expected saved ladder-off control {run}")
        codes = [room["room"] for room in report["rooms"]]
        if len(codes) != 2 or len(set(codes)) != 2 or any(not re.fullmatch(r"[A-Z0-9]{4}", code) for code in codes):
            raise ValueError(f"expected two human-room windows in {run}")
        if not report["health"] or any(
            sample["bot"] != bot or sample["ladder"]["enabled"] for sample in report["health"]
        ):
            raise ValueError(f"unexpected health for control {run}")
        for code in codes:
            name = f"./A{index}/{code}.jsonl"
            if sha256((extracts / name).read_bytes()).hexdigest() != pins.get(name):
                raise ValueError(f"unexpected control log {name}")
        rooms.extend(
            room_timings(extracts / f"A{index}", code, report["since"], elapsed=report["elapsed"]) for code in codes
        )
    return rooms


def _load_windows(archive: Path) -> list[dict[str, list[float]]]:
    reports = []
    for index in (1, 2):
        run = f"ll1220-off-{index}"
        path = archive / "2026-12-20-ladder-load" / "runs" / run / "report.json"
        report = json.loads(path.read_bytes())
        if (report["run_id"], report["verdict"], report["arm"], report["seconds"], report["rooms"]) != (
            run,
            "VALID",
            "off",
            600,
            2,
        ) or len(report["per_room"]) != 2:
            raise ValueError(f"expected saved ladder-off control {run}")
        reports.append(report)
    bot = reports[0]["expect_bot"]
    if reports[1]["expect_bot"] != bot:
        raise ValueError("Dec 20 controls used different bots")
    rooms = reports[0]["per_room"] + reports[1]["per_room"] + _dec22_rooms(archive, bot)
    windows = []
    for room in rooms:
        window: dict[str, list[float]] = {phase: [] for phase in PHASES}
        for phase, seconds in zip(room["timing_phases"], room["timings"], strict=True):
            if phase not in window or not np.isfinite(seconds) or seconds < 0:
                raise ValueError("invalid saved phase timing")
            window[phase].append(seconds)
        if not all(window.values()):
            raise ValueError("missing phase in saved control window")
        windows.append(window)
    return windows


def _excess(arm_tails: np.ndarray) -> np.ndarray:
    baseline, candidate = arm_tails
    return candidate - tolerance(baseline)


def _outcomes(indexes: dict[str, PooledP99], pair_windows: np.ndarray, bootstrap_counts: np.ndarray) -> dict[str, str]:
    # Columns are room-window multiplicities by arm. Each bootstrap weight stays paired.
    observed = pair_windows.sum(axis=0)
    tails = {phase: index(observed) for phase, index in indexes.items()}
    outcomes = dict.fromkeys(PHASES, "PASS")
    over = [phase for phase, values in tails.items() if _excess(values).item() > 0]
    if over:
        arms, windows = pair_windows.shape[1:]
        draws_by_arm = (bootstrap_counts @ pair_windows.reshape(len(pair_windows), -1)).reshape(-1, arms, windows)
        weights = draws_by_arm.transpose(1, 0, 2).reshape(-1, windows)
        for phase in over:
            draws = _excess(indexes[phase](weights).reshape(arms, -1))
            baseline, candidate = tails[phase]
            lower = float(np.percentile(draws, 5, method="linear"))
            outcomes[phase] = verdict(float(candidate), float(tolerance(baseline)), lower)
    outcomes["either"] = max(outcomes.values(), key=OUTCOMES.index)
    return outcomes


def estimate(archive: Path) -> dict:
    windows = _load_windows(archive)
    indexes = {phase: PooledP99([room[phase] for room in windows]) for phase in PHASES}
    outer_seed = np.random.SeedSequence(SEED).spawn(1)[0]
    outer = np.random.default_rng(outer_seed)
    # Float32 matrix multiplication is exact for these whole-number counts (at most 162).
    bootstrap_counts = pair_multiplicities(PAIRS).astype(np.float32)
    one_hot = np.eye(len(windows), dtype=np.float32)
    cases = {}
    for case, rooms in (("independent", 3), ("shared", 1)):
        counts = {phase: dict.fromkeys(OUTCOMES, 0) for phase in (*PHASES, "either")}
        for _ in range(TRIALS):
            choices = outer.integers(len(windows), size=(PAIRS, 2, rooms))
            pair_windows = one_hot[choices].sum(axis=2) * (3 // rooms)
            for phase, outcome in _outcomes(indexes, pair_windows, bootstrap_counts).items():
                counts[phase][outcome] += 1
        cases[case] = {
            phase: {outcome: count / TRIALS for outcome, count in breakdown.items()}
            for phase, breakdown in counts.items()
        }
    return {
        "seed": SEED,
        "windows": len(windows),
        "phase_samples": {phase: sum(len(window[phase]) for window in windows) for phase in PHASES},
        "pairs_per_trial": PAIRS,
        "trials_per_case": TRIALS,
        "bootstrap_draws": DRAWS,
        "assumptions": {
            "arms": "Two independently drawn arms per pair. Whole pairs are resampled for the bound.",
            "independent": "Three independently sampled room windows per arm.",
            "shared": "One sampled room window is repeated in all three rooms per arm.",
            "either": "FAIL if either phase fails, otherwise INCONCLUSIVE if either is inconclusive.",
            "scope": "Timing bars only. Rates are conditional on this empirical control library.",
        },
        "rates": cases,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Shengji archive root holding the two control cohorts")
    args = parser.parse_args()
    print(json.dumps(estimate(args.archive), indent=2))
