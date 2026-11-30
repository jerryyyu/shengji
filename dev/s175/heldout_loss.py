"""Compare unified readout checkpoints on the same supplied extracts.

Belief is the unscaled per-copy training loss, independent of served temperature.
"""
import argparse
import json
import math
from pathlib import Path

import torch

from shengji.train import belief_seq as bs
from shengji.train import unified_readout as ur
from shengji.train import unified_seq as us


LOSSES = {
    "belief": ("belief_sum", "belief_n"),
    "q": ("q_sum", "rows"),
    "policy": ("p_sum", "rows"),
    "value": ("v_sum", "leaves"),
    "reply": ("r_sum", "replies"),
}
SPLITS = ("train", "calib", "test")


def _entries(data):
    roots = [Path(path).resolve(strict=True) for path in data]
    if not roots or len(set(roots)) != len(roots):
        raise ValueError("expected distinct extract roots")

    entries, coverage = [], {}
    seen = set()
    for path in data:
        split_rows = {}
        for split in SPLITS:
            group = us.entries_for([path], split)
            split_rows[split] = sum(entry["rows"] for entry in group)
            for entry in group:
                shard = (entry["sha256"], entry["hist_sha256"])
                if shard in seen:
                    raise ValueError(f"{path}: duplicate feature/history shard in {split}")
                seen.add(shard)
            entries.extend(group)
        if not sum(split_rows.values()):
            raise ValueError(f"{path}: extract has no rows")
        coverage[path] = split_rows
    return entries, coverage


def _batch_totals(model, batch):
    losses = ur.losses(model, batch)
    sums, counts = {}, {}
    for head, (sum_key, count_key) in LOSSES.items():
        total = float(losses[sum_key])
        count = float(losses[count_key])
        if not math.isfinite(total):
            raise ValueError(f"{head}: nonfinite batch loss")
        if not count.is_integer() or count < 0:
            raise ValueError(f"{head}: invalid target count")
        sums[head], counts[head] = total, int(count)
    return sums, counts


def compare(baseline, candidates, parts, *, rounds_per_batch=16):
    """Pool the unweighted training losses using the actual targets per head."""
    if rounds_per_batch < 1 or not candidates:
        raise ValueError("expected positive rounds per batch and at least one candidate")
    models = [baseline, *candidates.values()]
    for model in models:
        model.eval()
    totals = [dict.fromkeys(LOSSES, 0.0) for model in models]
    counts = dict.fromkeys(LOSSES, 0)
    with torch.inference_mode():
        for part in parts:
            for rounds, rows in bs.round_batches(part, rounds_per_batch, None):
                batch = us.to_device(ur.make_batch(part, rounds, rows), "cpu")
                reference_counts = None
                for model, pooled in zip(models, totals, strict=True):
                    sums, score_counts = _batch_totals(model, batch)
                    if reference_counts is None:
                        reference_counts = score_counts
                    elif score_counts != reference_counts:
                        raise ValueError("unpaired target counts")
                    for head, total in sums.items():
                        pooled[head] += total
                for head, count in reference_counts.items():
                    counts[head] += count

    for head, count in counts.items():
        if not count:
            raise ValueError(f"{head}: no scored targets")
    for pooled in totals:
        if not all(math.isfinite(total) for total in pooled.values()):
            raise ValueError("nonfinite pooled loss")
    reference, *evaluated = totals
    comparisons = {}
    for name, scores in zip(candidates, evaluated, strict=True):
        heads = {}
        for head, count in counts.items():
            baseline_loss = reference[head] / count
            candidate_loss = scores[head] / count
            delta = candidate_loss - baseline_loss
            direction = "lower" if delta < 0 else "higher" if delta > 0 else "equal"
            heads[head] = dict(count=count, baseline_loss=baseline_loss, candidate_loss=candidate_loss,
                               delta=delta, direction=direction)
        comparisons[name] = heads
    return comparisons


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True, action="append")
    parser.add_argument("--data", nargs="+", required=True, help="extract roots whose splits form the held-out cohort")
    parser.add_argument("--store-map", action="append", default=[])
    parser.add_argument("--rounds-per-batch", default=16, type=int)
    parser.add_argument("--threads", default=1, type=int)
    args = parser.parse_args(argv)
    if args.threads < 1 or args.rounds_per_batch < 1:
        parser.error("threads and rounds per batch must be positive")
    if len({Path(path).resolve(strict=True) for path in args.candidate}) != len(args.candidate):
        parser.error("candidate paths must be distinct")
    entries, coverage = _entries(args.data)
    index = us.OutcomeIndex(us.parse_store_map(args.store_map))
    verified = bs._Verified()
    parts = (us.load_unified_part(entry, verified, index) for entry in entries)

    torch.set_num_threads(args.threads)
    baseline, _ = ur.load_checkpoint(args.baseline)
    candidates = {path: ur.load_checkpoint(path)[0] for path in args.candidate}
    comparisons = compare(baseline, candidates, parts, rounds_per_batch=args.rounds_per_batch)
    print(json.dumps(dict(rows_by_extract=coverage, candidates=comparisons), allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
