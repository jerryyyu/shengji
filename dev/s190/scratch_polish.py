"""Polish one S190 scratch variant from the completed, pinned RT5 cache."""

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sys
import time

from dev.s175 import heldout_loss, post_fit
from dev.s190.selected_readout import VARIANTS
from shengji.train import unified_readout as ur


class _RUsageInfoV0(ctypes.Structure):
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [
        (name, ctypes.c_uint64) for name in (
            "user_time", "system_time", "idle_wakeups", "interrupt_wakeups", "pageins",
            "wired_size", "resident_size", "phys_footprint", "start_abstime", "exit_abstime",
        )
    ]


POLISH_VARIANTS = {**VARIANTS, "combo": (True, True)}


def _memory_sampler(device, status):
    """Sample the polish process without changing allocator settings or flushing the cache."""
    import torch

    if sys.platform != "darwin" or device != "mps" or not torch.backends.mps.is_available():
        raise ValueError("shard memory diagnostics require macOS and MPS")
    libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    read_usage = libproc.proc_pid_rusage
    read_usage.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.POINTER(_RUsageInfoV0))
    read_usage.restype = ctypes.c_int
    pid = os.getpid()
    usage = _RUsageInfoV0()
    start = time.monotonic()

    def sample(phase, completed):
        if read_usage(pid, 0, ctypes.byref(usage)) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
        counters = dict(phase=phase, completed_shards=completed, pid=pid,
                        elapsed_s=round(time.monotonic() - start, 3),
                        footprint_bytes=usage.phys_footprint, rss_bytes=usage.resident_size,
                        mps_current_bytes=torch.mps.current_allocated_memory(),
                        mps_driver_bytes=torch.mps.driver_allocated_memory())
        ur._status(str(status), "POLISH MEMORY " + json.dumps(counters, sort_keys=True))

    return sample


def _shard_observer(device, status, *, diagnose, trim, limit=None):
    sample = _memory_sampler(device, status) if diagnose else None
    if not trim and limit is None:
        return sample

    import torch
    stop_at = None

    def observe(phase, completed):
        nonlocal stop_at
        if phase == "start" and limit is not None:
            stop_at = completed + limit
        if phase == "shard-end":
            torch.mps.synchronize()
            if trim:
                torch.mps.empty_cache()
        if sample is not None:
            sample(phase, completed)
        if phase == "shard-end" and stop_at is not None and completed >= stop_at:
            ur._status(str(status), f"POLISH MEMORY LIMIT completed_shards={completed}")
            return True

    return observe


def _cache_inputs(cache, checkpoint, recipe, encode_sha):
    marker = cache / ur.CACHE_ENCODE
    if cache.is_symlink() or marker.is_symlink() or not marker.is_file():
        raise ValueError("expected the completed local RT5 cache binding")
    raw = marker.read_bytes()
    if hashlib.sha256(raw).hexdigest() != encode_sha:
        raise ValueError("cache binding differs from its reserved digest")
    recorded = json.loads(raw)
    placement = recorded.get("placement")
    if placement:
        placement = ur.cache_placement(
            cache, Path(placement["external"]), placement["volume_uuid"],
            internal_stride=placement.get("internal_stride", ur.CACHE_INTERNAL_STRIDE),
            calibration_only_internal=placement["layout"] == "calibration-only-internal",
        )
    compress = recorded.get("compression") == "deflate"
    cache_args = ur.build_parser().parse_args(post_fit.partition_args(
        checkpoint, cache, recipe, 0,
        encode_rounds=post_fit.MEDIUM_ENCODE_ROUNDS if checkpoint.parent.name == "B" else None,
        sample_rows=recorded["sample"]["receipt"]["cap_rows"], use_recipe_calibration=True,
        compress_cache=compress,
    ))
    _, receipt, sample, calibration = ur.cache_input_binding(cache_args)
    expected = ur.cache_encode_settings(cache_args.encode_rounds_per_batch, sample=sample,
                                        calibration=calibration, compress=compress, placement=placement)
    if expected != recorded:
        raise ValueError("cache encoding is inconsistent with the matched fit recipe")
    return receipt, expected, placement


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit", "--fit-b", required=True, type=Path)
    parser.add_argument("--fit-sha256", required=True)
    parser.add_argument("--fit-settings-sha256", required=True)
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--cache-encode-sha256", required=True)
    parser.add_argument("--scratch", required=True, type=Path, help="pre-created S190 output root outside the RT5 fit")
    parser.add_argument("--variant", choices=POLISH_VARIANTS, required=True)
    parser.add_argument("--device", choices=("cpu", "mps"), required=True)
    parser.add_argument("--threads", type=int, default=16)
    parser.add_argument("--prefetch", type=int, default=0, metavar="DEPTH")
    parser.add_argument("--defer-stats", action="store_true")
    parser.add_argument("--resident-shard", action="store_true")
    parser.add_argument("--diagnose-shard-memory", action="store_true",
                        help="record macOS footprint, RSS and MPS allocations at shard boundaries")
    parser.add_argument("--trim-mps-at-shard-end", action="store_true",
                        help="synchronize and release unused MPS allocations after each shard")
    parser.add_argument("--diagnose-shard-limit", type=int,
                        help="stop the diagnostic after this many completed shards")
    parser.add_argument("--finish-selection", action="store_true",
                        help="recover selection after an already completed polish")
    args = parser.parse_args(argv)
    if args.threads < 1:
        parser.error("threads must be positive")
    if args.prefetch < 0:
        parser.error("--prefetch must be nonnegative")
    if args.diagnose_shard_memory and args.finish_selection:
        parser.error("shard memory diagnostics require a polish invocation")
    if args.trim_mps_at_shard_end and (args.device != "mps" or args.finish_selection):
        parser.error("--trim-mps-at-shard-end requires an MPS polish invocation")
    if args.diagnose_shard_limit is not None and (args.diagnose_shard_limit < 1 or not args.diagnose_shard_memory):
        parser.error("--diagnose-shard-limit requires a positive limit and --diagnose-shard-memory")

    if args.fit.is_symlink() or args.scratch.is_symlink() or not args.scratch.is_dir():
        raise ValueError("expected local fit and pre-created scratch directories")
    fit, scratch = (path.resolve(strict=True) for path in (args.fit, args.scratch))
    if fit.name not in ("A", "B") or post_fit.overlapping_directories(fit.parent, scratch):
        raise ValueError("expected an RT5 A or B fit and separate S190 scratch root")
    out = scratch / args.variant
    status = out / "status.log"
    if out.is_symlink() or status.is_symlink() or (status.exists() and status.stat().st_nlink != 1):
        raise ValueError("scratch output contains a linked path")

    checkpoint, recipe, fit_sha = post_fit.fit_inputs(fit, args.fit_settings_sha256, args.init_sha256)
    if fit_sha != args.fit_sha256:
        raise ValueError("fit differs from its reserved checkpoint")
    sources = (*recipe["data"], *recipe["calib_data"])
    if any(post_fit.overlapping_directories(Path(source).resolve(), scratch) for source in sources):
        raise ValueError("S190 scratch overlaps a fit or calibration input")
    cache = fit / "cache"
    receipt, encode, placement = _cache_inputs(cache, checkpoint, recipe, args.cache_encode_sha256)
    if placement and post_fit.overlapping_directories(Path(placement["external"]).parent, scratch):
        raise ValueError("S190 scratch overlaps the external RT5 cache")

    wide, end_only = POLISH_VARIANTS[args.variant]
    observer = _shard_observer(args.device, status, diagnose=args.diagnose_shard_memory,
                               trim=args.trim_mps_at_shard_end, limit=args.diagnose_shard_limit)
    rc = post_fit.polish_checkpoint(
        checkpoint, cache, recipe, out, epochs=post_fit.POLISH_EPOCHS, lr=post_fit.POLISH_LR,
        expected_sample=receipt, expected_cache_encode=encode, placement=placement, epoch_checkpoint=True,
        device=args.device, threads=args.threads, finish_selection=args.finish_selection,
        copy_initial_selection=True, double_readout_width=wide, end_of_trick_value_only=end_only,
        prefetch=args.prefetch, defer_stats=args.defer_stats, resident_shard=args.resident_shard,
        shard_observer=observer,
    )
    if rc:
        return rc
    selected = out / "selected.pt"
    epoch, terminal_sha = heldout_loss._polish_selection(selected, fit_sha)
    expected = terminal_sha if epoch or wide else fit_sha
    if selected.is_symlink() or ur.us.sha256_file(selected) != expected:
        raise ValueError("published scratch checkpoint differs from the polish selection")
    print(json.dumps(dict(variant=args.variant, fit_sha256=fit_sha, cache_encode_sha256=args.cache_encode_sha256,
                          selected_sha256=expected, selected_epoch=epoch), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
