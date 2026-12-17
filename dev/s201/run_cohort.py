"""Run the sealed S201 paired-cohort diagnostic or inspect its input metadata."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import resource
import sys
import time

from dev.s201 import fit_policy_head, policy_recall
from dev.s201.materialize_cohort import materialize_sealed
from server.scripts.prepare_belief_cache import sealed_leg
from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
from shengji.harvest.trajectory import MANIFEST_SCHEMA
from shengji.luna.atomic_io import publish_exclusive_bytes


def inspect(store, terminal, cohort_path, cohort_sha):
    if cohort_path.is_symlink() or cohort_path.stat().st_size > 16 << 10:
        raise ValueError("expected a bounded regular cohort reservation")
    raw = cohort_path.read_bytes()
    if sha256(raw).hexdigest() != cohort_sha:
        raise ValueError("cohort reservation sha256 differs")
    plan = json.loads(raw)
    source = plan["source"]
    terminal_sha = source["terminal_sha256"]
    manifest, manifest_sha = sealed_leg(store, terminal, terminal_sha)
    if (manifest["schema"] != MANIFEST_SCHEMA or manifest["clusters"] != len(manifest["shards"])
            or manifest["rounds"] != 2 * len(manifest["shards"])
            or (manifest_sha, manifest["identity"]["git_sha"], manifest["run_id"])
            != (source["manifest_sha256"], source["head"], source["run_id"])):
        raise ValueError("cohort source differs from the sealed store")

    spans = {}
    for name in ("fit", "holdout"):
        split = plan["splits"][name]
        lo, hi = split["clusters"]
        key_sha = split["deal_keys_sha256"]
        if (type(lo) is not int or type(hi) is not int or not 0 <= lo < hi <= len(manifest["shards"])
                or split["rounds"] != 2 * (hi - lo)
                or split["seed_span"] != [manifest["seed0"] + lo, manifest["seed0"] + hi]
                or re.fullmatch(r"[0-9a-f]{64}", key_sha) is None):
            raise ValueError(f"invalid {name} cohort reservation")
        spans[name] = dict(split, bytes=sum(shard["bytes"] for shard in manifest["shards"][lo:hi]))
    fit_lo, fit_hi = spans["fit"]["clusters"]
    test_lo, test_hi = spans["holdout"]["clusters"]
    if max(fit_lo, test_lo) < min(fit_hi, test_hi) or spans["fit"]["deal_keys_sha256"] == spans["holdout"]["deal_keys_sha256"]:
        raise ValueError("fit and holdout cohort reservations must be disjoint")
    return manifest, dict(cohort_sha256=cohort_sha, source=source, splits=spans)


def publish(path, data):
    publish_exclusive_bytes(path, (json.dumps(data, sort_keys=True, allow_nan=False) + "\n").encode())


def run(out, store, manifest, plan, baseline, baseline_sha, learning_rate, epochs):
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    baseline_model = load_unified_readout_numpy(baseline, baseline_sha)
    out.mkdir()
    source = plan["source"]
    elapsed = {}
    started = time.monotonic()
    materialized = {}
    for name, split in plan["splits"].items():
        start, end = split["clusters"]
        result = materialize_sealed(store, manifest, source["manifest_sha256"], source["terminal_sha256"],
                                    start, end - start, out / f"{name}.jsonl",
                                    deal_keys_sha=split["deal_keys_sha256"])
        materialized[name] = result
        publish(out / f"{name}-materialized.json", result)
    elapsed["materialize"] = time.monotonic() - started

    base_args = ["--baseline", str(baseline), "--baseline-sha256", baseline_sha]
    candidate = out / "candidate.npz"
    holdout_sha = materialized["holdout"]["records_sha256"]
    started = time.monotonic()
    fit = fit_policy_head.main([
        *base_args, "--records", str(out / "fit.jsonl"),
        "--records-sha256", materialized["fit"]["records_sha256"], "--heldout-sha256", holdout_sha,
        "--out", str(candidate), "--learning-rate", str(learning_rate), "--epochs", str(epochs),
    ], emit=False, baseline=baseline_model)
    elapsed["fit"] = time.monotonic() - started
    publish(out / "fit-report.json", fit)

    started = time.monotonic()
    recall = policy_recall.main([
        *base_args, "--records", str(out / "holdout.jsonl"), "--records-sha256", holdout_sha,
        "--all-eligible", "--candidate", str(candidate), "--candidate-sha256", fit["candidate_sha256"],
    ], emit=False, baseline=baseline_model)
    elapsed["recall"] = time.monotonic() - started
    publish(out / "recall-report.json", recall)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result = dict(plan=plan, elapsed_seconds=elapsed, peak_rss_bytes=peak if sys.platform == "darwin" else peak * 1024,
                  candidate_sha256=fit["candidate_sha256"], recall_gate=recall["recall_gate"])
    publish(out / "result.json", result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("store", "terminal", "cohort"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--cohort-sha256", required=True)
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--baseline-sha256")
    parser.add_argument("--learning-rate", type=float)
    parser.add_argument("--epochs", type=int)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if not args.inspect and (
            args.out is None or args.baseline is None or not args.baseline.is_file()
            or not re.fullmatch(r"[0-9a-f]{64}", args.baseline_sha256 or "")
            or args.learning_rate is None or not math.isfinite(args.learning_rate) or args.learning_rate <= 0
            or args.epochs is None or args.epochs < 1):
        parser.error("running requires an output, a pinned baseline, positive learning rate and epochs")
    manifest, plan = inspect(args.store, args.terminal, args.cohort, args.cohort_sha256)
    result = plan if args.inspect else run(args.out, args.store, manifest, plan, args.baseline,
                                           args.baseline_sha256, args.learning_rate, args.epochs)
    print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
