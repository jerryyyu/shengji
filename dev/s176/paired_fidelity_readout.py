"""Read a complete pinned S181 fidelity tape with decision-weighted, deal-clustered uncertainty."""

import argparse
from collections import defaultdict
from hashlib import file_digest, sha256
import json
import math
import os
from pathlib import Path
import re

import numpy as np

from dev.s176.paired_fidelity import SCHEMA, WORLDS, file_identity
from dev.s176.scheduled_replay import strict_json

SCHEDULE_SCHEMA = "s181-paired-fidelity-schedule-v1"
DIGEST = re.compile(r"[a-f0-9]{64}")
ROOT_FIELDS = ("room", "round", "ply", "log_sha256", "deal_key", "capacity_max_attempts")
ARMS = ("faithful", "capacity")
REPLICATES = 10_000
BOOTSTRAP_SEED = 181


def _integer(value):
    return type(value) is int and value >= 0


def _sha(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def _root(row):
    room, round_no, ply, digest, deck, cap = (row.get(k) for k in ROOT_FIELDS)
    if (not isinstance(room, str) or not re.fullmatch(r"[A-Z0-9]{4}", room)
            or not _integer(round_no) or round_no == 0 or not _integer(ply)
            or not _sha(digest) or not isinstance(deck, str) or not deck.startswith("deck:")
            or not _sha(deck[5:]) or not _integer(cap) or cap == 0):
        raise ValueError("invalid root identity or attempt cap")
    return room, round_no, ply, digest, deck, cap


def _arm(arm, hidden_copies):
    fields = ("requested", "delivered", "independent", "shortfall", "distinct_valid_worlds", "invalid", "padding")
    requested, delivered, independent, shortfall, distinct, invalid, padding = (
        arm.get(field) for field in fields
    )
    if (not all(_integer(value) for value in (requested, delivered, independent, shortfall, distinct, invalid, padding))
            or requested != WORLDS or delivered + shortfall != requested or independent + padding != delivered
            or invalid > delivered or distinct > delivered - invalid or (delivered > invalid and distinct == 0)):
        raise ValueError("inconsistent delivered-world accounting")
    if not _sha(arm.get("worlds_sha256")):
        raise ValueError("missing ordered delivered-world identity")
    expected = "no_worlds" if independent == 0 else "short" if independent < requested else "complete"
    if arm.get("draw_status") != expected:
        raise ValueError("draw status differs from the independent count")
    seconds = arm.get("draw_seconds")
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError("invalid draw duration")
    if "metrics" not in arm:
        raise ValueError("missing fidelity metrics field")
    metrics = arm["metrics"]
    if metrics is None:
        if hidden_copies and not shortfall and not invalid:
            raise ValueError("complete valid delivery is missing fidelity metrics")
        return None
    if not isinstance(metrics, dict):
        raise ValueError("expected a fidelity metrics object")
    tv = metrics.get("copy_weighted_tv")
    if (shortfall or invalid or not _integer(metrics.get("hidden_copies")) or metrics["hidden_copies"] == 0
            or metrics["hidden_copies"] != hidden_copies
            or type(metrics.get("worlds")) is not int or metrics["worlds"] != delivered
            or type(tv) not in (int, float) or not 0 <= tv <= 1):
        raise ValueError("invalid delivered fidelity measurement")
    return tv


def _interval(by_deal):
    sums, sizes = np.array(
        [(math.fsum(by_deal[deal]), len(by_deal[deal])) for deal in sorted(by_deal)], dtype=float
    ).T
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    replicates = []
    for start in range(0, REPLICATES, 64):
        sampled = rng.integers(len(sums), size=(min(64, REPLICATES - start), len(sums)))
        replicates.extend(sums[sampled].sum(axis=1) / sizes[sampled].sum(axis=1))
    return dict(decision_mean=float(sums.sum() / sizes.sum()),
                ci95=np.quantile(replicates, (0.025, 0.975)).tolist(),
                deals=len(sums), decisions=int(sizes.sum()))


def schedule_roots(schedule):
    if not isinstance(schedule, dict) or schedule.get("schema") != SCHEDULE_SCHEMA:
        raise ValueError("invalid fidelity schedule")
    roots = schedule.get("roots")
    if not isinstance(roots, list) or not roots:
        raise ValueError("expected nonempty fidelity schedule")
    if any(not isinstance(root, dict) for root in roots):
        raise ValueError("expected scheduled root objects")
    expected = [_root(root) for root in roots]
    if len({root[:3] for root in expected}) != len(expected):
        raise ValueError("duplicate scheduled root")
    by_room = {}
    for room, _, _, digest, _, _ in expected:
        if by_room.setdefault(room, digest) != digest:
            raise ValueError("one scheduled room names multiple snapshot digests")
    return expected


def read_schedule(path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("schedule differs from the pinned input")
    return strict_json(raw)


def summarize(schedule, rows):
    expected = schedule_roots(schedule)
    totals = {name: dict(requested=0, delivered=0, independent=0, invalid=0, padding=0,
                         short_roots=0, no_world_roots=0)
              for name in ARMS}
    timings = {name: [] for name in ARMS}
    by_deal = defaultdict(list)
    unavailable = fully_known = 0
    faithful_mode = None
    world_identity = sha256()
    truth_supported = truth_replays = 0
    truth_sum = 0.0
    truth_copies = 0
    for identity, row in zip(expected, rows, strict=True):
        if row.get("schema") != SCHEMA or _root(row) != identity or not _sha(row.get("projected_q_sha256")):
            raise ValueError("fidelity row differs from the ordered schedule or target identity is missing")
        native = row.get("faithful_native")
        if type(native) is not bool or (faithful_mode is not None and native != faithful_mode):
            raise ValueError("missing or mixed faithful kernel mode")
        faithful_mode = native
        truth = row["capacity"].get("true_deal_pre_replay")
        if not isinstance(truth, dict) or truth.keys() != {
                "labelled_log_probability", "count_log_probability", "hidden_copies", "residual_history_passes"}:
            raise ValueError("capacity true-deal proposal likelihood is missing")
        labelled = truth.get("labelled_log_probability")
        count = truth.get("count_log_probability")
        copies = truth.get("hidden_copies")
        replay = truth.get("residual_history_passes")
        if not _integer(copies) or type(replay) is not bool:
            raise ValueError("invalid true-deal proposal population")
        metrics = {}
        for name in ARMS:
            arm = row[name]
            metrics[name] = _arm(arm, copies)
            total = totals[name]
            for field in ("requested", "delivered", "independent", "invalid", "padding"):
                total[field] += arm[field]
            total["short_roots"] += arm["draw_status"] == "short"
            total["no_world_roots"] += arm["draw_status"] == "no_worlds"
            timings[name].append(arm["draw_seconds"])
        seed, seat = row.get("seed"), row.get("seat")
        if not _integer(seed) or not _integer(seat) or seat >= 4:
            raise ValueError("invalid draw seed or seat")
        witness = [identity, seed, seat, row["projected_q_sha256"]]
        witness.extend([row[name][field] for field in ("independent", "padding", "worlds_sha256")] for name in ARMS)
        world_identity.update(json.dumps(witness, separators=(",", ":")).encode() + b"\n")
        if row["capacity"]["padding"]:
            raise ValueError("the capacity sampler cannot publish padding")
        if (labelled is None) != (count is None) or (labelled is not None and
                (type(labelled) not in (int, float) or type(count) not in (int, float) or
                 not math.isfinite(labelled) or not math.isfinite(count) or not labelled <= count <= 0)):
            raise ValueError("invalid true-deal proposal likelihood")
        if labelled is not None:
            truth_supported += 1
            truth_sum += labelled
            truth_copies += copies
        truth_replays += int(replay)
        attempts = row["capacity"].get("attempts")
        if not _integer(attempts) or not row["capacity"]["independent"] <= attempts <= identity[5]:
            raise ValueError("capacity attempts differ from the pinned cap or delivered count")
        eligible = all(metrics[name] is not None and row[name]["independent"] == WORLDS for name in ARMS)
        delta = row.get("faithful_minus_capacity_copy_weighted_tv")
        if not eligible:
            if delta is not None:
                raise ValueError("unavailable pair carries an apparent delta")
            if copies == 0:
                fully_known += 1
            else:
                unavailable += 1
            continue
        if any(row["faithful"]["metrics"][field] != row["capacity"]["metrics"][field]
               for field in ("hidden_copies", "projected_true_mass", "model_true_mass")):
            raise ValueError("paired metrics disagree on the shared receiver target")
        expected_delta = metrics["faithful"] - metrics["capacity"]
        if type(delta) not in (int, float) or not math.isclose(delta, expected_delta, rel_tol=0, abs_tol=1e-12):
            raise ValueError("reported delta differs from paired arm measurements")
        by_deal[identity[4]].append(expected_delta)
    if any(total["invalid"] for total in totals.values()):
        counts = ", ".join(f"{arm}={total['invalid']}" for arm, total in totals.items())
        raise ValueError(f"invalid delivered worlds: {counts}")
    return dict(
        scheduled_roots=len(expected), scheduled_deals=len({root[4] for root in expected}),
        unavailable_pairs=unavailable, fully_known_pairs=fully_known,
        arm_worlds=totals, paired_worlds_sha256=world_identity.hexdigest(),
        faithful_native=faithful_mode,
        true_deal_noninferiority=dict(status="unmeasured",
                                       missing="paired history-conditioned likelihood"),
        capacity_true_deal_pre_replay=dict(
            supported_roots=truth_supported, residual_history_passes=truth_replays,
            supported_hidden_copies=truth_copies,
            mean_labelled_log_probability_per_supported_copy=(truth_sum / truth_copies if truth_copies else None),
        ),
        draw_seconds={arm: dict(zip(("p50", "p90"), np.quantile(timings[arm], (0.5, 0.9)).tolist()))
                      for arm in ARMS},
        paired_tv_on_complete_roots=_interval(by_deal) if len(by_deal) >= 2 else None,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--schedule", required=True, type=Path)
    parser.add_argument("--schedule-sha256", required=True)
    parser.add_argument("--tape", required=True, type=Path)
    parser.add_argument("--tape-sha256", required=True)
    args = parser.parse_args(argv)
    schedule = read_schedule(args.schedule, args.schedule_sha256)
    with args.tape.open("rb") as tape:
        stamp = file_identity(os.fstat(tape.fileno()))
        if file_digest(tape, "sha256").hexdigest() != args.tape_sha256:
            raise ValueError("tape differs from the pinned input")
        tape.seek(0)
        result = summarize(schedule, map(strict_json, tape))
        if file_identity(args.tape.stat()) != stamp:
            raise ValueError("tape changed while reading")
    print(json.dumps(dict(result, schedule_sha256=args.schedule_sha256, tape_sha256=args.tape_sha256),
                     sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
