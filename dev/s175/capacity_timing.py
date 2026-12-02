"""Time one fresh RT5 capacity sample under the admitting supervisor.

The supervisor reserves exclusive use of both scratch directories and supplies
the frozen plan and capacity limits. Returned wall times include the complete
worker group and the polish command, each measured separately. An existing or
partially produced sample is for inspection or recovery outside this timer.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

if __package__:
    from . import capacity_report, post_fit, post_fit_plan
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import capacity_report
    import post_fit
    import post_fit_plan


ROOT = Path(__file__).resolve().parents[2]
POST_FIT = ROOT / "dev/s175/post_fit.py"


def _run_stage(argv):
    if argv[0] != "dev/s175/post_fit.py":
        raise ValueError("expected a rendered RT5 post-fit command")
    env = dict(os.environ, PYTHONPATH=str(ROOT / "server"))
    subprocess.run([sys.executable, "-BP", str(POST_FIT), *argv[1:]],
                   cwd=ROOT, env=env, stdout=sys.stderr, check=True)


def measure(fit_plan, fit_plan_sha256, fit_root, *, arm, capacity_out, full_external_root,
            cache_sample_rows, split_cache, compress_cache=False, internal_stride=None,
            calibration_only_internal=False, cpu_corun=False):
    """Run and validate the capacity stages, then report observed wall times."""
    split = post_fit.split_cache_settings(split_cache, internal_stride=internal_stride,
                                         calibration_only_internal=calibration_only_internal)
    plan = post_fit_plan.build_plan(
        fit_plan, fit_plan_sha256, fit_root, capacity_arm=arm, capacity_out=capacity_out,
        full_external_root=full_external_root, cache_sample_rows=cache_sample_rows,
        split_cache=split, compress_cache=compress_cache, cache_internal_stride=internal_stride,
        cache_calibration_only_internal=calibration_only_internal, cpu_corun=cpu_corun,
    )
    internal, external = post_fit.capacity_paths(fit_root / arm, capacity_out, split)
    if any(next(directory.iterdir(), None) is not None for directory in (internal, external)):
        raise ValueError("fresh capacity timing requires two empty scratch directories")

    started = monotonic()
    with ThreadPoolExecutor(max_workers=post_fit.WORKERS) as pool:
        # Wait for every child, including when another partition fails.
        list(pool.map(_run_stage, plan["cache_partitions"][arm]))
    cache_seconds = monotonic() - started
    started = monotonic()
    _run_stage(plan["polish"][arm])
    polish_seconds = monotonic() - started
    selected = internal / "polish/selected.pt"
    recovery_seconds = None
    if not selected.exists():
        started = monotonic()
        _run_stage(plan["finish_polish_selection"][arm])
        recovery_seconds = monotonic() - started
    if selected.is_symlink() or not selected.is_file():
        raise ValueError("capacity timing did not produce a local selection")

    binding = json.loads((internal / "capacity-input.json").read_text())
    result = capacity_report.report(
        fit_root / arm, binding["sha256"], internal, split, cache_sample_rows,
        stride=internal_stride, calibration_only=calibration_only_internal, compress=compress_cache,
    )
    if result["polish"]["resumed"]:
        raise ValueError("fresh capacity timing requires an uninterrupted polish")
    if cpu_corun and result["polish"]["device"] != "cpu":
        raise ValueError("CPU co-run requires CPU polish")
    result["polish"]["wall_seconds"] = polish_seconds
    return dict(result, fit_plan_sha256=plan["fit_plan_sha256"], capacity_out=str(internal),
                cache_wall_seconds=cache_seconds, selection_recovery_seconds=recovery_seconds)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit-plan", required=True, type=Path)
    parser.add_argument("--fit-plan-sha256", required=True)
    parser.add_argument("--fit-root", required=True, type=Path)
    parser.add_argument("--capacity-arm", required=True, choices=("A", "B"))
    parser.add_argument("--capacity-out", required=True, type=Path)
    parser.add_argument("--full-external-root", required=True, type=Path)
    parser.add_argument("--cache-sample-rows", required=True, type=int)
    parser.add_argument("--compress-cache", action="store_true")
    parser.add_argument("--cpu-corun", action="store_true", help="time the bounded CPU arm A stages only")
    post_fit.add_split_cache_arg(parser)
    args = parser.parse_args(argv)
    if not args.split_cache:
        parser.error("capacity timing requires --split-cache")
    result = measure(
        args.fit_plan, args.fit_plan_sha256, args.fit_root,
        arm=args.capacity_arm, capacity_out=args.capacity_out, full_external_root=args.full_external_root,
        cache_sample_rows=args.cache_sample_rows, split_cache=args.split_cache, compress_cache=args.compress_cache,
        internal_stride=args.cache_internal_stride, calibration_only_internal=args.cache_calibration_only_internal,
        cpu_corun=args.cpu_corun,
    )
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
