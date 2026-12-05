"""Fit the larger declare head on two independent, complete training label streams."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path

from shengji.engine import fast, rules_profile
from shengji.luna.atomic_io import publish_exclusive_bytes

from .declare_duel import _bd64_baseline
from .distill_pilot import (
    COUNT, SHARD, INDEPENDENT_SEED_OFFSET, SUCCESSOR_PANEL, WINDOWS, evaluate_head, validate_window,
)
from .distill_student import DeclareHead, fit_head
from .teacher_repeatability import read_sealed_shards

from .joint_candidate import MIN_CALLS, REGRET_CEILING
WIDTH = 128


def average_training(original, independent, *, margin):
    """Join matching ballots and pick the mean target using W64's decision margin."""
    averaged = []
    for left, right in zip(original, independent, strict=True):
        if (left["actor"], left["candidates"]) != (right["actor"], right["candidates"]):
            raise ValueError("independent teacher did not score the same actor ballot")
        if not left["candidates"] or len(left["values"]) != len(left["candidates"]):
            raise ValueError("missing candidate values in the original teacher")
        means = [(a + b) / 2 for a, b in zip(left["values"], right["values"], strict=True)]
        if not all(map(math.isfinite, means)):
            raise ValueError("nonfinite averaged teacher values")
        top = max(range(len(means)), key=means.__getitem__)
        choice = top if means[top] - means[0] > margin else 0
        averaged.append(dict(actor=left["actor"], candidates=left["candidates"],
                             values=means, choice=left["candidates"][choice]["cards"]))
    return averaged


def denoised_training(reference, repeat, *, model_sha, margin):
    if not math.isfinite(margin) or margin < 0:
        raise ValueError("invalid declaration margin")
    for first, second in zip(reference, repeat, strict=True):
        if ("teacher_seed_offset" in first
                or second.get("teacher_seed_offset") != INDEPENDENT_SEED_OFFSET):
            raise ValueError("independent teacher seed stream missing")
        for left, right in zip(first["deals"], second["deals"], strict=True):
            if left["key"] != right["key"] or len(left["rows"]) != len(right["rows"]):
                raise ValueError("independent teacher trajectory differs")
    keys, original = validate_window(reference, "teacher", model_sha)
    repeat_keys, independent = validate_window(repeat, "teacher", model_sha)
    if keys != repeat_keys:
        raise ValueError("independent teacher deal inventories differ")
    return keys, average_training(original, independent, margin=margin)


def load_reference(path, pin, model_sha):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != pin:
        raise ValueError("frozen reference report seal differs")
    report = json.loads(raw)
    head = DeclareHead.from_payload(report["head"])
    if report["model_sha"] != model_sha or head.model_sha != model_sha:
        raise ValueError("frozen reference does not share the successor trunk")
    return head


def fit_and_evaluate(trunk, train, panel, *, regret_aware=False, reference=None):
    fit_options = {"regret_scale": REGRET_CEILING} if regret_aware else {}
    head = fit_head(trunk, train, width=WIDTH, second_layer=True, **fit_options)
    comparison = {"reference": reference} if reference is not None else {}
    metrics = evaluate_head(trunk, head, panel, **comparison)
    metrics["passed"] = metrics["admitted"] >= MIN_CALLS and metrics["mean_positive_w64_regret"] <= REGRET_CEILING
    if regret_aware:
        metrics["regret_loss_scale"] = REGRET_CEILING
    return dict(**metrics, head=head.to_payload(), model_sha=trunk.package_sha256,
                architecture=[WIDTH, WIDTH], train_rows=len(train), regret_ceiling=REGRET_CEILING)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rt5-pair", type=Path, required=True)
    parser.add_argument("--packages", type=Path, action="append", required=True)
    for label in ("original", "repeat", "panel"):
        parser.add_argument(f"--{label}-dir", type=Path, required=True)
        parser.add_argument(f"--{label}-manifest", type=Path, required=True)
        parser.add_argument(f"--{label}-sha", required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--regret-aware", action="store_true",
                        help="Penalize probability on decisions with positive W64 regret")
    parser.add_argument("--reference-report", type=Path)
    parser.add_argument("--reference-sha256")
    args = parser.parse_args()
    if args.regret_aware:
        if args.reference_report is None or args.reference_sha256 is None:
            parser.error("the successor panel requires a frozen reference report and SHA-256")
    elif args.reference_report is not None or args.reference_sha256 is not None:
        parser.error("reference comparison requires --regret-aware")
    if args.report.exists():
        parser.error("report already exists")
    if not fast.activate() or rules_profile.active() != rules_profile.DEFAULT:
        parser.error("compiled engine and default rules profile required")

    def packets(label, kind):
        return read_sealed_shards(getattr(args, f"{label}_dir"), getattr(args, f"{label}_manifest"),
                                  getattr(args, f"{label}_sha"), kind, range(COUNT // SHARD))

    teacher = _bd64_baseline(args.packages, args.rt5_pair).make(0)
    if (teacher.value_declare_served_bury or teacher.value_declare_wait
            or teacher.partner_declare_margin_milli):
        raise ValueError("teacher choice is not the standard paired-value margin")
    trunk = teacher.unified_value_model
    reference = (load_reference(args.reference_report, args.reference_sha256, trunk.package_sha256)
                 if args.regret_aware else None)
    train_keys, train = denoised_training(packets("original", "teacher"), packets("repeat", "teacher"),
                                         model_sha=trunk.package_sha256, margin=teacher.value_declare_margin)
    panel_kind = SUCCESSOR_PANEL if args.regret_aware else "panel"
    panel_keys, panel = validate_window(packets("panel", panel_kind), panel_kind, trunk.package_sha256)
    if train_keys & panel_keys:
        raise ValueError("training and held-out panel overlap")
    report = fit_and_evaluate(trunk, train, panel, regret_aware=args.regret_aware, reference=reference)
    if args.regret_aware:
        report["panel_window"] = WINDOWS[panel_kind][0]
        report["reference_report_sha256"] = args.reference_sha256
    report["input_manifests"] = dict(original=args.original_sha, repeat=args.repeat_sha, panel=args.panel_sha)
    publish_exclusive_bytes(args.report, (json.dumps(report, allow_nan=False) + "\n").encode())


if __name__ == "__main__":
    main()
