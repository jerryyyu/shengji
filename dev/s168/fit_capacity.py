"""Measure the staged, row-capped S168 trainer after supervised preflight."""

import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import time


BELIEF_SHA256 = "35e225cf3afd460d231a44192e60be8595a5d7fce81c860f0bfe3153506f66e3"
SCHEMA = "shengji-s168-fit-capacity-v1"
TIMESTAMP = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"
LOSS = r"[0-9]+\.[0-9]{4}"
START = re.compile(rf"{TIMESTAMP} START params=[1-9]\d* cached_train_rows=([1-9]\d*) chunks=([1-9]\d*) config=(.+)")
BUFFER = re.compile(rf"{TIMESTAMP} epoch 1 buffer (\d+)/(\d+) train {LOSS} \(\d+s\)")
EPOCH = re.compile(rf"{TIMESTAMP} EPOCH 1 train {LOSS} calib {LOSS} \((\d+)s\)")
DONE = re.compile(rf"{TIMESTAMP} === TRAIN DONE ===$")


def _settings(fleet, out):
    return {
        "data": [str(fleet / f"codex-r55-tranche1-leg{leg:02d}-v1/rt4-extract")
                 for leg in range(1, 9)],
        "out": str(out),
        "init": str(fleet / "claude-s170-v1/inputs/ut-rt4-belief-35e225cf.npz"),
        "init_sha256": BELIEF_SHA256,
        "belief_head_only": True,
        "eval_rows": "all",
        "epochs": 1,
        "lr": 0.0001,
        "seed": 168,
        "calib_rows": 60000,
        "threads": 4,
        "loader_threads": 2,
        "rounds_per_batch": 4,
        "buffer_chunks": 8,
        "max_train_rows": 32000,
        "save_every": 0.0,
    }


def train_argv(fleet, out):
    argv = [sys.executable, "-BP", "-m", "shengji.train.belief_seq", "train"]
    for name, value in _settings(fleet, out).items():
        argv.append("--" + name.replace("_", "-"))
        if isinstance(value, list):
            argv.extend(value)
        elif value is not True:
            argv.append(str(value))
    return argv


def training_progress(out, fleet):
    """Verify the fresh trainer's status and checkpoint files without loading tensors."""
    status_path = out / "status.log"
    with status_path.open() as stream:
        status = stream.read(1_000_001)
    if len(status) > 1_000_000 or not status.endswith("\n"):
        raise ValueError("trainer status is oversized or incomplete")
    lines = status.splitlines()
    start = START.fullmatch(lines[0]) if lines else None
    epoch = EPOCH.fullmatch(lines[-2]) if len(lines) >= 3 else None
    if not start or not epoch or not DONE.fullmatch(lines[-1]):
        raise ValueError("expected a fresh one-epoch training completion")
    selected_rows, selected_chunks = map(int, start.groups()[:2])
    observed = json.loads(start[3])
    settings = _settings(fleet, out)
    if (not isinstance(observed, dict) or any(observed.get(key) != value for key, value in settings.items())
            or selected_rows < selected_chunks):
        raise ValueError("trainer START does not match the capacity recipe")
    buffers = math.ceil(selected_chunks / settings["buffer_chunks"])
    # A save-every-zero run records each completed buffer at its next boundary.
    progress = [BUFFER.fullmatch(line) for line in lines[2:-2]]
    if (len(progress) != buffers - 1
            or any(not match or (int(match[1]), int(match[2])) != (index, buffers)
                   for index, match in enumerate(progress, 1))):
        raise ValueError("trainer buffer checkpoint progress is incomplete")
    checkpoint, best = out / "checkpoint.pt", out / "best.pt"
    if any(path.is_symlink() or not path.is_file() or not path.stat().st_size
           for path in (checkpoint, best)):
        raise ValueError("completed trainer checkpoint files are missing")
    return {
        "selected_rows": selected_rows,
        "selected_chunks": selected_chunks,
        "epoch_seconds": int(epoch[1]),
        "buffer_checkpoint_writes": len(progress),
        "checkpoint_writes": len(progress) + 1,
        "checkpoint_bytes": checkpoint.stat().st_size,
    }


def run_capacity(fleet, out):
    fleet = fleet.resolve()
    out = out.absolute()
    out.mkdir()
    argv = train_argv(fleet, out)
    free_before = shutil.disk_usage(out).free
    start = time.monotonic()
    # Keep the child in the supervised process group and measure its own RSS.
    actions = [
        (os.POSIX_SPAWN_OPEN, 1, out / "trainer.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
        (os.POSIX_SPAWN_DUP2, 1, 2),
    ]
    pid = os.posix_spawn(argv[0], argv, os.environ, file_actions=actions)
    _, status, usage = os.wait4(pid, 0)
    elapsed = time.monotonic() - start
    returncode = os.waitstatus_to_exitcode(status)
    if returncode:
        raise ValueError(f"trainer exited with status {returncode}; see {out / 'trainer.log'}")
    progress = training_progress(out, fleet)
    rss_unit = 1 if sys.platform == "darwin" else 1024
    receipt = dict(
        schema=SCHEMA, status="DONE", **progress,
        elapsed_seconds=elapsed, trainer_peak_rss_bytes=usage.ru_maxrss * rss_unit,
        free_disk_before_bytes=free_before, free_disk_after_bytes=shutil.disk_usage(out).free,
    )
    pending = out / "capacity.json.tmp"
    with pending.open("x") as stream:
        json.dump(receipt, stream, indent=2, allow_nan=False)
        stream.write("\n")
    os.replace(pending, out / "capacity.json")
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fleet", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        result = run_capacity(args.fleet, args.out)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"S168 capacity: {exc}\n")
    print(json.dumps(result, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
