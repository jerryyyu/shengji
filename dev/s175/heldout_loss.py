"""Compare unified readout checkpoints on the same supplied extracts.

Belief is the unscaled per-copy training loss, independent of served temperature.
"""
import argparse
import json
import math
from pathlib import Path
from statistics import NormalDist

import numpy as np
import torch

from shengji import releases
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
Z95 = NormalDist().inv_cdf(.975)
ROW_TARGETS = ("X", "M", "Y", "q_target", "pol_target")
LEAF_TARGETS = ("leaf_k", "leaf_scalars", "leaf_has_reply", "leaf_reply_hand", "leaf_reply")
ROW_OUTPUTS = ("belief", "q", "policy")
LEAF_OUTPUTS = ("leaf_value", "leaf_reply")


def _check_exposure(path, saved, roots, *, baseline=False):
    run = saved.get("run")
    if run is None and baseline:
        packages = releases.load(55)["packages"]
        init = saved.get("initialization") or {}
        if (init.get("unified_sha256") == packages["ut-rt4-e2951d35"]["sha256"]
                and init.get("belief_sha256") == packages["ut-rt4-belief-35e225cf"]["sha256"]):
            # The warm initializer is converted directly from served weights.
            return
    if not isinstance(run, dict) or not run.get("data") or "calib_data" not in run:
        raise ValueError(f"{path}: missing train/calibration roots")
    for split in ("data", "calib_data"):
        values = run[split]
        if split == "calib_data" and values is None:
            continue
        if not isinstance(values, list) or not all(isinstance(value, str) and value for value in values):
            raise ValueError(f"{path}: malformed run.{split}")
        for value in values:
            training = Path(value)
            if not training.is_absolute():
                raise ValueError(f"{path}: run.{split} root must be absolute: {value}")
            training = training.resolve()
            for root in roots:
                if root.is_relative_to(training) or training.is_relative_to(root):
                    raise ValueError(f"{path}: extract {root} overlaps run.{split} root {training}")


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


def _clusters(deal_ids, batch):
    """Keep the row and leaf targets for each deal, with leaf rows local to that deal."""
    deals, row_deal = np.unique(deal_ids, return_inverse=True)
    leaf_deal = row_deal[batch["leaf_row"].numpy()]
    for group, deal in enumerate(deals):
        rows = torch.from_numpy(np.flatnonzero(row_deal == group))
        leaves = torch.from_numpy(np.flatnonzero(leaf_deal == group))
        targets = {key: batch[key][rows] for key in ROW_TARGETS}
        targets.update({key: batch[key][leaves] for key in LEAF_TARGETS})
        targets["leaf_row"] = torch.searchsorted(rows, batch["leaf_row"][leaves])
        yield int(deal), rows, leaves, targets


def _cluster_totals(outputs, rows, leaves, targets):
    selected = {key: outputs[key][rows] for key in ROW_OUTPUTS}
    selected.update({key: outputs[key][leaves] for key in LEAF_OUTPUTS})
    losses = ur.losses(lambda _targets: selected, targets)
    sums, counts = [], []
    for head, (sum_key, count_key) in LOSSES.items():
        total = float(losses[sum_key])
        count = float(losses[count_key])
        if not math.isfinite(total):
            raise ValueError(f"{head}: nonfinite batch loss")
        if not count.is_integer() or count < 0:
            raise ValueError(f"{head}: invalid target count")
        sums.append(total)
        counts.append(int(count))
    return np.asarray(sums, dtype=np.float64), counts


def _head_result(baseline, candidate, counts, head):
    supported = counts > 0
    deals = int(np.count_nonzero(supported))
    count = int(counts.sum())
    if not count:
        raise ValueError(f"{head}: no scored targets")
    if deals < 2:
        raise ValueError(f"{head}: fewer than two deals with scored targets")
    baseline_loss = math.fsum(baseline) / count
    candidate_loss = math.fsum(candidate) / count
    paired = candidate[supported] - baseline[supported]
    delta = math.fsum(paired) / count
    # The ratio estimator's deal-level residual accounts for unequal target counts.
    residual = paired - delta * counts[supported]
    se = math.sqrt(deals / (deals - 1) * math.fsum(residual ** 2)) / count
    direction = "lower" if delta < 0 else "higher" if delta > 0 else "equal"
    return dict(count=count, deals=deals, baseline_loss=baseline_loss, candidate_loss=candidate_loss,
                delta=delta, point_direction=direction, delta_se=se,
                delta_ci95=[delta - Z95 * se, delta + Z95 * se])


def compare(baseline, candidates, parts, *, rounds_per_batch=16):
    """Pool losses and compute paired intervals over distinct deal hashes."""
    if rounds_per_batch < 1 or not candidates:
        raise ValueError("expected positive rounds per batch and at least one candidate")
    models = [baseline, *candidates.values()]
    for model in models:
        model.eval()
    sums_by_deal, counts_by_deal = {}, {}
    with torch.inference_mode():
        for part in parts:
            for rounds, rows in bs.round_batches(part, rounds_per_batch, None):
                batch = us.to_device(ur.make_batch(part, rounds, rows), "cpu")
                clusters = list(_clusters(part["deal"][rows], batch))
                reference = {}
                for model_index, model in enumerate(models):
                    outputs = model(batch)
                    for deal, row_ids, leaf_ids, targets in clusters:
                        sums, counts = _cluster_totals(outputs, row_ids, leaf_ids, targets)
                        if model_index == 0:
                            reference[deal] = counts
                            if deal not in sums_by_deal:
                                sums_by_deal[deal] = np.zeros((len(models), len(LOSSES)))
                                counts_by_deal[deal] = np.zeros(len(LOSSES), dtype=np.int64)
                            counts_by_deal[deal] += counts
                        elif counts != reference[deal]:
                            raise ValueError("unpaired target counts")
                        sums_by_deal[deal][model_index] += sums

    if not sums_by_deal:
        raise ValueError("no scored targets")
    sums = np.stack(tuple(sums_by_deal.values()))
    counts = np.stack(tuple(counts_by_deal.values()))
    if not np.isfinite(sums).all():
        raise ValueError("nonfinite pooled loss")
    return {
        name: {
            head: _head_result(sums[:, 0, head_index], sums[:, model_index, head_index],
                               counts[:, head_index], head)
            for head_index, head in enumerate(LOSSES)
        }
        for model_index, name in enumerate(candidates, start=1)
    }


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
    roots = [Path(path).resolve() for path in args.data]
    torch.set_num_threads(args.threads)
    baseline, saved = ur.load_checkpoint(args.baseline)
    _check_exposure(args.baseline, saved, roots, baseline=True)
    candidates = {}
    for path in args.candidate:
        candidates[path], saved = ur.load_checkpoint(path)
        _check_exposure(path, saved, roots)

    entries, coverage = _entries(args.data)
    index = us.OutcomeIndex(us.parse_store_map(args.store_map))
    verified = bs._Verified()
    parts = (us.load_unified_part(entry, verified, index) for entry in entries)
    comparisons = compare(baseline, candidates, parts, rounds_per_batch=args.rounds_per_batch)
    print(json.dumps(dict(rows_by_extract=coverage, cluster_unit="deal", candidates=comparisons),
                     allow_nan=False, indent=2))



if __name__ == "__main__":
    main()
