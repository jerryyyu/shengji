"""Collect and seal the reserved single-stream W64 training cohort."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from shengji.luna.atomic_io import publish_exclusive_bytes

from . import distill_pilot as pilot

KIND = pilot.SCALE_TEACHER
PAIR_SHA = "437833d187681d1b78f99dab9c48c6e916cacd2f31b4a3c4667e004ca6165448"
MODEL_SHA = "d87eed7e92acc9b17ed1743a47ef282218bd10cd86e19f44c186a2e38ed8456f"
WORKERS = 8


def shard_name(index):
    return f"{KIND}-{index:02d}.json"


def collect(out, identity, run_shard):
    start = pilot.registered_window(KIND)
    count = pilot.window_count(KIND) // pilot.SHARD
    names = [shard_name(index) for index in range(count)]
    out.mkdir(exist_ok=True)
    if out.is_symlink():
        raise ValueError("expected a local training shard directory")
    receipt = out / "collection.json"
    manifest = out / "SHA256SUMS"
    if manifest.exists() or manifest.is_symlink():
        raise ValueError("training collection already sealed")
    encoded = (json.dumps(identity, sort_keys=True) + "\n").encode()
    if receipt.is_symlink():
        raise ValueError("training collection identity must be a regular file")
    if receipt.exists():
        if receipt.read_bytes() != encoded:
            raise ValueError("partial training collection has a different identity")
    else:
        if any(out.iterdir()):
            raise ValueError("nonempty training collection has no run identity")
        publish_exclusive_bytes(receipt, encoded)
    if {path.name for path in out.iterdir()} - {receipt.name, *names}:
        raise ValueError("unexpected file in training collection")

    missing = [index for index, name in enumerate(names) if not (out / name).exists()]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        pending = [pool.submit(run_shard, index) for index in missing]
        try:
            for completed, future in enumerate(as_completed(pending), 1):
                future.result()
                if completed % 16 == 0 or completed == len(pending):
                    print(f"collected {completed}/{len(pending)} missing shards", flush=True)
        except BaseException:
            for future in pending:
                future.cancel()
            raise

    lines, keys = [], set()
    for index, name in enumerate(names):
        path = out / name
        if path.is_symlink() or not path.is_file():
            raise ValueError("training shard must be a regular file")
        raw = path.read_bytes()
        deals = pilot.shard_deals(json.loads(raw), KIND, index, MODEL_SHA, start)
        keys.update(deal["key"] for deal in deals)
        lines.append(f"{sha256(raw).hexdigest()}  {name}\n")
    pilot.validate_keys(keys, KIND)
    seal = "".join(lines).encode()
    publish_exclusive_bytes(manifest, seal)
    return sha256(seal).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rt5-pair", required=True, type=Path)
    parser.add_argument("--packages", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--source-head", required=True)
    args = parser.parse_args()
    if sha256(args.rt5_pair.read_bytes()).hexdigest() != PAIR_SHA:
        parser.error("RT5 pair seal differs")
    expected = dict(source_head=args.source_head, model_sha=MODEL_SHA, pair_sha=PAIR_SHA,
                    window=pilot.WINDOWS[KIND][0], deal_keys_sha=pilot.WINDOWS[KIND][3])

    def run_shard(index):
        subprocess.run([sys.executable, "-m", "dev.bd_declare_speed.distill_pilot",
                        "--rt5-pair", str(args.rt5_pair), "--packages", str(args.packages),
                        "collect", KIND, "--shard", str(index), "--out-dir", str(args.out)], check=True)

    print(f"manifest_sha256={collect(args.out, expected, run_shard)}", flush=True)


if __name__ == "__main__":
    main()
