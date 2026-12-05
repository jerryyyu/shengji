"""Fit large-corpus RT5 declare heads with one encoded shard resident at a time."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from functools import partial
import math
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np

from shengji.engine import fast, rules_profile
from shengji.luna.atomic_io import publish_exclusive_bytes

from . import distill_pilot as pilot, scale_feature_cache, tranche_teacher
from .declare_duel import _bd64_baseline
from .denoised_fit import MIN_CALLS, REGRET_CEILING, load_reference
from .distill_student import (SCALE_SCHEDULE_EPOCHS, SCALE_SHARD_ORDER_SEED, _positive_regret, encode_ballots,
                              export_head, new_head)
from .few_world import FEATURE_SEED, WORLD_COUNTS, ballot_with_worlds
from .scale_teacher import MODEL_SHA, PAIR_SHA
from .teacher_repeatability import iter_sealed_shards


def fresh_deal_batches(trunk, packets):
    kind = pilot.SCALE_TEACHER
    start = pilot.registered_window(kind)
    keys = set()
    indices = range(pilot.window_count(kind) // pilot.SHARD)
    for index, packet in zip(indices, packets, strict=True):
        deals = pilot.shard_deals(packet, kind, index, trunk.package_sha256, start)
        keys.update(deal["key"] for deal in deals)
        yield deals
    pilot.validate_keys(keys, kind)


def prepare_features(trunk, packets, cache, *, guard, holdout_keys, feature_encoder=None, historical=()):
    keys, paths = set(), []
    sums = squares = None
    ballots = candidates = 0
    for index, deals in enumerate(chain(fresh_deal_batches(trunk, packets), historical)):
        guard()
        shard_keys = {deal["key"] for deal in deals}
        if shard_keys & holdout_keys:
            raise ValueError("scale training and held-out panel share a deal")
        if len(shard_keys) != len(deals) or shard_keys & keys:
            raise ValueError("scale training repeats a deal")
        keys.update(shard_keys)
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
    for label in ("training", "panel"):
        parser.add_argument(f"--{label}-dir", type=Path, required=True)
        parser.add_argument(f"--{label}-manifest", type=Path, required=True)
        parser.add_argument(f"--{label}-sha", required=True)
    parser.add_argument("--reference-report", type=Path, required=True)
    parser.add_argument("--reference-sha", required=True)
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--scratch-dir", type=Path, required=True)
    parser.add_argument("--feature-cache", type=Path, help="retain or reuse a sealed feature cache")
    parser.add_argument("--feature-cache-sha", help="pin a previously sealed feature cache")
    parser.add_argument("--hold", type=Path, action="append", required=True)
    parser.add_argument("--width", type=int, choices=(128, 256), action="append",
                        help="repeat for multiple widths sharing one encoded training cache (default: 128)")
    parser.add_argument("--schedule", choices=(*SCALE_SCHEDULE_EPOCHS, "both"), default="shard")
    parser.add_argument("--variant", choices=("plain", "regret-aware", "both"), default="both")
    parser.add_argument("--few-worlds", type=int, choices=WORLD_COUNTS)
    tranche_paths = ("tranche-root", "tranche-checkpoint", "tranche-inventory", "tranche-source-manifests")
    tranche_shas = ("tranche-checkpoint-sha", "tranche-inventory-sha", "tranche-source-manifests-sha")
    for option in tranche_paths:
        parser.add_argument(f"--{option}", type=Path)
    for option in tranche_shas:
        parser.add_argument(f"--{option}")
    args = parser.parse_args()
    tranche_options = [getattr(args, name.replace("-", "_")) for name in (*tranche_paths, *tranche_shas)]
    if any(tranche_options) and not all(tranche_options):
        parser.error("tranche training requires the checkpoint and source inventory pins")
    if args.feature_cache_sha is not None and args.feature_cache is None:
        parser.error("--feature-cache-sha requires --feature-cache")
    widths = args.width or [128]
    if len(widths) != len(set(widths)):
        parser.error("scale fit widths must be distinct")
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
    outputs = {(width, schedule, name): args.report_dir / f"{label}-{width}-{name}-{schedule}.json"
               for width in widths for schedule in schedules for name in variants}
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
    historical = ()
    training_sha = args.training_sha
    if args.tranche_checkpoint is not None:
        legs = tranche_teacher.load_legs(args.tranche_inventory, args.tranche_inventory_sha,
                                         args.tranche_source_manifests, args.tranche_source_manifests_sha)
        training_sha = args.tranche_checkpoint_sha
        historical = tranche_teacher.iter_checkpoint_deals(
            args.tranche_root, args.tranche_checkpoint, training_sha, legs, before_read=guard,
            model_sha=MODEL_SHA, fresh_sha=args.training_sha, inventory_sha=args.tranche_inventory_sha,
            source_manifests_sha=args.tranche_source_manifests_sha,
        )
    cache_identity = None
    if args.feature_cache is not None:
        cache_identity = dict(source=scale_feature_cache.cache_source(), model_sha=MODEL_SHA,
                              fresh_sha=args.training_sha, training_sha=training_sha, panel_sha=args.panel_sha,
                              few_worlds=args.few_worlds, feature_seed=FEATURE_SEED if args.few_worlds else None,
                              inventory_sha=args.tranche_inventory_sha,
                              source_manifests_sha=args.tranche_source_manifests_sha)
    panel_kind = pilot.SUCCESSOR_PANEL
    panel_keys, panel = pilot.validate_window(packets("panel", panel_kind), panel_kind, MODEL_SHA)
    def prepare(directory):
        return prepare_features(trunk, packets("training", pilot.SCALE_TEACHER), directory,
                                guard=guard, holdout_keys=panel_keys, feature_encoder=encoder, historical=historical)

    cache_dir = (nullcontext(args.feature_cache) if args.feature_cache is not None
                 else TemporaryDirectory(prefix="udv-features-", dir=args.scratch_dir))
    with cache_dir as directory:
        cache_sha = None
        started = perf_counter()
        if args.feature_cache is None:
            cache = prepare(Path(directory))
        else:
            cache, cache_sha = scale_feature_cache.load_or_prepare(
                directory, cache_identity, guard=guard, prepare=prepare, expected_sha=args.feature_cache_sha)
            print(f"feature_cache_sha256={cache_sha}", flush=True)
        feature_seconds = perf_counter() - started
        for (width, schedule, name), output in outputs.items():
            started = perf_counter()
            epochs = SCALE_SCHEDULE_EPOCHS[schedule]
            head = fit_cached(trunk, cache, width=width, epochs=epochs, schedule=schedule,
                              regret_aware=name == "regret-aware", guard=guard)
            fit_seconds = perf_counter() - started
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
            report = dict(**metrics, invalid=0, architecture=[width, width], model_sha=MODEL_SHA,
                          head=head.to_payload(), train_rows=cache[1], train_candidates=cache[2],
                          training_window=pilot.WINDOWS[pilot.SCALE_TEACHER][0],
                          panel_window=pilot.WINDOWS[panel_kind][0], reference_report_sha256=args.reference_sha,
                          input_manifests=dict(training=training_sha, panel=args.panel_sha),
                          variant=name, regret_ceiling=REGRET_CEILING, epochs=epochs,
                          fit_seconds=fit_seconds, schedule=schedule, train_metrics=train,
                          train_shards=len(cache[0]),
                          optimizer_steps=epochs * (len(cache[0]) if schedule == "shard" else 1))
            if schedule == "shard":
                report["shard_order_seed"] = SCALE_SHARD_ORDER_SEED
            feature_time_key = ("training_cache_verify_seconds" if args.feature_cache_sha is not None
                                else "training_encode_seconds")
            report[feature_time_key] = feature_seconds
            if cache_sha is not None:
                report["feature_cache_sha256"] = cache_sha
            guard()
            publish_exclusive_bytes(output, (json.dumps(report, allow_nan=False) + "\n").encode())


if __name__ == "__main__":
    main()
