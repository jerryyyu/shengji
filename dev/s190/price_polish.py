"""Price one S190 variant on a bounded set of shards from the pinned RT5 cache."""

import argparse
from contextlib import ExitStack
import fcntl
import json
from pathlib import Path
import time

import numpy as np
import torch

from dev.s175 import post_fit
from dev.s190.scratch_polish import _cache_inputs
from dev.s190.selected_readout import VARIANTS
from shengji.train import unified_readout as ur

MAX_SHARDS = 12


def _sync(device):
    if device.type == "mps":
        torch.mps.synchronize()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit", required=True, type=Path)
    for name in ("fit-sha256", "fit-settings-sha256", "init-sha256", "cache-encode-sha256"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--variant", choices=VARIANTS, required=True)
    parser.add_argument("--device", choices=("cpu", "mps"), required=True)
    parser.add_argument("--threads", type=int, default=16)
    parser.add_argument("--shards", type=int, default=8)
    args = parser.parse_args(argv)
    if args.threads < 1 or not 1 <= args.shards <= MAX_SHARDS:
        parser.error(f"threads must be positive and shards must be between 1 and {MAX_SHARDS}")
    if args.fit.name not in ("A", "B") or args.fit.is_symlink():
        parser.error("fit must name a local RT5 A or B directory")
    fit = args.fit.resolve(strict=True)
    checkpoint, recipe, fit_sha = post_fit.fit_inputs(fit, args.fit_settings_sha256, args.init_sha256)
    if fit_sha != args.fit_sha256:
        raise ValueError("fit differs from its reserved checkpoint")
    cache = fit / "cache"
    with ExitStack() as locks:
        for worker in range(post_fit.WORKERS):
            lock = locks.enter_context((cache / f"worker-{worker}.lock").open("rb"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        receipt, encode, placement = _cache_inputs(cache, checkpoint, recipe, args.cache_encode_sha256)
        ur.check_cache_placement(cache, placement)
        shards = ur.cache_train_shards(cache, placement)
        if len(shards) < args.shards:
            raise ValueError("cache has fewer shards than the requested sample")
        for worker in range(post_fit.WORKERS):
            marker = cache / f"DONE.{worker}"
            if marker.is_symlink() or not marker.is_file():
                raise ValueError("cache partition has not finished")
            done = json.loads(marker.read_text())
            if (done["groups"] != len(shards) or done["sample"] != receipt
                    or done["calibration"] != encode["calibration"]
                    or done["corpus_weight"] != recipe["corpus_weight"]):
                raise ValueError("cache partition differs from the reserved inputs")
        report = _price(args, checkpoint, cache, shards)
    report.update(variant=args.variant, device=args.device, threads=args.threads,
                  fit_sha256=fit_sha, cache_encode_sha256=args.cache_encode_sha256)
    print(json.dumps(report, sort_keys=True))
    return 0


def _price(args, checkpoint, cache, shards):
    wide, end_only = VARIANTS[args.variant]
    polish = ur.build_parser().parse_args(post_fit.polish_argv(
        checkpoint, cache, cache, epochs=post_fit.POLISH_EPOCHS, lr=post_fit.POLISH_LR,
        device=args.device, threads=args.threads, epoch_checkpoint=True,
        double_readout_width=wide, end_of_trick_value_only=end_only,
    ))
    torch.set_num_threads(polish.threads)
    torch.manual_seed(polish.seed)
    device = ur._device(polish.device)
    model, _ = ur.load_checkpoint(checkpoint)
    if wide:
        model = ur._double_readout_width(model)
    readout = model.to(device).readout
    readout.train()
    body = [p for name, p in readout.named_parameters() if name.startswith(ur.BODY_PREFIXES)]
    opt = torch.optim.AdamW(body, lr=polish.lr, weight_decay=polish.weight_decay)
    rng = np.random.default_rng(polish.seed)
    order = rng.permutation(len(shards))[:args.shards]
    calibration_path = cache / "calib-0000.npz"
    ur._polish_file_stamp(calibration_path)
    with np.load(calibration_path) as archive:
        calib = dict(archive)
    _sync(device)
    start = time.perf_counter()
    calibration = ur.polish_eval(readout, calib, device=device)
    _sync(device)
    calibration_s = time.perf_counter() - start

    samples = []
    step = 0
    for index in order:
        shard = shards[index]
        ur._polish_file_stamp(shard)
        stats = ur._PolishStats(defer=False)
        work = ur._polish_shard_batches(shards, [index], rng, polish.batch, True,
                                       resident=False, end_value_only=end_only)
        start = time.perf_counter()
        step, stopped = ur._polish_epoch(work, readout, body, opt, stats, polish, device, False,
                                         step, polish.epochs * len(shards), cache / "STOP")
        _sync(device)
        if stopped or not np.isfinite(stats.sums).all():
            raise ValueError(f"timing stopped or produced nonfinite training sums at {shard.name}")
        samples.append(dict(shard=shard.name, leaves=int(stats.sums[1]),
                            end_leaves=int(stats.sums[3]), seconds=time.perf_counter() - start))
    if not sum(sample["leaves"] for sample in samples) or not all(np.isfinite(v) for v in calibration.values()):
        raise ValueError("timing requires training leaves and finite calibration")
    return dict(cache_shards=len(shards), batch=polish.batch, calibration_s=calibration_s,
                body_params=sum(p.numel() for p in body), samples=samples)


if __name__ == "__main__":
    raise SystemExit(main())
