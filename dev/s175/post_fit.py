"""Encode one completed RT5 fit cache partition or publish its selected checkpoint."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from uuid import UUID

import torch

from shengji.train import unified_readout as ur

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "scripts"))
from rt4m_cache import check_cache_storage
from sz2_cache_arm import MEDIUM_ENCODE_ROUNDS, WORKERS, partition_args, write_partition
from sz2_polish_arm import polish_argv, polish_checkpoint


POLISH_EPOCHS = 8
POLISH_LR = 1e-3
CPU_CORUN_THREADS = 2


def settings_digest(recipe):
    return hashlib.sha256(json.dumps(recipe, sort_keys=True).encode()).hexdigest()


def fit_inputs(fit, settings_sha256, init_sha256, *, source_fit=None):
    checkpoint = fit / "best.pt"
    source_checkpoint = checkpoint
    if source_fit is not None:
        if not source_fit.is_absolute() or ".." in source_fit.parts or source_fit.name != fit.name:
            raise ValueError("expected the original absolute fit path for this arm")
        source_checkpoint = source_fit / "best.pt"
    status_path = fit / "status.log"
    recipe_path = fit / "run.json"
    if any(path.is_symlink() or not path.is_file() for path in (status_path, recipe_path, checkpoint)):
        raise ValueError(f"{fit}: expected local fit metadata and checkpoint")
    status = status_path.read_text().splitlines()
    terminal = re.fullmatch(r"\S+ UTR DONE best=(.+) sha256=([0-9a-f]{64})", status[-1]) if status else None
    starts = [line for line in status if " UTR START " in line]
    if (not terminal or terminal[1] != str(source_checkpoint) or len(starts) != 1
            or f"init=readout-ckpt:{init_sha256}" not in starts[0].split()
            or not re.fullmatch(r"[0-9a-f]{64}", init_sha256)):
        raise ValueError("expected a completed fit from the pinned initializer")
    recipe = json.loads(recipe_path.read_text())
    if settings_digest(recipe) != settings_sha256 or not recipe.get("calib_data"):
        raise ValueError("fit settings or selection cohort differ from the plan")
    with checkpoint.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != terminal[2]:
            raise ValueError("fit checkpoint differs from the trainer terminal")
        stream.seek(0)
        metadata = torch.load(stream, weights_only=True, map_location="meta")
    if metadata.get("schema") != ur.CKPT_SCHEMA or metadata.get("run") != recipe:
        raise ValueError("fit checkpoint settings differ from the trainer recipe")
    return checkpoint, recipe, terminal[2]


def add_split_cache_arg(parser):
    parser.add_argument("--split-cache", nargs=4, metavar=("ROOT", "UUID", "EXTERNAL_GIB", "INTERNAL_GIB"),
                        help="stripe training shards under ROOT/A or ROOT/B on the named volume, "
                             "check free GiB at stage entry and before each destination write")
    layout = parser.add_mutually_exclusive_group()
    layout.add_argument("--cache-calibration-only-internal", action="store_true",
                        help="keep calibration internal and write every training shard to the external volume")
    layout.add_argument("--cache-internal-stride", type=int,
                        help="keep every Nth training shard internally starting at zero (default 3, minimum 2)")


def split_cache_settings(words, *, internal_stride=None, calibration_only_internal=False):
    if calibration_only_internal and (words is None or internal_stride is not None):
        raise ValueError("calibration-only internal placement requires --split-cache without a stride")
    if internal_stride is not None:
        if words is None:
            raise ValueError("cache internal stride requires --split-cache")
        if type(internal_stride) is not int or internal_stride < 2:
            raise ValueError("cache internal stride must be an integer at least 2")
    if words is None:
        return None
    root, uuid, external_gib, internal_gib = words
    path = Path(root)
    external_gib, internal_gib = int(external_gib), int(internal_gib)
    if not path.is_absolute() or min(external_gib, internal_gib) < 1:
        raise ValueError("split cache requires an absolute root and positive free-space floors")
    return str(path), str(UUID(uuid)).upper(), str(external_gib), str(internal_gib)


def stage_commands(output, device, fit_pins, init_pins, *, cache_sample_rows, compress_cache, split_cache,
                   cache_internal_stride, cache_calibration_only_internal=False, capacity=None, cpu_corun=False):
    """Render the same cache identity for workers, polish and selection recovery."""
    arms = (capacity[0],) if capacity else ("A", "B")
    if cpu_corun:
        if (capacity and capacity[0] != "A") or not (split_cache and cache_calibration_only_internal):
            raise ValueError("CPU co-run requires arm A and calibration-only internal split cache")
        arms = ("A",)
        device = "cpu"
    common = {
        arm: ["dev/s175/post_fit.py", "--fit", str(output / arm), "--arm", arm,
              "--fit-settings-sha256", fit_pins[arm], "--init-sha256", init_pins[arm],
              "--cache-sample-rows", str(cache_sample_rows), "--device", device]
        for arm in arms
    }
    for argv in common.values():
        if cpu_corun:
            argv.append("--cpu-corun")
        if capacity:
            argv.extend(["--capacity-out", str(capacity[1])])
        if compress_cache:
            argv.append("--compress-cache")
        if split_cache:
            argv.extend(["--split-cache", *split_cache])
            if cache_calibration_only_internal:
                argv.append("--cache-calibration-only-internal")
            elif cache_internal_stride not in (None, ur.CACHE_INTERNAL_STRIDE):
                argv.extend(["--cache-internal-stride", str(cache_internal_stride)])
    return dict(
        cache_partitions={arm: [argv + ["--cache-worker", str(worker)] for worker in range(WORKERS)]
                          for arm, argv in common.items()},
        polish={arm: argv + ["--polish"] for arm, argv in common.items()},
        finish_polish_selection={arm: argv + ["--finish-selection"] for arm, argv in common.items()},
    )


def polish_settings(checkpoint, recipe, *, cpu_corun=False):
    fit = checkpoint.parent
    settings = dict(device="cpu", threads=CPU_CORUN_THREADS) if cpu_corun else dict(
        device=recipe.get("device", "cpu"),
    )
    argv = polish_argv(checkpoint, fit / "cache", fit / "polish", epochs=POLISH_EPOCHS, lr=POLISH_LR,
                       epoch_checkpoint=True, **settings)
    return {key: value for key, value in vars(ur.build_parser().parse_args(argv)).items()
            if (key, value) != ("device", "cpu")}


def overlapping_directories(left, right):
    if left.is_relative_to(right) or right.is_relative_to(left):
        return True
    # Directory identity also catches alternate spellings on case-insensitive volumes.
    return (left.exists() and any(path.exists() and left.samefile(path) for path in (right, *right.parents))
            or right.exists() and any(path.exists() and right.samefile(path) for path in left.parents))


def capacity_paths(fit, out, split):
    """Use dedicated directories outside the fit root for capacity measurements."""
    external = Path(split[0]) / fit.name if split else None
    paths = [out] + ([external] if external else [])
    for path in paths:
        if not path.is_absolute() or path.resolve() != path or not path.is_dir():
            raise ValueError("capacity output requires pre-created absolute, unlinked directories")
    fit_root = fit.resolve().parent
    roots = (out, external.parent) if external else (out,)
    if any(overlapping_directories(path, fit_root) for path in roots):
        raise ValueError("capacity output must be disjoint from the canonical fit root")
    if external and overlapping_directories(out, external.parent):
        raise ValueError("capacity internal and external roots must be disjoint")
    for directory in (*paths, out / "cache", out / "polish"):
        if directory.is_symlink():
            raise ValueError("capacity output directories must be unlinked")
        if directory.exists() and any(path.is_symlink() for path in directory.iterdir()):
            raise ValueError("capacity output directories must be unlinked")
    return paths


def bind_capacity_paths(paths, fit, fit_sha, placement):
    payload = dict(fit=str(fit.resolve()), sha256=fit_sha, output=str(paths[0]), placement=placement)
    marker = "capacity-input.json"
    # Lock the internal directory during first-use binding so all workers agree.
    fd = os.open(paths[0], os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        for path in paths:
            record = path / marker
            if record.is_symlink() or (record.exists() and not record.is_file()):
                raise ValueError("capacity input binding must be a regular file")
            if record.exists():
                if json.loads(record.read_text()) != payload:
                    raise ValueError("capacity output belongs to a different fit or placement")
            elif any(path.iterdir()):
                raise ValueError("capacity output directory has unbound contents")
        # Acquire the shared external reservation before publishing the private one.
        for path in reversed(paths):
            if ur._cache_marker(path, marker, payload) != payload:
                raise ValueError("capacity output belongs to a different fit or placement")
    finally:
        os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit", required=True, type=Path)
    parser.add_argument("--capacity-out", type=Path,
                        help="pre-created scratch directory for capacity cache and polish; "
                             "for split capacity storage also pre-create ROOT/ARM")
    parser.add_argument("--fit-settings-sha256", required=True)
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--compress-cache", action="store_true")
    parser.add_argument("--selective-compress", action="store_true")
    add_split_cache_arg(parser)
    parser.add_argument("--cache-sample-rows", required=True, type=int)
    parser.add_argument("--arm", required=True, choices=("A", "B"))
    parser.add_argument("--device", required=True, choices=("cpu", "mps"))
    parser.add_argument("--cpu-corun", action="store_true", help="bound CPU usage for arm A post-fit")
    parser.add_argument("--prefetch", type=int, default=0)
    parser.add_argument("--defer-stats", action="store_true")
    parser.add_argument("--resident-shard", action="store_true")
    stage = parser.add_mutually_exclusive_group(required=True)
    stage.add_argument("--cache-worker", type=int, choices=range(WORKERS))
    stage.add_argument("--polish", action="store_true")
    stage.add_argument("--finish-selection", action="store_true")
    args = parser.parse_args(argv)
    if args.cache_sample_rows < 1:
        parser.error("--cache-sample-rows must be positive")
    if args.fit.name != args.arm:
        parser.error("--fit must name the selected arm's directory")
    split = split_cache_settings(args.split_cache, internal_stride=args.cache_internal_stride,
                                 calibration_only_internal=args.cache_calibration_only_internal)
    if args.cpu_corun:
        if args.arm != "A" or args.device != "cpu" or not (split and args.cache_calibration_only_internal):
            parser.error("--cpu-corun requires CPU arm A and calibration-only internal split cache")
        torch.set_num_threads(CPU_CORUN_THREADS)
        torch.set_num_interop_threads(1)

    checkpoint, recipe, fit_sha = fit_inputs(args.fit, args.fit_settings_sha256, args.init_sha256)
    paths = capacity_paths(args.fit, args.capacity_out, split) if args.capacity_out is not None else None
    output = paths[0] if paths else args.fit
    cache = output / "cache"
    placement = None
    write_floors = None
    if split:
        root, uuid, external_gib, internal_gib = split
        external = Path(root) / args.arm
        placement = ur.cache_placement(cache, external, uuid,
                                       internal_stride=args.cache_internal_stride or ur.CACHE_INTERNAL_STRIDE,
                                       calibration_only_internal=args.cache_calibration_only_internal)
        write_floors = {cache: int(internal_gib), Path(placement["external"]): int(external_gib)}
        internal = cache if cache.exists() else output
        check_cache_storage(internal, external, uuid, int(external_gib), int(internal_gib))
    if paths:
        bind_capacity_paths(paths, args.fit, fit_sha, placement)
    cache_options = dict(sample_rows=args.cache_sample_rows, use_recipe_calibration=True,
                         compress_cache=args.compress_cache, selective_compress=args.selective_compress,
                         encode_rounds=MEDIUM_ENCODE_ROUNDS if args.arm == "B" else None)
    if args.cpu_corun:
        cache_options["threads"] = CPU_CORUN_THREADS
    if args.cache_worker is not None:
        calibration_options = dict(calibration_threads=1) if args.cpu_corun else {}
        return write_partition(checkpoint, cache, recipe, args.cache_worker, placement=placement,
                               write_floors=write_floors, **cache_options, **calibration_options)

    cache_args = ur.build_parser().parse_args(partition_args(checkpoint, cache, recipe, 0, **cache_options))
    _, receipt, binding, calibration = ur.cache_input_binding(cache_args)
    encode = ur.cache_encode_settings(cache_args.encode_rounds_per_batch, sample=binding, calibration=calibration,
                                      compress=args.compress_cache, selective_compress=args.selective_compress,
                                      placement=placement, outcome_pins=ur._outcome_manifest_pins(cache_args))
    polish_options = dict(threads=CPU_CORUN_THREADS) if args.cpu_corun else {}
    return polish_checkpoint(checkpoint, cache, recipe, output / "polish", epochs=POLISH_EPOCHS, lr=POLISH_LR,
                             expected_sample=receipt, expected_cache_encode=encode, epoch_checkpoint=True,
                             device=args.device, finish_selection=args.finish_selection,
                             placement=placement, copy_initial_selection=paths is not None,
                             prefetch=args.prefetch, defer_stats=args.defer_stats,
                             resident_shard=args.resident_shard, **polish_options)


if __name__ == "__main__":
    sys.exit(main())
