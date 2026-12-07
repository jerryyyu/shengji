"""Fit large-corpus RT5 declare heads with one encoded shard resident at a time."""
from __future__ import annotations

import argparse
from functools import partial
import math
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from shengji.ai.unified_numpy import load_unified_numpy
from shengji.engine import fast, rules_profile
from shengji.luna.atomic_io import publish_exclusive_bytes

from shengji.train import rt6_declare_labels as rt6_labels
from shengji.train.belief_labels import SPLIT_SALT
from shengji.train.declare_aux import JointLabelBatches, parse_shuffle_lineage
from shengji.train.r55_declare_labels import valid_digest

from . import distill_pilot as pilot
from .declare_duel import _bd64_baseline
from .denoised_fit import MIN_CALLS, REGRET_CEILING, load_reference
from .distill_student import (SCALE_SCHEDULE_EPOCHS, SCALE_SHARD_ORDER_SEED, _positive_regret, encode_ballots,
                              export_head, new_head)
from .few_world import FEATURE_SEED, WORLD_COUNTS, ballot_with_worlds
from .scale_teacher import MODEL_SHA, PAIR_SHA
from .teacher_repeatability import iter_sealed_shards


def _encode_batches(trunk, batches, cache, *, guard, feature_encoder):
    paths = []
    sums = squares = None
    ballots = candidates = 0
    for index, deals in enumerate(batches):
        guard()
        rows = [row for deal in deals for row in deal["rows"]]
        if not rows:
            continue
        features, lengths, choices, values = encode_ballots(trunk, rows, feature_encoder=feature_encoder)
        f64 = features.astype(np.float64)
        totals = f64.sum(axis=0)
        power = np.einsum("ij,ij->j", f64, f64)
        sums = totals if sums is None else sums + totals
        squares = power if squares is None else squares + power
        ballots += len(lengths)
        candidates += len(values)
        path = cache / f"{index:04d}.npz"
        np.savez(path, features=features, lengths=lengths, choices=choices, values=values)
        paths.append(path)
    if not candidates:
        raise ValueError("scale training contains no admitted ballots")
    mean = sums / candidates
    scale = np.sqrt(np.maximum(squares / candidates - mean**2, 1e-6))
    return paths, ballots, candidates, mean.astype(np.float32), scale.astype(np.float32)


def prepare_features(trunk, packets, cache, *, guard, holdout_keys, feature_encoder=None):
    kind = pilot.SCALE_TEACHER
    start = pilot.registered_window(kind)
    keys = set()

    def batches():
        for index, packet in zip(range(pilot.window_count(kind) // pilot.SHARD), packets, strict=True):
            guard()
            deals = pilot.shard_deals(packet, kind, index, trunk.package_sha256, start)
            keys.update(deal["key"] for deal in deals)
            if keys & holdout_keys:
                raise ValueError("scale training and held-out panel share a deal")
            yield deals
        pilot.validate_keys(keys, kind)

    return _encode_batches(trunk, batches(), cache, guard=guard, feature_encoder=feature_encoder)


def prepare_rt6_features(trunk, legs, cache, *, guard, holdout_keys, feature_encoder=None):
    seen_keys = set(holdout_keys)

    def deals():
        for store, terminal, digest in legs:
            for deal in rt6_labels.iter_deals(store, terminal, digest, model_sha=trunk.package_sha256,
                                              excluded_keys=seen_keys, before_read=guard):
                seen_keys.add(deal["key"])
                yield deal

    stream = deals()
    batches = iter(lambda: list(islice(stream, pilot.SHARD)), [])
    return _encode_batches(trunk, batches, cache, guard=guard, feature_encoder=feature_encoder)


def prepare_matched_features(trunk, legs, cache, *, lineage, r55_prefix, guard, holdout_keys,
                             excluded_keys_path, feature_encoder=None):
    """Use the unique deals visited by the chosen joint checkpoint."""
    terminals = [leg[2] for leg in legs]
    historical = None if r55_prefix is None else r55_prefix[2]
    if (lineage.get("teacher_sha256") != trunk.package_sha256
            or lineage.get("play_holdout_checked") is not True
            or lineage.get("terminal_sha256") != terminals
            or lineage.get("r55_checkpoint_sha256") != historical):
        raise ValueError("matched control inputs differ from the joint declaration lineage")
    split, width = lineage.get("split"), lineage.get("deals_per_step")
    if (not isinstance(split, dict) or split.get("salt") != SPLIT_SALT
            or not all(type(split.get(key)) in (int, float) and 0 <= split[key] < 1 for key in ("calib", "test"))
            or split["calib"] + split["test"] >= 1 or type(width) is not int or width < 1):
        raise ValueError("invalid joint declaration split or batch width")
    guard()
    if rt6_labels.read_excluded_keys(excluded_keys_path, lineage.get("excluded_keys_sha256")) != holdout_keys:
        raise ValueError("matched control panel differs from the joint declaration exclusion")
    indexed = JointLabelBatches(legs, model_sha=trunk.package_sha256, excluded_keys=holdout_keys,
                                split=split, deals_per_step=width, r55_prefix=r55_prefix, guard=guard,
                                shuffle_seed=parse_shuffle_lineage(lineage))
    stream = indexed.unique_prefix(lineage.get("deals_seen"), guard=guard)
    batches = iter(lambda: list(islice(stream, pilot.SHARD)), [])
    return _encode_batches(trunk, batches, cache, guard=guard, feature_encoder=feature_encoder)


def fit_cached(trunk, cache, *, width, epochs, regret_aware, guard, schedule="pilot"):
    import torch
    from torch.nn import functional as F

    paths, ballots, candidates, center, scale = cache
    net = new_head(len(center), width, True, seed=0)
    optimizer = torch.optim.AdamW(net.parameters(), lr=0.003)
    if schedule not in SCALE_SCHEDULE_EPOCHS:
        raise ValueError("unknown declare optimizer schedule")
    minibatch = schedule == "shard"
    order = np.random.default_rng(SCALE_SHARD_ORDER_SEED)
    for epoch in range(epochs):
        optimizer.zero_grad()
        indices_in_order = order.permutation(len(paths)) if minibatch else range(len(paths))
        for batch_index in indices_in_order:
            path = paths[batch_index]
            guard()
            with np.load(path, allow_pickle=False) as batch:
                inputs = torch.from_numpy((batch["features"] - center) / scale)
                lengths = torch.from_numpy(batch["lengths"])
                choices = torch.from_numpy(batch["choices"])
                values = torch.from_numpy(batch["values"])
            options = torch.arange(int(lengths.max()))[None, :]
            valid = options < lengths[:, None]
            offsets = torch.cat((torch.zeros(1, dtype=lengths.dtype), lengths.cumsum(0)[:-1]))
            indices = (offsets[:, None] + options).masked_fill(~valid, 0)
            predictions = net(inputs)
            logits = predictions[indices, 0].masked_fill(~valid, -torch.inf)
            batch_ballots = len(choices) if minibatch else ballots
            batch_candidates = len(values) if minibatch else candidates
            loss = (F.cross_entropy(logits, choices, reduction="sum") / batch_ballots
                    + F.mse_loss(predictions[:, 1], values, reduction="sum") / batch_candidates)
            if regret_aware:
                costs = _positive_regret(values[indices], choices).masked_fill(~valid, 0)
                loss = loss + (logits.softmax(dim=1) * costs).sum() / (batch_ballots * REGRET_CEILING)
            if not torch.isfinite(loss):
                raise ValueError("nonfinite scale teacher loss")
            loss.backward()
            if minibatch:
                optimizer.step()
                optimizer.zero_grad()
        if not minibatch:
            optimizer.step()
        print(f"schedule={schedule} epoch={epoch + 1} ballots={ballots} candidates={candidates}", flush=True)
    return export_head(trunk, net, center, scale, True)


def evaluate_training_cache(head, cache, *, guard):
    """Score the final head on its training ballots without loading teacher tapes."""
    paths, total, _, _, _ = cache
    agreement, regret, observed = 0, 0.0, 0
    for path in paths:
        guard()
        with np.load(path, allow_pickle=False) as batch:
            scores = head.predict(batch["features"])[:, 0]
            lengths, choices, values = batch["lengths"], batch["choices"], batch["values"]
        if not np.isfinite(scores).all():
            raise ValueError("nonfinite cached declaration predictions")
        start = 0
        for length, target in zip(lengths, choices, strict=True):
            selected = int(np.argmax(scores[start:start + length]))
            agreement += selected == target
            regret += max(0.0, float(values[start + target]) - float(values[start + selected]))
            start += length
        observed += len(lengths)
    if observed != total or not total:
        raise ValueError("cached declaration training coverage differs")
    return dict(admitted=total, agreement=agreement / total, mean_positive_w64_regret=regret / total)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rt5-pair", type=Path, required=True)
    parser.add_argument("--packages", type=Path, action="append", required=True)
    parser.add_argument("--training-dir", type=Path)
    parser.add_argument("--training-manifest", type=Path)
    parser.add_argument("--training-sha")
    parser.add_argument("--rt6-leg", nargs=3, action="append", metavar=("STORE", "TERMINAL", "SHA256"),
                        help="train on a completed RT6 store; repeat for additional legs")
    parser.add_argument("--match-joint-package", nargs=3, metavar=("PATH", "SHA256", "EXCLUDED_KEYS"),
                        help="use the declaration slice visited by this exact exported joint checkpoint")
    parser.add_argument("--r55-prefix", nargs=8,
                        metavar=("ROOT", "CHECKPOINT", "SHA256", "INVENTORY", "SHA256", "MANIFESTS", "SHA256", "FRESH_SHA"),
                        help="sealed historical R55 inputs of the matched joint package")
    parser.add_argument("--panel-dir", type=Path, required=True)
    parser.add_argument("--panel-manifest", type=Path, required=True)
    parser.add_argument("--panel-sha", required=True)
    parser.add_argument("--reference-report", type=Path, required=True)
    parser.add_argument("--reference-sha", required=True)
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--scratch-dir", type=Path, required=True)
    parser.add_argument("--hold", type=Path, action="append", required=True)
    parser.add_argument("--width", type=int, choices=(128, 256), default=128)
    parser.add_argument("--schedule", choices=(*SCALE_SCHEDULE_EPOCHS, "both"), default="shard")
    parser.add_argument("--variant", choices=("plain", "regret-aware", "both"), default="both")
    parser.add_argument("--few-worlds", type=int, choices=WORLD_COUNTS)
    args = parser.parse_args()
    legacy_training = (args.training_dir, args.training_manifest, args.training_sha)
    if (args.rt6_leg and any(legacy_training)) or (not args.rt6_leg and not all(legacy_training)):
        parser.error("supply either sealed RT6 legs or all three scale teacher inputs")
    if ((args.match_joint_package and not args.rt6_leg)
            or (args.r55_prefix and not args.match_joint_package)):
        parser.error("matched controls require RT6 legs and a joint package for any historical prefix")
    if args.match_joint_package and not valid_digest(args.match_joint_package[1]):
        parser.error("matched joint package requires its SHA-256 pin")
    training_window = pilot.WINDOWS[pilot.SCALE_TEACHER][0]
    training_sha = args.training_sha
    if args.rt6_leg:
        training_window = "rt6-sealed-legs"
        terminal_digests = [leg[2] for leg in args.rt6_leg]
        training_sha = sha256(json.dumps(terminal_digests, separators=(",", ":")).encode()).hexdigest()
    encoder = partial(ballot_with_worlds, worlds=args.few_worlds) if args.few_worlds else None

    def guard():
        if any(path.exists() or path.is_symlink() for path in args.hold):
            raise ValueError("HOLD on scale declare fit")

    def packets(label, kind):
        return iter_sealed_shards(getattr(args, f"{label}_dir"), getattr(args, f"{label}_manifest"),
                                  getattr(args, f"{label}_sha"), kind,
                                  range(pilot.window_count(kind) // pilot.SHARD), exact=True, before_read=guard)

    variants = ("plain", "regret-aware") if args.variant == "both" else (args.variant,)
    label = f"scale-k{args.few_worlds}" if args.few_worlds else "scale"
    schedules = tuple(SCALE_SCHEDULE_EPOCHS) if args.schedule == "both" else (args.schedule,)
    outputs = {(schedule, name): args.report_dir / f"{label}-{args.width}-{name}-{schedule}.json"
               for schedule in schedules for name in variants}
    if any(path.exists() or path.is_symlink() for path in outputs.values()):
        parser.error("scale fit report already exists")
    guard()
    if not fast.activate() or rules_profile.active() != rules_profile.DEFAULT:
        parser.error("compiled engine and default rules profile required")
    if sha256(args.rt5_pair.read_bytes()).hexdigest() != PAIR_SHA:
        parser.error("RT5 pair seal differs")
    trunk = _bd64_baseline(args.packages, args.rt5_pair).make(0).unified_value_model
    if trunk.package_sha256 != MODEL_SHA:
        parser.error("scale fit requires the pinned RT5 A trunk")
    reference = load_reference(args.reference_report, args.reference_sha, MODEL_SHA)
    panel_kind = pilot.SUCCESSOR_PANEL
    panel_keys, panel = pilot.validate_window(packets("panel", panel_kind), panel_kind, MODEL_SHA)
    with TemporaryDirectory(prefix="udv-features-", dir=args.scratch_dir) as directory:
        cache_options = dict(guard=guard, holdout_keys=panel_keys, feature_encoder=encoder)
        if args.match_joint_package:
            guard()
            package, training_sha, excluded = args.match_joint_package
            joint = load_unified_numpy(Path(package), sha256=training_sha)
            lineage = joint.metadata.get("declare") or {}
            cache = prepare_matched_features(trunk, args.rt6_leg, Path(directory),
                                             lineage=lineage, r55_prefix=args.r55_prefix,
                                             excluded_keys_path=excluded, **cache_options)
            training_window = "joint-declaration-exposure"
        elif args.rt6_leg:
            cache = prepare_rt6_features(trunk, args.rt6_leg, Path(directory), **cache_options)
        else:
            cache = prepare_features(trunk, packets("training", pilot.SCALE_TEACHER),
                                     Path(directory), **cache_options)
        for (schedule, name), output in outputs.items():
            epochs = SCALE_SCHEDULE_EPOCHS[schedule]
            head = fit_cached(trunk, cache, width=args.width, epochs=epochs, schedule=schedule,
                              regret_aware=name == "regret-aware", guard=guard)
            train = evaluate_training_cache(head, cache, guard=guard)
            guard()
            elapsed = [] if encoder is not None else None
            metrics = pilot.evaluate_head(trunk, head, panel, reference=reference,
                                          feature_encoder=encoder, timings=elapsed, before_row=guard)
            if elapsed is not None:
                metrics["few_worlds"] = args.few_worlds
                metrics["world_feature_seed"] = FEATURE_SEED
                metrics["local_features_and_head_p99_seconds"] = sorted(elapsed)[math.ceil(0.99 * len(elapsed)) - 1]
            metrics["passed"] = (metrics["admitted"] >= MIN_CALLS
                                 and metrics["mean_positive_w64_regret"] <= REGRET_CEILING)
            report = dict(**metrics, invalid=0, architecture=[args.width, args.width], model_sha=MODEL_SHA,
                          head=head.to_payload(), train_rows=cache[1], train_candidates=cache[2],
                          training_window=training_window,
                          panel_window=pilot.WINDOWS[panel_kind][0], reference_report_sha256=args.reference_sha,
                          input_manifests=dict(training=training_sha, panel=args.panel_sha),
                          variant=name, regret_ceiling=REGRET_CEILING, epochs=epochs,
                          schedule=schedule, train_metrics=train, train_shards=len(cache[0]),
                          optimizer_steps=epochs * (len(cache[0]) if schedule == "shard" else 1))
            if schedule == "shard":
                report["shard_order_seed"] = SCALE_SHARD_ORDER_SEED
            if args.rt6_leg:
                report["rt6_terminal_sha256"] = terminal_digests
            if args.match_joint_package:
                report["matched_joint_package_sha256"] = training_sha
                report["matched_declare_deals_seen"] = lineage["deals_seen"]
                if args.r55_prefix:
                    report["r55_checkpoint_sha256"] = args.r55_prefix[2]
            guard()
            publish_exclusive_bytes(output, (json.dumps(report, allow_nan=False) + "\n").encode())


if __name__ == "__main__":
    main()
