"""Price paired label-off and label-on trajectory probes from terminal metadata."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re


MAX_PROBE_ROUNDS = 256
MAX_METADATA_BYTES = 2 << 20
FAULT_COUNTS = ("short_searches", "play_fallback", "bury_fallback", "bury_belief_fallbacks")


def _read(path, digest):
    if (not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)
            or path.resolve() != path or not path.is_file()):
        raise ValueError(f"expected canonical sealed metadata: {path}")
    with path.open("rb") as stream:
        raw = stream.read(MAX_METADATA_BYTES + 1)
    if len(raw) > MAX_METADATA_BYTES or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"metadata size or digest differs: {path.name}")
    return json.loads(raw)


def _probe(store, terminal, digest):
    end = _read(terminal, digest)
    if (end.get("status"), end.get("returncode"), end.get("lock_retained"), end.get("resume")) != (
            "completed", 0, False, False):
        raise ValueError("pricing requires a fresh completed probe")
    seal = end["leg_seal"]
    rounds = seal["rounds"]
    if type(rounds) is not int or not 2 <= rounds <= MAX_PROBE_ROUNDS or rounds % 2:
        raise ValueError("expected a bounded mirrored probe")
    manifest = _read(store / "manifest.json", seal["manifest_sha256"])
    runtime = _read(store / "runtime.json", seal["runtime_sha256"])
    n = rounds // 2
    workers = runtime["workers"]
    if (manifest["run_id"] != seal["run_id"] or manifest["rounds"] != rounds
            or manifest["seed0"] != seal["seed0"] or manifest["clusters"] != n
            or len(manifest["shards"]) != n
            or runtime["clusters"] != dict(requested=n, reused=[], generated=list(range(n)), failed=[])
            or runtime["resume"] is not False or runtime["fast_engine"] is not True
            or manifest["identity"]["fast_engine"] is not True or manifest["identity"]["git_dirty"] is not False
            or type(workers) is not int or not 1 <= workers <= n
            or any(manifest["counts"].get(name, 0) != 0 for name in FAULT_COUNTS)):
        raise ValueError("probe coverage, source, runtime or quality differs")
    if not all(type(v) in (int, float) and math.isfinite(v) and v > 0
               for v in (end["elapsed"], runtime["wall_secs"], seal["sidecar_bytes"])):
        raise ValueError("invalid probe cost")
    return manifest, runtime, end, seal


def compare(control, labeled, *, target_rounds, ceiling_seconds):
    base, base_run, base_end, base_seal = _probe(*control)
    labels, labeled_run, labeled_end, labeled_seal = _probe(*labeled)
    settings = lambda manifest: {k: v for k, v in manifest["config"].items()
                                 if k not in ("run_id", "declare_teacher")}
    runtime_keys = ("host", "platform", "python", "logical_cpus", "workers", "split_tail_mirrors", "merge")
    if (base["seed0"] != labels["seed0"] or base["rounds"] != labels["rounds"]
            or base["identity"] != labels["identity"] or settings(base) != settings(labels)
            or any(base_run.get(key) != labeled_run.get(key) for key in runtime_keys)
            or "declare_teacher" in base["config"] or "declare_teacher" in base_seal
            or not labels["config"].get("declare_teacher")):
        raise ValueError("paired probes must match apart from the label option")
    teacher = labeled_seal["declare_teacher"]
    if (type(teacher["rows"]) is not int or teacher["rows"] <= 0
            or type(teacher["worker_seconds"]) not in (int, float)
            or not math.isfinite(teacher["worker_seconds"]) or teacher["worker_seconds"] <= 0):
        raise ValueError("labeled probe has no valid teacher cost and coverage")
    rounds = labels["rounds"]
    projected = labeled_end["elapsed"] * target_rounds / rounds
    return dict(rounds=rounds, host=base_run["host"], workers=base_run["workers"],
                wall_seconds=dict(control=base_end["elapsed"], labeled=labeled_end["elapsed"]),
                generation_seconds=dict(control=base_run["wall_secs"], labeled=labeled_run["wall_secs"]),
                generation_overhead_share=labeled_run["wall_secs"] / base_run["wall_secs"] - 1,
                sidecar_bytes=dict(control=base_seal["sidecar_bytes"], labeled=labeled_seal["sidecar_bytes"]),
                declare_teacher=teacher, target_rounds=target_rounds, wall_ceiling_seconds=ceiling_seconds,
                linear_projection_seconds=projected, projection_within_ceiling=projected <= ceiling_seconds)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("control", "labeled"):
        parser.add_argument("--" + name, nargs=3, required=True, metavar=("STORE", "TERMINAL", "SHA256"))
    parser.add_argument("--target-rounds", type=int, required=True)
    parser.add_argument("--ceiling-seconds", type=int, required=True)
    parser.add_argument("--hold", type=Path, action="append", required=True)
    args = parser.parse_args(argv)
    if args.target_rounds < 2 or args.target_rounds % 2 or args.ceiling_seconds < 1:
        parser.error("expected a positive ceiling and mirrored target size")

    def guard():
        if any(path.exists() or path.is_symlink() for path in args.hold):
            raise ValueError("HOLD on label pricing readout")

    control, labeled = [(Path(pair[0]).absolute(), Path(pair[1]).absolute(), pair[2])
                        for pair in (args.control, args.labeled)]
    guard()
    report = compare(control, labeled, target_rounds=args.target_rounds, ceiling_seconds=args.ceiling_seconds)
    guard()
    print(json.dumps(report, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
