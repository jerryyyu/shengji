"""Render post-fit commands from a frozen RT5 fit plan without reopening input data."""
import argparse
from itertools import combinations
import json
from pathlib import Path
import re
import sys

if __package__:
    from . import post_fit, r55_fit_inputs
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import post_fit
    import r55_fit_inputs


def _with_fit_root(argv, output):
    original = Path(argv[argv.index("--out-root") + 1])
    return [str(output / Path(word).relative_to(original))
            if index > 0 and argv[index - 1] in ("--out-root", "--candidate", "--output")
            else word for index, word in enumerate(argv)]


def build_plan(source, source_sha, output, *, cache_sample_rows, compress_cache=False,
               split_cache=None, cache_internal_stride=None, cache_calibration_only_internal=False,
               capacity_arm=None, capacity_out=None, full_external_root=None, cpu_corun=False):
    if type(cache_sample_rows) is not int or cache_sample_rows <= 0:
        raise ValueError("cache sample row cap must be a positive integer")
    if not output.is_absolute():
        raise ValueError("fit root must be absolute")
    split = post_fit.split_cache_settings(split_cache, internal_stride=cache_internal_stride,
                                          calibration_only_internal=cache_calibration_only_internal)
    roots = [output / arm for arm in ("A", "B")]
    if split:
        roots.extend(Path(split[0]) / arm for arm in ("A", "B"))
    for left, right in combinations((root.resolve() for root in roots), 2):
        if left.is_relative_to(right) or right.is_relative_to(left):
            raise ValueError("fit and external arm roots must be distinct and disjoint")

    capacity = None
    if any(value is not None for value in (capacity_arm, capacity_out, full_external_root)):
        if capacity_arm not in ("A", "B") or capacity_out is None or full_external_root is None or not split:
            raise ValueError("capacity mode requires an arm, scratch output, split cache and full external root")
        post_fit.capacity_paths(output / capacity_arm, capacity_out, split)
        if not full_external_root.is_absolute() or full_external_root.resolve() != full_external_root:
            raise ValueError("full external root must be absolute and unlinked")
        if any(post_fit.overlapping_directories(full_external_root, path)
               for path in (output.resolve(), capacity_out, Path(split[0]))):
            raise ValueError("full external root must be disjoint from fit and capacity roots")
        capacity = (capacity_arm, capacity_out)

    frozen, digest = r55_fit_inputs._read(source)
    if digest != source_sha:
        raise ValueError("fit plan differs from the pinned source")
    settings, init_pins = frozen["fit_settings"], frozen["init_sha256"]
    if set(settings) != {"A", "B"} or set(init_pins) != {"A", "B"}:
        raise ValueError("fit plan must bind both arms")
    for arm, recipe in settings.items():
        if not recipe.get("calib_data") or not recipe.get("init_readout_ckpt"):
            raise ValueError(f"fit settings are incomplete for arm {arm}")
        if re.fullmatch(r"[0-9a-f]{64}", init_pins[arm]) is None:
            raise ValueError(f"invalid initializer digest for arm {arm}")
    device = settings["A"].get("device", "cpu")
    if device not in ("cpu", "mps") or device != settings["B"].get("device", "cpu"):
        raise ValueError("fit arms must share the same supported device")
    fit_pins = {arm: post_fit.settings_digest(recipe) for arm, recipe in settings.items()}
    commands = post_fit.stage_commands(output, device, fit_pins, init_pins,
                                       cache_sample_rows=cache_sample_rows, compress_cache=compress_cache,
                                       split_cache=split, cache_internal_stride=cache_internal_stride,
                                       cache_calibration_only_internal=cache_calibration_only_internal,
                                       capacity=capacity, cpu_corun=cpu_corun)
    downstream = ("heldout_comparison", "screen_exports", "screen_duel_words", "screen_duels")
    if capacity is None and not cpu_corun and any(stage in frozen for stage in downstream):
        comparison = _with_fit_root(frozen["heldout_comparison"], output)
        commands["heldout_comparison"] = [comparison[0], "--resume-dir", str(output / "heldout-parts"),
                                          *comparison[1:]]
        for stage in downstream[1:]:
            commands[stage] = {arm: _with_fit_root(frozen[stage][arm], output) for arm in ("A", "B")}
    return {"fit_plan_sha256": digest, **commands}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit-plan", required=True, type=Path)
    parser.add_argument("--fit-plan-sha256", required=True)
    parser.add_argument("--fit-root", required=True, type=Path, help="root used by the actual fit commands")
    parser.add_argument("--cache-sample-rows", required=True, type=int)
    parser.add_argument("--compress-cache", action="store_true")
    parser.add_argument("--cpu-corun", action="store_true", help="render the bounded CPU arm A stages only")
    parser.add_argument("--capacity-arm", choices=("A", "B"), help="render capacity commands for this arm only")
    parser.add_argument("--capacity-out", type=Path, help="pre-created internal scratch directory")
    parser.add_argument("--full-external-root", type=Path,
                        help="reserved full-run external tree, separate from the capacity --split-cache root")
    post_fit.add_split_cache_arg(parser)
    args = parser.parse_args(argv)
    plan = build_plan(args.fit_plan, args.fit_plan_sha256, args.fit_root,
                      cache_sample_rows=args.cache_sample_rows, compress_cache=args.compress_cache,
                      split_cache=args.split_cache, cache_internal_stride=args.cache_internal_stride,
                      cache_calibration_only_internal=args.cache_calibration_only_internal,
                      capacity_arm=args.capacity_arm, capacity_out=args.capacity_out,
                      full_external_root=args.full_external_root, cpu_corun=args.cpu_corun)
    print(json.dumps(plan, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
