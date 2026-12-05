"""Fit the S201 policy head on one pinned, preassigned training cohort."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
import math
from os import fstat
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
from shengji.train import unified_readout

from dev.s201.fit_exposure import read_fit_deals
from dev.s201.policy_recall import cohort_selection
from dev.s201.replayed_policy_loss import PolicyHeadFit
from dev.s201.search_policy_loss import S201_TEMPERATURE


def _indexed_records(source, offsets, digest):
    """Stream selection records and index all play offsets for later replay."""
    position = 0
    for line in source:
        digest.update(line)
        if line.strip():
            row = json.loads(line)
            if row["decision_kind"] == "play":
                group = row["source_ref"].rsplit(":", 2)[0]
                offsets[group].append(position)
            yield row
        position += len(line)


def _read_round(source, offsets):
    rows = []
    for position in offsets:
        source.seek(position)
        rows.append(json.loads(source.readline()))
    return rows


def _file_version(source):
    version = fstat(source.fileno())
    return version.st_size, version.st_mtime_ns, version.st_ctime_ns


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", required=True, type=Path)
    parser.add_argument("--records-sha256", required=True)
    parser.add_argument("--heldout-sha256", required=True,
                        help="Digest of the prospectively assigned held-out cohort")
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--baseline-sha256", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--learning-rate", required=True, type=float)
    parser.add_argument("--epochs", required=True, type=int)
    args = parser.parse_args(argv)
    if not math.isfinite(args.learning_rate) or args.learning_rate <= 0 or args.epochs < 1:
        parser.error("require finite positive learning rate and at least one epoch")
    if re.fullmatch(r"[0-9a-f]{64}", args.heldout_sha256) is None:
        parser.error("expected a full held-out cohort SHA-256")
    if args.heldout_sha256 == args.records_sha256:
        parser.error("training and held-out inputs must differ")
    if args.out.exists():
        parser.error("output already exists")

    with args.records.open("rb") as source:
        version = _file_version(source)
        offsets = defaultdict(list)
        digest = sha256()
        selected, coverage = cohort_selection(_indexed_records(source, offsets, digest))
        if digest.hexdigest() != args.records_sha256:
            parser.error("trajectory JSONL sha256 mismatch")
        if not selected:
            parser.error("training cohort has no eligible plays")

        chosen = defaultdict(list)
        for ref in selected:
            chosen[ref.rsplit(":", 2)[0]].append(ref)

        baseline = load_unified_readout_numpy(args.baseline, args.baseline_sha256)
        config = baseline.config
        model = unified_readout.build(config["trunk"], config["readout"],
                                      outcome_history_width=config["heads"].get("outcome_history_width"))
        fit = PolicyHeadFit(model, baseline, learning_rate=args.learning_rate, temperature=S201_TEMPERATURE)
        losses = []
        ordered_rounds = sorted(chosen)
        for _ in range(args.epochs):
            weighted_loss = 0.0
            for group in ordered_rounds:
                refs = chosen[group]
                loss = float(fit.step(_read_round(source, offsets[group]), refs))
                if not math.isfinite(loss):
                    raise ValueError(f"{group}: nonfinite policy loss")
                weighted_loss += len(refs) * loss
            losses.append(weighted_loss / len(selected))
        if _file_version(source) != version:
            parser.error("trajectory JSONL changed during replay")

    # A concurrent invocation or an existing artifact can never be overwritten.
    with TemporaryDirectory(prefix=".s201-fit-", dir=args.out.parent) as temp:
        candidate = Path(temp) / "policy.npz"
        digest = fit.export(candidate, fit_recipe={
            "records_sha256": args.records_sha256, "baseline_sha256": baseline.package_sha256,
            "heldout_sha256": args.heldout_sha256, "learning_rate": args.learning_rate, "epochs": args.epochs, "temperature": S201_TEMPERATURE,
        })
        exported = load_unified_readout_numpy(candidate, digest)
        _, fit_deals_sha = read_fit_deals(exported.metadata)
        args.out.hardlink_to(candidate)
    print(json.dumps({
        "candidate_sha256": digest, "fit_deals_sha256": fit_deals_sha,
        "fit": exported.metadata["s201_fit_recipe"], "coverage": coverage, "epoch_loss": losses,
    }, allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
