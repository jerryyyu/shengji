"""Build one CPU cache partition from a completed SZ2 joint arm under its host supervisor."""
import argparse
import fcntl
import hashlib
import json
import re
import sys

from sz2_joint_segment import FLEET, RECIPE, RECIPE_SHA

JOINT = FLEET / "codex-sz2-joint-v1/capture"
WORKERS = 3
MEDIUM_ENCODE_ROUNDS = 4
GROUP_CHUNKS = 24


def arm_inputs(joint, arm, output, recipe_path, recipe_sha):
    if arm not in ("S", "M"):
        raise ValueError("invalid joint arm")
    status = (joint / "launcher.status").read_text().splitlines()
    if status and re.fullmatch(r"LANE UNLOCKED sz2-joint-v1 \S+ /\S+", status[-1]):
        status.pop()
    if not status or not re.fullmatch(r"LANE DONE sz2-joint-v1 \S+ joint arms complete rc=0", status[-1]):
        raise ValueError("joint arms did not complete")
    train = joint / arm / "train"
    checkpoint = train / "best.pt"
    terminal = (train / "status.log").read_text().splitlines()
    witness = re.fullmatch(r"\S+ UTR DONE best=(.+) sha256=([0-9a-f]{64})", terminal[-1]) if terminal else None
    if not witness or witness[1] != str(checkpoint):
        raise ValueError("expected this arm's completed checkpoint")
    with checkpoint.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != witness[2]:
            raise ValueError("checkpoint differs from trainer terminal")
    raw = recipe_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != recipe_sha:
        raise ValueError("FT500k recipe changed")
    recipe = json.loads(raw)
    identity = f"{witness[2]}-{recipe_sha}"
    if arm == "M":
        identity += f"-encode{MEDIUM_ENCODE_ROUNDS}"
    cache = output / arm / identity
    return checkpoint, cache, recipe


def cache_partition(joint, arm, worker, output, recipe_path, recipe_sha):
    if worker not in range(WORKERS):
        raise ValueError("invalid cache partition")
    checkpoint, cache, recipe = arm_inputs(joint, arm, output, recipe_path, recipe_sha)
    return write_partition(checkpoint, cache, recipe, worker,
                           encode_rounds=MEDIUM_ENCODE_ROUNDS if arm == "M" else None)


def partition_args(checkpoint, cache, recipe, worker, *, encode_rounds=None, sample_rows=None,
                   use_recipe_calibration=False, compress_cache=False, selective_compress: bool = False,
                   device: str = "cpu", bf16: bool = False, threads=8):
    if worker not in range(WORKERS):
        raise ValueError("invalid cache partition")
    args = ["cache", "--ckpt", str(checkpoint), "--data", *recipe["data"], "--out", str(cache),
            "--seed", str(recipe["seed"]), "--device", device, "--threads", str(threads),
            "--worker", str(worker), "--workers", str(WORKERS), "--group-chunks", str(GROUP_CHUNKS),
            "--calib-rows", str(recipe["calib_rows"]) if use_recipe_calibration else "180000"]
    for flag, opt in ((compress_cache, "--compress-cache"), (selective_compress, "--selective-compress"),
                      (bf16, "--bf16")):
        if flag:
            args.append(opt)
    if use_recipe_calibration:
        args.extend(["--calib-data", *recipe["calib_data"]])
    if encode_rounds is not None:
        args.extend(["--encode-rounds-per-batch", str(encode_rounds)])
    if sample_rows is not None:
        args.extend(["--sample-train-rows", str(sample_rows)])
    for key in ("store_map", "corpus_weight", "outcome_manifest_pin"):
        for value in recipe.get(key, ()):
            args.extend(["--" + key.replace("_", "-"), value])
    for start, end in recipe["exclude_seed_window"]:
        args.extend(["--exclude-seed-window", f"{start}:{end}"])
    return args


def write_partition(checkpoint, cache, recipe, worker, *, encode_rounds=None, sample_rows=None,
                    use_recipe_calibration=False, compress_cache=False, selective_compress: bool = False,
                    device: str = "cpu", bf16: bool = False, placement=None, write_floors=None,
                    threads=8, calibration_threads=4):
    from shengji.train import unified_readout

    args = partition_args(checkpoint, cache, recipe, worker, encode_rounds=encode_rounds, sample_rows=sample_rows,
                          use_recipe_calibration=use_recipe_calibration, compress_cache=compress_cache,
                          selective_compress=selective_compress, device=device, bf16=bf16, threads=threads)
    cache.mkdir(parents=True, exist_ok=True)
    with (cache / f"worker-{worker}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if placement or calibration_threads != 4:
            return unified_readout.cache(unified_readout.build_parser().parse_args(args), placement=placement,
                                         write_floors=write_floors, calibration_threads=calibration_threads)
        return unified_readout.main(args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=("S", "M"))
    parser.add_argument("worker", type=int, choices=range(WORKERS))
    args = parser.parse_args()
    try:
        return cache_partition(JOINT, args.arm, args.worker, FLEET / "codex-sz2-cache-v1",
                               RECIPE, RECIPE_SHA)
    except (ValueError, KeyError, OSError) as exc:
        print(f"cache refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
