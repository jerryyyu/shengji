"""Capture the proposed S177 disabled-fallback cohort under its admitted lane."""
from __future__ import annotations

import argparse
import fcntl
import os
from pathlib import Path
import subprocess
import sys

CONTROL_HEAD = "9475cf2b828d71a2696f40c59fd8319aa2bdec83"
OFF_HEAD = "58d7846855c69fe5ac7820acacd43cafc3145133"
SEED0 = 2917700000
DEALS = 150
RECORDER = Path(__file__).resolve().with_name("off_identity.py")


def capture(out, control, off, inputs, *, resume=False):
    env = dict(os.environ, SHENGJI_FAST="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
               VECLIB_MAXIMUM_THREADS="1", MKL_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1")
    arms = (("control", control, CONTROL_HEAD), ("off", off, OFF_HEAD))
    legs = [(clock, arm, source, head, out / f"{arm}-{clock}.jsonl")
            for clock in ("normal", "short") for arm, source, head in arms]
    with (out / "capture.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for _, _, _, _, tape in legs:
            if os.path.lexists(tape) and (not resume or tape.is_symlink() or not tape.is_file()):
                raise ValueError(f"existing tape requires explicit resume from a regular file: {tape}")
        for clock, arm, source, head, tape in legs:
            command = [sys.executable, "-BI", str(RECORDER), "record",
                       "--source", str(source), "--head", head, "--arm", arm,
                       "--clock-mode", clock, "--seed0", str(SEED0), "--deals", str(DEALS),
                       "--out", str(tape), "--resumable"]
            for directory in inputs:
                command.extend(("--inputs", str(directory)))
            subprocess.run(command, env=env, check=True, pass_fds=(lock.fileno(),))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--off", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, action="append", required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    try:
        capture(args.out_dir, args.control, args.off, args.inputs, resume=args.resume)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"REFUSED: {exc}\n")


if __name__ == "__main__":
    main()
