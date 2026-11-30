"""Single-worker execution body for an admitted S174 Mini reservation."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from dev.s158b import seed_worker, supervisor
from dev.s174 import probe, stage_a
from shengji import releases


def write_seed(seed, slots, directories):
    directory = slots / str(seed)
    directory.mkdir()
    record = probe.play(seed, directories, False)
    return seed, seed_worker._publish(directory, json.dumps(record, allow_nan=False))


def run(root, directories, dispatch):
    if not re.fullmatch("[0-9a-f]{64}", dispatch):
        raise ValueError("invalid dispatch digest")
    root = Path(root).resolve()
    root.mkdir()
    slots = root / "slots"
    slots.mkdir()
    identity = dict(schema="s174-terminal-v1", root=str(root), dispatch_sha256=dispatch,
                    first_seed=stage_a.FIRST_SEED, deals=stage_a.DEALS, workers=1,
                    arm_name=releases.load(55)["bot_name"])
    try:
        seals = {}
        with (root / "progress").open("x") as progress:
            for seed in range(stage_a.FIRST_SEED, stage_a.FIRST_SEED + stage_a.DEALS):
                actual, digest = supervisor._bounded_seed(write_seed, seed, slots, directories, 900)
                if actual != seed:
                    raise ValueError("wrong seed returned")
                seals[seed] = digest
                print(seed, digest, file=progress, flush=True)
        manifest = json.dumps(seals, sort_keys=True).encode()
        (root / "slot-seals.json").write_bytes(manifest)
        terminal = dict(identity, status="LANE DONE", manifest_sha256=hashlib.sha256(manifest).hexdigest())
    except Exception as exc:
        supervisor._terminal(root, dict(identity, status="FAULT", error=type(exc).__name__))
        raise
    supervisor._terminal(root, terminal)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--package-dir", required=True, action="append")
    parser.add_argument("--dispatch-sha256", required=True)
    args = parser.parse_args()
    run(args.root, args.package_dir, args.dispatch_sha256)
