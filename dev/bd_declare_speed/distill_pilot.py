"""Collect reserved W64 declaration labels and evaluate a frozen-trunk student."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

import numpy as np

from shengji import releases, seeds
from shengji.engine import fast, rules_profile
from shengji.luna.atomic_io import publish_exclusive_bytes
from shengji.train.data import deal_key

from .declare_duel import _bd64_baseline, _start_round_for
from .distill_student import ballot_features, fit_head
from .distill_teacher import deal_rows

SUCCESSOR_PANEL = "successor_panel"
SCALE_TEACHER = "scale_teacher"
SCALE_COUNT = 65536
WINDOWS = {
    SCALE_TEACHER: ("udv-teacher-scale-2942000000", "trajectory", 2942000000,
                    "29edb661da798cb8457dc082747401816b7ee2f6a4facf622893a2130d5fc784"),
    "teacher": ("udv-teacher-pilot-2941410000", "trajectory", 2941410000,
                "8df35d4cc5e36669e8c8bf8da804d49d7d8f727b3a31ef1562a62dbe81e8b19d"),
    "panel": ("udv-declare-panel-2941400000", "screen", 2941400000,
              "c78a45b4068805f83b3b6b88f6050294759e8aa578e3f246f639d86574de64a6"),
    SUCCESSOR_PANEL: ("udv-successor-panel-2941430000", "screen", 2941430000,
                      "a1b54f7b90be291abcf3e24cb6eb0c21bc37a2669851104451b9cccbc8b94708"),
}
COUNT = 2048
SHARD = 64
INDEPENDENT_SEED_OFFSET = 1 << 48


def window_count(kind):
    return SCALE_COUNT if kind == SCALE_TEACHER else COUNT


def registered_window(kind):
    name, purpose, start, _ = WINDOWS[kind]
    entry = seeds.find(seeds.load(), name)
    if (entry is None or entry["purpose"] != purpose or entry["seed0"] != start
            or entry["clusters"] != window_count(kind)):
        raise ValueError(f"{name}: exact reservation required")
    return start


def collect_shard(kind, shard, teacher, incumbent, model_sha, *, teacher_seed_offset=0, score=None):
    from dev.s175.screen_duel import duel

    start = registered_window(kind)
    offset = shard * SHARD
    if not 0 <= offset < window_count(kind):
        raise ValueError("shard outside the reserved window")
    if teacher_seed_offset and kind != "teacher":
        raise ValueError("independent collection is restricted to the pilot training split")
    deals = []
    for seed in range(start + offset, start + offset + SHARD):
        rnd, _ = _start_round_for(seed, start)
        key = deal_key(rnd.deck)
        seat_seeds = [duel.seat_seed(seed, seat) for seat in range(4)]
        rows = deal_rows(rnd, [incumbent.make(s) for s in seat_seeds],
                         [teacher.make(s + teacher_seed_offset) for s in seat_seeds], model_sha=model_sha, score=score)
        deals.append(dict(seed=seed, key=key, rows=rows))
    packet = dict(kind=kind, shard=shard, model_sha=model_sha, deals=deals)
    if teacher_seed_offset:
        packet["teacher_seed_offset"] = teacher_seed_offset
    return packet


def load_window(directory, kind, model_sha):
    packets = (json.loads((directory / f"{kind}-{shard:02d}.json").read_bytes())
               for shard in range(window_count(kind) // SHARD))
    return validate_window(packets, kind, model_sha)


def shard_deals(packet, kind, shard, model_sha, start):
    if (packet["kind"], packet["shard"], packet["model_sha"]) != (kind, shard, model_sha):
        raise ValueError("label shard identity differs")
    if kind in (SUCCESSOR_PANEL, SCALE_TEACHER) and packet.get("teacher_seed_offset", 0) != 0:
        raise ValueError(f"{kind} uses the canonical W64 teacher seed stream")
    first = start + shard * SHARD
    if [deal["seed"] for deal in packet["deals"]] != list(range(first, first + SHARD)):
        raise ValueError("label shard has missing or reordered deals")
    return packet["deals"]


def validate_keys(keys, kind):
    digest = hashlib.sha256("\n".join(sorted(keys)).encode()).hexdigest()
    if len(keys) != window_count(kind) or digest != WINDOWS[kind][3]:
        raise ValueError("label deal keys do not match the exposure-cleared window")
    return digest


def validate_window(packets, kind, model_sha):
    start = registered_window(kind)
    deals = []
    for shard, packet in zip(range(window_count(kind) // SHARD), packets, strict=True):
        deals.extend(shard_deals(packet, kind, shard, model_sha, start))
    keys = {deal["key"] for deal in deals}
    validate_keys(keys, kind)
    return keys, [row for deal in deals for row in deal["rows"]]


def evaluate_head(trunk, head, panel, *, reference=None, feature_encoder=None, timings=None, before_row=None):
    agree = 0
    reference_agree = changed = 0
    regret = []
    reference_regret = []
    encode = ballot_features if feature_encoder is None else feature_encoder
    for row in panel:
        if before_row is not None:
            before_row()
        started = perf_counter() if timings is not None else None
        candidates = row["candidates"]
        inputs = row["actor"], candidates
        features = encode(trunk, *inputs)
        scores = head.predict(features)[:, 0]
        if not np.isfinite(scores).all():
            raise ValueError("nonfinite declaration choice scores")
        index = int(np.argmax(scores))
        if timings is not None:
            timings.append(perf_counter() - started)
        agree += candidates[index]["cards"] == row["choice"]
        chosen = [option["cards"] for option in candidates].index(row["choice"])
        values = np.asarray(row["values"], dtype=np.float64)
        if values.shape != (len(candidates),) or not np.isfinite(values).all():
            raise ValueError("panel values are incomplete or nonfinite")
        regret.append(max(0.0, float(values[chosen] - values[index])))
        if reference is not None:
            reference_features = features if feature_encoder is None else ballot_features(trunk, *inputs)
            prior = int(np.argmax(reference.predict(reference_features)[:, 0]))
            reference_agree += candidates[prior]["cards"] == row["choice"]
            changed += candidates[prior]["cards"] != candidates[index]["cards"]
            reference_regret.append(max(0.0, float(values[chosen] - values[prior])))
    if not regret:
        raise ValueError("panel contains no admitted examples")
    n = len(regret)
    rate, loss = agree / n, float(np.mean(regret))
    report = dict(admitted=n, agreed=agree, agreement=rate, mean_positive_w64_regret=loss,
                  passed=n >= 256 and rate >= 0.98 and loss <= 0.005)
    if reference is not None:
        prior_loss = float(np.mean(reference_regret))
        report["reference"] = dict(agreement=reference_agree / n, mean_positive_w64_regret=prior_loss,
                                   successor_minus_reference_regret=loss - prior_loss, changed_choices=changed)
    return report


def main():
    from dev.s175.screen_duel import duel

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rt5-pair", type=Path, required=True)
    parser.add_argument("--packages", type=Path, action="append", required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    collect = sub.add_parser("collect")
    collect.add_argument("kind", choices=WINDOWS)
    collect.add_argument("--shard", type=int, required=True)
    collect.add_argument("--out-dir", type=Path, required=True)
    collect.add_argument("--independent", action="store_true")
    evaluate = sub.add_parser("fit-eval")
    evaluate.add_argument("--teacher-dir", type=Path, required=True)
    evaluate.add_argument("--panel-dir", type=Path, required=True)
    evaluate.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if not fast.activate() or rules_profile.active() != rules_profile.DEFAULT:
        parser.error("compiled engine and default rules profile required")
    teacher = _bd64_baseline(args.packages, args.rt5_pair)
    trunk = teacher.make(0).unified_value_model
    if args.action == "collect":
        if args.independent and args.kind != "teacher":
            parser.error("independent collection is restricted to the training split")
        manifest = releases.load(55)
        paths = {}
        for directory in args.packages:
            paths.update(releases.package_paths(manifest, directory))
        incumbent = duel.Side(releases.local_env(manifest, paths))
        output = args.out_dir / f"{args.kind}-{args.shard:02d}.json"
        if output.exists():
            parser.error(f"already exists: {output}")
        result = collect_shard(args.kind, args.shard, teacher, incumbent, trunk.package_sha256,
                               teacher_seed_offset=INDEPENDENT_SEED_OFFSET if args.independent else 0)
    else:
        train_keys, train = load_window(args.teacher_dir, "teacher", trunk.package_sha256)
        panel_keys, panel = load_window(args.panel_dir, "panel", trunk.package_sha256)
        if train_keys & panel_keys:
            raise ValueError("teacher and held-out panel overlap")
        output = args.report
        if output.exists():
            parser.error(f"already exists: {output}")
        head = fit_head(trunk, train)
        result = dict(model_sha=trunk.package_sha256, train_rows=len(train),
                      **evaluate_head(trunk, head, panel), head=head.to_payload())
    # Serialize before exclusive creation so an invalid value cannot leave a partial label shard.
    encoded = json.dumps(result, allow_nan=False) + "\n"
    publish_exclusive_bytes(output, encoded.encode("utf-8"))


if __name__ == "__main__":
    main()
