"""Time paired serving leaf forwards on a pinned polish-cache shard.

The two exports share the frozen projection and trunk of one fit. Each
decision's recorded trick-end row is repeated to form the requested batch
sizes. This controls the amount of fused leaf work and avoids differences
in candidate search, memo hits, and deadline handling. Measure once-per-decision
stem fusion separately. Loading and feature encoding are outside the timings.
Each timing sample totals the work over all selected frames for one arm.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import socket
import sys
from time import perf_counter_ns


THREAD_ENV = (
    "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
    "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS",
)


def _cache_rows(cache, digest, frames, *, dp, dc):
    import numpy as np

    from shengji.ai.unified_readout_numpy import N_CARDS, N_PLANES, N_SCALARS

    with cache.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != digest:
            raise ValueError("cache shard digest differs from its pin")
        source.seek(0)
        with np.load(source, allow_pickle=False) as archive:
            s, c, rows, planes, scalars = (
                archive[name] for name in ("S", "c", "leaf_row", "leaf_planes", "leaf_scalars")
            )
    if (s.ndim != 3 or s.shape[1:] != (N_CARDS, dp) or c.shape != (len(s), dc)
            or rows.ndim != 1 or rows.dtype.kind not in "iu"
            or planes.shape != (len(rows), N_PLANES, N_CARDS) or planes.dtype != np.uint8
            or scalars.shape != (len(rows), N_SCALARS) or scalars.dtype != np.float32
            or not np.isfinite(scalars).all() or np.any(rows < 0) or np.any(rows >= len(s))):
        raise ValueError("wrong shape or row indices in polish cache")
    ends = np.flatnonzero(scalars[:, 2] == 1)
    if len(ends) != len(s) or len(np.unique(rows[ends])) != len(s):
        raise ValueError("expected exactly one trick-end leaf per cached decision")
    # The served readout scores positions still in play. Exact scoring owns
    # terminal positions, in which every hand is empty.
    ends = ends[np.any(planes[ends, :4], axis=(1, 2))]
    if len(ends) < frames:
        raise ValueError("cache has fewer nonterminal trick-end decisions than requested")
    selected = ends[np.random.default_rng(0).choice(len(ends), size=frames, replace=False)]
    contexts = s[rows[selected]].astype(np.float32), c[rows[selected]].astype(np.float32)
    if any(not np.isfinite(part).all() for part in contexts) or np.any(planes[selected] > 2):
        raise ValueError("invalid projected context or card multiplicity")
    return list(zip(zip(*contexts), planes[selected].reshape(frames, -1), scalars[selected]))


def _paired_timings(work, repeats):
    import numpy as np

    samples = np.zeros((repeats, 2), np.int64)
    for i in range(repeats):
        for arm in (i % 2, 1 - i % 2):
            start = perf_counter_ns()
            work(arm)
            samples[i, arm] = perf_counter_ns() - start
    if np.any(samples <= 0):
        raise ValueError("invalid timer sample")
    median = np.median(samples, axis=0)
    p90, p99 = np.quantile(samples, [0.9, 0.99], axis=0)
    return {
        "baseline_median_ns": float(median[0]), "candidate_median_ns": float(median[1]),
        "candidate_over_baseline_median": float(median[1] / median[0]),
        "median_paired_candidate_over_baseline": float(np.median(samples[:, 1] / samples[:, 0])),
        "baseline_p90_ns": float(p90[0]), "candidate_p90_ns": float(p90[1]),
        "baseline_p99_ns": float(p99[0]), "candidate_p99_ns": float(p99[1]),
        "paired_ns": samples.tolist(),
    }


def compare(baseline, candidate, cache, cache_sha, *, frames, repeats, batch_sizes):
    import numpy as np

    from shengji.rl.value_afterstate import OUTCOME_CLASSES, category_signed_level
    from shengji.train.unified_slots import READOUT_BATCH

    if (frames < 1 or repeats < 2 or repeats % 2 or not batch_sizes
            or len(set(batch_sizes)) != len(batch_sizes)
            or any(not 1 <= size <= READOUT_BATCH for size in batch_sizes)):
        raise ValueError("require positive frames, even repeats >= 2 and distinct serving batch sizes")
    projections = [name for name in baseline.r if name.startswith(("card_ln.", "card_proj.", "ctx."))]
    if (baseline.trunk.config != candidate.trunk.config
            or baseline.trunk.w.keys() != candidate.trunk.w.keys()
            or any(not np.array_equal(weight, candidate.trunk.w[name])
                   for name, weight in baseline.trunk.w.items())
            or any(not np.array_equal(baseline.r[name], candidate.r[name]) for name in projections)):
        raise ValueError("packages do not share a frozen trunk and projection")
    arch = baseline.config["readout"]
    rows = _cache_rows(cache, cache_sha, frames, dp=arch["dp"], dc=arch["dc"])
    models = baseline, candidate

    def fuse(arm):
        return [models[arm].fused_stem(context) for context, _, _ in rows]

    bound = [fuse(arm) for arm in range(2)]
    stem_timings = _paired_timings(fuse, repeats)
    support = np.array([category_signed_level(i) for i in range(OUTCOME_CLASSES)], dtype=np.float64)
    timings = {}
    for size in batch_sizes:
        inputs = [(np.repeat(planes[None], size, axis=0), np.repeat(scalars[None], size, axis=0))
                  for _, planes, scalars in rows]

        def score(arm):
            return [models[arm].leaf_value_probs_fused(fused, planes, scalars) @ support
                    for fused, (planes, scalars) in zip(bound[arm], inputs)]

        for arm in range(2):
            if any(values.shape != (size,) or not np.isfinite(values).all() for values in score(arm)):
                raise ValueError("serving leaf scorer returned missing or nonfinite values")
        timings[size] = _paired_timings(score, repeats)
    return {"status": "DIAGNOSTIC", "metric": "fused_trick_end_value_forward",
            "frames": frames, "repeats": repeats, "sample_unit": "total over all frames per arm and repeat",
            "leaves_per_frame": "one recording repeated to batch size",
            "baseline_sha256": baseline.package_sha256, "candidate_sha256": candidate.package_sha256,
            "cache_sha256": cache_sha, "stem_setup_timings": stem_timings,
            "timings_by_batch_size": timings}


def _guard_load5(ceiling, phase):
    load5 = os.getloadavg()[1]
    if not math.isfinite(load5) or not 0 <= load5 <= ceiling:
        raise ValueError(f"{phase} load5 {load5:g} exceeds ceiling {ceiling:g} or is invalid")
    return load5


def _run(args):
    before = _guard_load5(args.max_load5, "starting")
    from shengji.ai.unified_readout_numpy import load_unified_readout_numpy

    report = compare(load_unified_readout_numpy(*args.baseline),
                     load_unified_readout_numpy(*args.candidate),
                     Path(args.cache_shard[0]), args.cache_shard[1],
                     frames=args.frames, repeats=args.repeats, batch_sizes=args.batch_size)
    after = _guard_load5(args.max_load5, "ending")
    return dict(report, load5=[before, after], max_load5=args.max_load5, threads=args.threads,
                host=socket.gethostname(), python_version=platform.python_version(),
                thread_env={name: os.environ[name] for name in THREAD_ENV})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", nargs=2, required=True, metavar=("NPZ", "SHA256"))
    parser.add_argument("--candidate", nargs=2, required=True, metavar=("NPZ", "SHA256"))
    parser.add_argument("--cache-shard", nargs=2, required=True, metavar=("NPZ", "SHA256"))
    parser.add_argument("--batch-size", action="append", type=int, required=True)
    parser.add_argument("--frames", type=int, default=12)
    parser.add_argument("--repeats", type=int, default=100)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--max-load5", type=float, required=True)
    args = parser.parse_args(argv)
    if any(not re.fullmatch(r"[0-9a-f]{64}", pin) for _, pin in (args.baseline, args.candidate, args.cache_shard)):
        parser.error("each input requires a lowercase SHA256 pin")
    if args.threads < 1:
        parser.error("--threads must be positive")
    if not math.isfinite(args.max_load5) or args.max_load5 < 0:
        parser.error("--max-load5 must be finite and nonnegative")
    try:
        if "numpy" in sys.modules:
            raise ValueError("run in a fresh interpreter before NumPy is imported")
        os.environ.update(dict.fromkeys(THREAD_ENV, str(args.threads)))
        report = _run(args)
    except (KeyError, OSError, ValueError) as exc:
        print(f"leaf timing refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
