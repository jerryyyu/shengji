"""Seal a Fly acceptance plan from its reviewed binding and collected shard metadata."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from fly_declare_admission import APP
import rt5_udv_cohort as cohort


def finalize(root, binding_sha256):
    root = root.absolute()
    if root.resolve() != root or not root.is_dir():
        raise ValueError("expected canonical cohort root")
    cohort._hold(root)
    plan = json.loads(cohort._sealed(root / "binding.json", cohort.META_BYTES, binding_sha256))
    if plan["app"] != APP or not plan["reader"]["name"]:
        raise ValueError("expected the isolated timing app and a named reader")
    cohort._reader_ref(plan, plan["reader"]["name"])
    cohort.room.require_registered_span(plan["window"], plan["seed0"], 0, plan["count"])
    for shard in plan["shards"]:
        if (shard.keys() != {"machine", "start", "count", "inventory_sha256"}
                or not re.fullmatch(r"[a-f0-9]+", shard["machine"])):
            raise ValueError("expected an inventory-only shard binding")
        directory = root / shard["machine"]
        for name, field in (("receipt.json", "receipt_sha256"), ("producer.done", "terminal_sha256"),
                            ("cpu-observation.json", "cpu_sha256")):
            shard[field] = sha256(cohort._bytes(directory / name, cohort.META_BYTES)).hexdigest()
    tapes, _ = cohort._shards(root, plan)
    for path, receipt in tapes:
        if path.resolve() != path or not path.is_file() or path.stat().st_size != receipt["bytes"]:
            raise ValueError("transported timing tape is missing or incomplete")
    cohort._hold(root)
    raw = (json.dumps(plan, allow_nan=False, sort_keys=True) + "\n").encode()
    if len(raw) > cohort.META_BYTES:
        raise ValueError("acceptance plan exceeds the reader's metadata bound")
    with (root / "plan.json").open("xb") as stream:
        stream.write(raw)
    return sha256(raw).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("binding_sha256")
    args = parser.parse_args()
    print(finalize(args.root, args.binding_sha256))
