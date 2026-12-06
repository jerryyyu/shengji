"""Polish one S190 scratch variant from the completed, pinned RT5 B cache."""

import argparse
import hashlib
import json
from pathlib import Path

from dev.s175 import heldout_loss, post_fit
from dev.s190.selected_readout import VARIANTS
from shengji.train import unified_readout as ur


def _cache_inputs(cache, checkpoint, recipe, encode_sha):
    marker = cache / ur.CACHE_ENCODE
    if cache.is_symlink() or marker.is_symlink() or not marker.is_file():
        raise ValueError("expected the completed local B cache binding")
    raw = marker.read_bytes()
    if hashlib.sha256(raw).hexdigest() != encode_sha:
        raise ValueError("B cache binding differs from its reserved digest")
    recorded = json.loads(raw)
    placement = recorded.get("placement")
    if placement:
        placement = ur.cache_placement(
            cache, Path(placement["external"]), placement["volume_uuid"],
            internal_stride=placement.get("internal_stride", ur.CACHE_INTERNAL_STRIDE),
            calibration_only_internal=placement["layout"] == "calibration-only-internal",
        )
    compress = recorded.get("compression") == "deflate"
    selective = recorded.get("compression") == "selective-deflate1"
    cache_args = ur.build_parser().parse_args(post_fit.partition_args(
        checkpoint, cache, recipe, 0, encode_rounds=post_fit.MEDIUM_ENCODE_ROUNDS,
        sample_rows=recorded["sample"]["receipt"]["cap_rows"], use_recipe_calibration=True,
        compress_cache=compress, selective_compress=selective,
    ))
    _, receipt, sample, calibration = ur.cache_input_binding(cache_args)
    expected = ur.cache_encode_settings(cache_args.encode_rounds_per_batch, sample=sample,
                                        calibration=calibration, compress=compress,
                                        selective_compress=selective, placement=placement)
    if expected != recorded:
        raise ValueError("B cache encoding is inconsistent with the matched fit recipe")
    return receipt, expected, placement


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit-b", required=True, type=Path)
    parser.add_argument("--fit-sha256", required=True)
    parser.add_argument("--fit-settings-sha256", required=True)
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--cache-encode-sha256", required=True)
    parser.add_argument("--scratch", required=True, type=Path, help="pre-created S190 output root outside the RT5 fit")
    parser.add_argument("--variant", choices=VARIANTS, required=True)
    parser.add_argument("--device", choices=("cpu", "mps"), required=True)
    parser.add_argument("--threads", type=int, default=16)
    parser.add_argument("--finish-selection", action="store_true",
                        help="recover selection after an already completed polish")
    parser.add_argument("--prefetch", type=int, default=0)
    parser.add_argument("--defer-stats", action="store_true")
    parser.add_argument("--resident-shard", action="store_true")
    args = parser.parse_args(argv)
    if args.threads < 1:
        parser.error("threads must be positive")

    if args.fit_b.is_symlink() or args.scratch.is_symlink() or not args.scratch.is_dir():
        raise ValueError("expected local fit and pre-created scratch directories")
    fit, scratch = (path.resolve(strict=True) for path in (args.fit_b, args.scratch))
    if fit.name != "B" or post_fit.overlapping_directories(fit.parent, scratch):
        raise ValueError("expected a B fit and separate S190 scratch root")
    out = scratch / args.variant
    status = out / "status.log"
    if out.is_symlink() or status.is_symlink() or (status.exists() and status.stat().st_nlink != 1):
        raise ValueError("scratch output contains a linked path")

    checkpoint, recipe, fit_sha = post_fit.fit_inputs(fit, args.fit_settings_sha256, args.init_sha256)
    if fit_sha != args.fit_sha256:
        raise ValueError("B fit differs from its reserved checkpoint")
    sources = (*recipe["data"], *recipe["calib_data"])
    if any(post_fit.overlapping_directories(Path(source).resolve(), scratch) for source in sources):
        raise ValueError("S190 scratch overlaps a fit or calibration input")
    cache = fit / "cache"
    receipt, encode, placement = _cache_inputs(cache, checkpoint, recipe, args.cache_encode_sha256)
    if placement and post_fit.overlapping_directories(Path(placement["external"]).parent, scratch):
        raise ValueError("S190 scratch overlaps the external B cache")

    wide, end_only = VARIANTS[args.variant]
    rc = post_fit.polish_checkpoint(
        checkpoint, cache, recipe, out, epochs=post_fit.POLISH_EPOCHS, lr=post_fit.POLISH_LR,
        expected_sample=receipt, expected_cache_encode=encode, placement=placement, epoch_checkpoint=True,
        device=args.device, threads=args.threads, finish_selection=args.finish_selection,
        copy_initial_selection=True, double_readout_width=wide, end_of_trick_value_only=end_only,
        prefetch=args.prefetch, defer_stats=args.defer_stats, resident_shard=args.resident_shard,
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
