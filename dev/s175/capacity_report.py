"""Summarize a completed RT5 capacity sample without opening fit or corpus inputs.

Writer reserve is the sum of each worker's largest observed shard on the volume,
including worker zero's calibration shard internally. It estimates headroom
from this sample. The trainer logs cumulative epoch-loop seconds, excluding
startup and publication. Cache wall time and polish wall time need a stage timer.

Polish storage uses logical file sizes and counts hardlinks once. The peak
estimate uses the final file sizes for the epoch checkpoint replacement,
possible best checkpoint republication, and selection.
"""
import argparse
from contextlib import ExitStack
import fcntl
import json
from os.path import samestat
from pathlib import Path
import re
import stat
import sys
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import numpy as np

if __package__:
    from . import post_fit
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import post_fit

import sz2_cache_arm
from shengji.train import unified_readout as ur


SHA256 = r"[0-9a-f]{64}"
START = re.compile(rf"\S+ POLISH START shards=(\d+) epochs=(\d+) body_params=\d+ "
                   rf"ckpt=({SHA256}) corpus_weighted=True init calib \{{.*\}}( device=mps)?")
MPS_FALLBACK = re.compile(r"\S+ DEVICE mps with PYTORCH_ENABLE_MPS_FALLBACK=1: "
                          r"ops the MPS backend lacks run on the CPU")
EPOCH = re.compile(r"\S+ POLISH EPOCH (\d+) train .+ calib .+ \((-?\d+)s\)")
RESUME = re.compile(r"\S+ POLISH RESUME completed_epochs=(\d+)")
DONE = re.compile(rf"\S+ POLISH DONE best_epoch=(\d+) calib .+ sha256=({SHA256})")


def _cache_files(cache, placement, cap, arm, compress):
    ur.check_cache_placement(cache, placement)
    encode = json.loads((cache / ur.CACHE_ENCODE).read_text())
    if encode.get("compression") != ("deflate" if compress else None):
        raise ValueError("capacity cache compression differs")
    device = json.loads((cache / ur.CACHE_DEVICE).read_text())
    receipts = sorted(cache.glob("DONE.*"))
    if {path.name for path in receipts} != {f"DONE.{i}" for i in range(sz2_cache_arm.WORKERS)}:
        raise ValueError("capacity cache needs all worker receipts")
    records = [json.loads(path.read_text()) for path in receipts]
    if any(record != records[0] for record in records):
        raise ValueError("capacity cache worker receipts differ")
    record = records[0]
    sample = record["sample"]
    binding = encode["sample"]
    group_chunks, groups, chunks = binding["group_chunks"], record["groups"], record["chunks"]
    nominal_rows = sample["rows"]
    rounds = sz2_cache_arm.MEDIUM_ENCODE_ROUNDS if arm == "B" else ur.CACHE_DEFAULT_ENCODE_ROUNDS
    if (device != {"device": "cpu"} or encode["rounds_per_batch"] != rounds
            or group_chunks != sz2_cache_arm.GROUP_CHUNKS
            or binding["workers"] != sz2_cache_arm.WORKERS or binding["max_groups"] is not None
            or not re.fullmatch(SHA256, binding["inputs_sha256"])
            or not re.fullmatch(SHA256, encode["calibration"])
            or record["calibration"] != encode["calibration"]
            or binding["receipt"] != sample or sample["cap_rows"] != cap
            or not record["corpus_weight"]
            or not all(type(n) is int and n > 0 for n in (group_chunks, groups, chunks, nominal_rows))
            or chunks != sample["chunks"] or nominal_rows > cap
            or groups != (chunks + group_chunks - 1) // group_chunks):
        raise ValueError("capacity cache receipts differ from the expected encoder or sample")
    shards = ur.cache_train_shards(cache, placement)
    calib = cache / "calib-0000.npz"
    if [path.name for path in shards] != sorted(f"train-{i:04d}.npz" for i in range(groups)) or not calib.is_file():
        raise ValueError("incomplete dense capacity cache")
    return sample, shards, calib


def _shard_totals(path, *, training, compress):
    with ZipFile(path) as archive:
        method = ZIP_DEFLATED if compress else ZIP_STORED
        if any(member.compress_type != method for member in archive.infolist()):
            raise ValueError(f"{path}: capacity shard compression differs")
        if training and "leaf_w.npy" not in archive.namelist():
            raise ValueError(f"{path}: missing corpus weights")
        with archive.open("c.npy") as stream:
            version = np.lib.format.read_magic(stream)
            readers = {(1, 0): np.lib.format.read_array_header_1_0, (2, 0): np.lib.format.read_array_header_2_0}
            if version not in readers:
                raise ValueError(f"{path}: unsupported cache c.npy version")
            shape, fortran, dtype = readers[version](stream)
            stored_data_bytes = archive.getinfo("c.npy").file_size - stream.tell()
    if (len(shape) != 2 or min(shape) <= 0 or fortran or dtype != np.dtype(np.float16)
            or shape[0] * shape[1] * dtype.itemsize != stored_data_bytes):
        raise ValueError(f"{path}: invalid capacity cache row array")
    return dict(rows=shape[0], bytes=path.stat().st_size)


def _polish_status(path, shards, fit_sha):
    lines = path.read_text().splitlines()
    start_index = next((i for i, line in enumerate(lines) if START.fullmatch(line)), None)
    if start_index is None or any(not MPS_FALLBACK.fullmatch(line) for line in lines[:start_index]):
        raise ValueError("missing or out-of-order capacity polish start")
    start = START.fullmatch(lines[start_index])
    done = DONE.fullmatch(lines[-1])
    device = "mps" if start[4] else "cpu"
    if (start.groups()[:3] != (str(shards), str(post_fit.POLISH_EPOCHS), fit_sha)
            or not done or not 0 <= int(done[1]) <= post_fit.POLISH_EPOCHS):
        raise ValueError("capacity polish start or terminal differs")
    completed, seconds, resumed, stopped = 0, 0, False, False
    valid_timing = True
    for line in lines[start_index + 1:-1]:
        if resume := RESUME.fullmatch(line):
            cursor = int(resume[1])
            # An epoch checkpoint is saved before its log entry.
            if not completed <= cursor <= min(completed + 1, post_fit.POLISH_EPOCHS):
                raise ValueError("capacity polish resume cursor differs")
            completed, seconds, resumed, stopped = cursor, 0, True, False
        elif epoch := EPOCH.fullmatch(line):
            next_epoch, next_seconds = map(int, epoch.groups())
            if stopped or next_epoch != completed + 1:
                raise ValueError("capacity polish epoch sequence differs")
            valid_timing = valid_timing and next_seconds >= seconds
            completed, seconds = next_epoch, next_seconds
        elif line.endswith("STOPPED (STOP file)"):
            stopped = True
        elif not MPS_FALLBACK.fullmatch(line):
            raise ValueError("unexpected capacity polish status")
    if stopped or completed != post_fit.POLISH_EPOCHS:
        raise ValueError("capacity polish did not finish all epochs")
    cpu_fallback = any(MPS_FALLBACK.fullmatch(line) for line in lines)
    if cpu_fallback and device != "mps":
        raise ValueError("capacity polish fallback and device differ")
    return dict(completed_epochs=completed, best_epoch=int(done[1]), resumed=resumed,
                device=device, cpu_fallback_enabled=cpu_fallback,
                epoch_loop_seconds=seconds if valid_timing and not resumed else None, wall_seconds=None)


def _sized_regular_file(path):
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise ValueError(f"{path}: expected a nonempty regular file") from exc
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
        raise ValueError(f"{path}: expected a nonempty regular file")
    return info


def _polish_storage(directory, fit, best_epoch):
    checkpoint = ur.POLISH_CHECKPOINT
    files = {
        name: _sized_regular_file(directory / name)
        for name in (checkpoint, "best.pt", "selected.pt", "status.log")
    }
    best, selected = files["best.pt"], files["selected.pt"]
    selected_shares_best = samestat(best, selected)
    if best_epoch and not selected_shares_best:
        raise ValueError("capacity polish selection must hardlink the best checkpoint")
    if not best_epoch and (selected.st_nlink != 1
                           or selected.st_size != _sized_regular_file(fit / "best.pt").st_size):
        raise ValueError("capacity polish selection must be a complete private copy of the fit checkpoint")

    sizes = {name: info.st_size for name, info in files.items()}
    retained = sum(sizes.values()) - (selected.st_size if selected_shares_best else 0)
    # Epoch replacement precedes publication. A resumed publisher can replace
    # an existing best before linking or copying selected.pt.
    replacement = {checkpoint: sizes[checkpoint], "best.pt": best.st_size}
    peak = max(retained, sizes["status.log"] + max(
        2 * sizes[checkpoint], sizes[checkpoint] + 2 * best.st_size,
    ))
    return dict(file_bytes=sizes, selected_shares_best=selected_shares_best, retained_bytes=retained,
                replacement_temp_bytes=replacement, estimated_peak_bytes=peak)


def report(fit, fit_sha, output, split, cap, *, stride=None, calibration_only=False, compress=False):
    if not fit.is_absolute() or fit.name not in ("A", "B") or not re.fullmatch(SHA256, fit_sha):
        raise ValueError("capacity report requires an absolute fit arm path and checkpoint digest")
    internal, external = post_fit.capacity_paths(fit, output, split)
    cache = internal / "cache"
    placement = ur.cache_placement(cache, external, split[1], internal_stride=stride or ur.CACHE_INTERNAL_STRIDE,
                                   calibration_only_internal=calibration_only)
    expected = dict(fit=str(fit.resolve()), sha256=fit_sha, output=str(output), placement=placement)
    if any(json.loads((path / "capacity-input.json").read_text()) != expected for path in (internal, external)):
        raise ValueError("capacity report input differs from the reserved fit or placement")

    with ExitStack() as leases:
        for worker in range(sz2_cache_arm.WORKERS):
            lock = leases.enter_context((cache / f"worker-{worker}.lock").open("rb"))
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        sample, shards, calibration = _cache_files(cache, placement, cap, fit.name, compress)
        polish_dir = internal / "polish"
        polish = _polish_status(polish_dir / "status.log", len(shards), fit_sha)
        polish["storage"] = _polish_storage(polish_dir, fit, polish["best_epoch"])
        calib = _shard_totals(calibration, training=False, compress=compress)
        volumes = {path: dict(train_shards=0, train_rows=0, train_bytes=0, max_shard_bytes_by_worker={})
                   for path in (cache, external)}
        # The cache producer writes calibration on worker zero before its training groups.
        volumes[cache]["max_shard_bytes_by_worker"]["0"] = calib["bytes"]
        for shard in shards:
            worker = str(int(shard.stem.removeprefix("train-")) % sz2_cache_arm.WORKERS)
            totals = _shard_totals(shard, training=True, compress=compress)
            volume = volumes[shard.parent]
            volume["train_shards"] += 1
            volume["train_rows"] += totals["rows"]
            volume["train_bytes"] += totals["bytes"]
            maxima = volume["max_shard_bytes_by_worker"]
            maxima[worker] = max(maxima.get(worker, 0), totals["bytes"])
        emitted_rows = sum(volume["train_rows"] for volume in volumes.values())
        nominal_rows = sample["rows"]
        if emitted_rows > nominal_rows:
            raise ValueError("emitted cache rows exceed the nominal sample")
        for volume in volumes.values():
            volume["sampled_writer_reserve_bytes"] = sum(volume["max_shard_bytes_by_worker"].values())
    return dict(arm=fit.name, fit_sha256=fit_sha, placement=placement, sample=sample,
                training_rows=dict(nominal=nominal_rows, emitted=emitted_rows, not_emitted=nominal_rows - emitted_rows),
                compression="deflate" if compress else "stored", calibration=calib,
                internal=volumes[cache], external=volumes[external], cache_wall_seconds=None, polish=polish)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit", required=True, type=Path)
    parser.add_argument("--fit-sha256", required=True)
    parser.add_argument("--capacity-out", required=True, type=Path)
    parser.add_argument("--cache-sample-rows", required=True, type=int)
    parser.add_argument("--compress-cache", action="store_true")
    post_fit.add_split_cache_arg(parser)
    args = parser.parse_args(argv)
    split = post_fit.split_cache_settings(args.split_cache, internal_stride=args.cache_internal_stride,
                                         calibration_only_internal=args.cache_calibration_only_internal)
    if not split or args.cache_sample_rows < 1:
        parser.error("capacity report requires split storage and a positive sample cap")
    result = report(args.fit, args.fit_sha256, args.capacity_out, split, args.cache_sample_rows,
                    stride=args.cache_internal_stride, calibration_only=args.cache_calibration_only_internal,
                    compress=args.compress_cache)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
