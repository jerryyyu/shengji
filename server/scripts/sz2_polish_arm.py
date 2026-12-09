"""Polish one completed, densely populated SZ2 CPU cache under its host supervisor."""
import argparse
from contextlib import ExitStack
import fcntl
import json
import os
import re
import shutil
import sys
import tempfile
from zipfile import ZipFile

from sz2_cache_arm import FLEET, GROUP_CHUNKS, JOINT, RECIPE, RECIPE_SHA, WORKERS, arm_inputs


def polish_arm(joint, arm, cache_root, output, recipe_path, recipe_sha, *,
               double_readout_width=False, end_of_trick_value_only=False, finish_selection=False,
               prefetch: int = 0, defer_stats: bool = False, resident_shard: bool = False):
    checkpoint, cache, recipe = arm_inputs(joint, arm, cache_root, recipe_path, recipe_sha)
    return polish_checkpoint(checkpoint, cache, recipe, output / arm / cache.name, epochs=2, lr=3e-4,
                             double_readout_width=double_readout_width, end_of_trick_value_only=end_of_trick_value_only,
                             finish_selection=finish_selection, prefetch=prefetch,
                             defer_stats=defer_stats, resident_shard=resident_shard)


def speed_argv(*, prefetch=0, defer_stats=False, resident_shard=False):
    """The polish throughput options (``unified_readout.POLISH_SPEED_OPTIONS``) as argv words.  They change
    no saved byte; only these typed knobs reach the command, never caller-supplied words."""
    if type(prefetch) is not int or prefetch < 0:
        raise ValueError("prefetch must be a non-negative int")
    if type(defer_stats) is not bool or type(resident_shard) is not bool:
        raise ValueError("defer_stats and resident_shard must be bools")
    return ((["--prefetch", str(prefetch)] if prefetch else []) + (["--defer-stats"] if defer_stats else [])
            + (["--resident-shard"] if resident_shard else []))


def polish_argv(checkpoint, cache, out, *, epochs, lr, device, epoch_checkpoint, threads=16,
                double_readout_width=False, end_of_trick_value_only=False,
                prefetch=0, defer_stats=False, resident_shard=False):
    argv = ["polish", "--ckpt", str(checkpoint), "--cache", str(cache),
            "--out", str(out), "--epochs", str(epochs), "--lr", str(lr),
            "--weight-decay", "0.01", "--reply-weight", "0.2", "--batch", "4096",
            "--threads", str(threads), "--seed", "1", "--device", device]
    if epoch_checkpoint:
        argv += ["--epoch-checkpoint"]
    if double_readout_width:
        argv += ["--double-readout-width"]
    if end_of_trick_value_only:
        argv += ["--end-of-trick-value-only"]
    return argv + speed_argv(prefetch=prefetch, defer_stats=defer_stats, resident_shard=resident_shard)


def polish_checkpoint(checkpoint, cache, recipe, out, *, epochs, lr, expected_sample=None, expected_encode_rounds=None,
                      expected_cache_encode=None, finish_selection=False, device="cpu", epoch_checkpoint=False,
                      placement=None, copy_initial_selection=False, threads=16, double_readout_width=False,
                      end_of_trick_value_only=False, prefetch=0, defer_stats=False, resident_shard=False):
    from shengji.train import unified_readout

    corpus_weights = recipe.get("corpus_weight", [])
    with ExitStack() as leases:
        for worker in range(WORKERS):
            lock = leases.enter_context((cache / f"worker-{worker}.lock").open("rb"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        argv = polish_argv(checkpoint, cache, out, epochs=epochs, lr=lr, device=device,
                           epoch_checkpoint=epoch_checkpoint, threads=threads,
                           double_readout_width=double_readout_width, end_of_trick_value_only=end_of_trick_value_only,
                           prefetch=prefetch, defer_stats=defer_stats, resident_shard=resident_shard)
        unified_readout.check_cache_placement(cache, placement)
        if expected_cache_encode is not None:
            binding = json.loads((cache / unified_readout.CACHE_ENCODE).read_text())
            if binding != expected_cache_encode:
                raise ValueError("cache does not match the expected checkpoint and calibration inputs")
        if finish_selection and not placement:
            return finish_polish_selection(out, checkpoint, argv, epochs, copy_initial_selection=copy_initial_selection)
        if json.loads((cache / unified_readout.CACHE_DEVICE).read_text()) != {"device": "cpu"}:
            raise ValueError("expected a CPU cache")
        if expected_encode_rounds is not None:
            binding = json.loads((cache / unified_readout.CACHE_ENCODE).read_text())
            if binding.get("rounds_per_batch") != expected_encode_rounds:
                raise ValueError("cache encoder batch size differs from the requested polish input")
        records = [json.loads((cache / f"DONE.{i}").read_text()) for i in range(WORKERS)]
        groups, chunks = records[0]["groups"], records[0]["chunks"]
        if (type(chunks) is not int or chunks <= 0 or type(groups) is not int
                or groups != (chunks + GROUP_CHUNKS - 1) // GROUP_CHUNKS or any(r != records[0] for r in records)
                or records[0].get("corpus_weight", []) != corpus_weights):
            raise ValueError("inconsistent cache partition totals or weights")
        if expected_cache_encode is not None and records[0].get("calibration") != expected_cache_encode.get("calibration"):
            raise ValueError("cache partition calibration differs from the expected calibration inputs")
        if expected_sample is not None and (
                records[0].get("sample") != expected_sample or chunks != expected_sample["chunks"]):
            raise ValueError("cache does not match the expected sampled training set")
        expected = {f"train-{i:04d}.npz" for i in range(groups)}
        shards = unified_readout.cache_train_shards(cache, placement)
        calib = cache / "calib-0000.npz"
        if expected != {path.name for path in shards} or not calib.is_file() or (placement and calib.is_symlink()):
            raise ValueError("incomplete dense cache")
        if finish_selection:
            return finish_polish_selection(out, checkpoint, argv, epochs, copy_initial_selection=copy_initial_selection)
        for path in shards:
            with ZipFile(path) as shard:
                if ("leaf_w.npy" in shard.namelist()) != bool(corpus_weights):
                    raise ValueError(f"corpus weight columns differ from the fit recipe in {path.name}")
        resume = epoch_checkpoint and (out / unified_readout.POLISH_CHECKPOINT).is_file()
        out.mkdir(parents=True, exist_ok=resume)
        if placement:
            rc = unified_readout.polish(unified_readout.build_parser().parse_args(argv), placement=placement)
        else:
            rc = unified_readout.main(argv)
        if rc:
            return rc
        terminal = (out / "status.log").read_text().splitlines()[-1]
        result = re.fullmatch(r"\S+ POLISH DONE best_epoch=([0-9]+) calib .+ sha256=[0-9a-f]{64}", terminal)
        if not result or int(result[1]) > epochs:
            raise ValueError("missing polish selection")
        _publish_selection(out, checkpoint, int(result[1]), copy_initial_selection,
                           double_readout_width=double_readout_width)
        return 0


def finish_polish_selection(out, checkpoint, argv, epochs, *, copy_initial_selection=False):
    from shengji.train import unified_readout
    from sz2_export_arm import file_sha

    status = (out / "status.log").read_text().splitlines()
    done = re.fullmatch(r"\S+ POLISH DONE best_epoch=([0-9]+) calib .+ sha256=([0-9a-f]{64})",
                        status[-1]) if status else None
    if not done or int(done[1]) > epochs or (out / "STOP").exists():
        raise ValueError("expected a completed polish before selection recovery")
    digest = file_sha(checkpoint)
    starts = [line for line in status if " POLISH START " in line]
    if len(starts) != 1 or f" ckpt={digest} " not in starts[0]:
        raise ValueError("polish started from a different joint checkpoint")
    best = out / "best.pt"
    if best.is_symlink() or file_sha(best) != done[2]:
        raise ValueError("best checkpoint differs from the polish terminal")
    _, saved = unified_readout.load_checkpoint(best)
    settings = vars(unified_readout.build_parser().parse_args(argv))
    if settings["device"] == "cpu":
        del settings["device"]  # CPU polish omits its default device from saved settings.
    for option in unified_readout.POLISH_SPEED_OPTIONS:
        settings.pop(option, None)
    epoch = int(done[1])
    if saved["run"]["polish"] != settings or saved["calib"]["polish_epoch"] != epoch:
        raise ValueError("completed polish settings or winning epoch differ")
    _publish_selection(out, checkpoint, epoch, copy_initial_selection,
                       double_readout_width=settings.get("double_readout_width", False))
    return 0


def _publish_selection(out, checkpoint, epoch, copy_initial_selection, *, double_readout_width):
    selected = out / "selected.pt"
    # The wide initialization lives in best.pt even when pass zero wins.
    if epoch or double_readout_width:
        os.link(out / "best.pt", selected)
        return
    if not copy_initial_selection:
        os.link(checkpoint, selected)
        return
    with checkpoint.open("rb") as source, tempfile.NamedTemporaryFile(dir=out) as pending:
        shutil.copyfileobj(source, pending)
        pending.flush()
        os.fsync(pending.fileno())
        os.link(pending.name, selected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=("S", "M"))
    parser.add_argument("--double-readout-width", action="store_true")
    parser.add_argument("--end-of-trick-value-only", action="store_true")
    parser.add_argument("--finish-selection", action="store_true",
                        help="publish the winner of a completed polish")
    parser.add_argument("--prefetch", type=int, default=0,
                        help="prepare up to DEPTH minibatches (or resident shards) ahead on one thread")
    parser.add_argument("--defer-stats", action="store_true",
                        help="read polish loss sums to the host once per shard instead of every minibatch")
    parser.add_argument("--resident-shard", action="store_true",
                        help="copy each cache shard to the device once and gather minibatches there")
    args = parser.parse_args()
    try:
        sys.exit(polish_arm(JOINT, args.arm, FLEET / "codex-sz2-cache-v1",
                            FLEET / "codex-sz2-polish-v1", RECIPE, RECIPE_SHA,
                            double_readout_width=args.double_readout_width,
                            end_of_trick_value_only=args.end_of_trick_value_only,
                            finish_selection=args.finish_selection,
                            prefetch=args.prefetch, defer_stats=args.defer_stats,
                            resident_shard=args.resident_shard))
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(f"polish refused: {exc}")
