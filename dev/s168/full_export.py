"""Publish the matched serving packages from a completed S168 fit."""

import argparse
import io
import json
import os
from pathlib import Path
import re
import tempfile

from shengji import releases
from shengji.train.belief_sampler import export_unified_refresh

from fit_inputs import check_checkpoint
from holdout_spec import verified_bytes


TRAIN_DONE = re.compile(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ === TRAIN DONE ===")


def publish(fleet, fit, plan, plan_sha256, package_dir, out):
    status, checkpoint = fit / "status.log", fit / "best.pt"
    if any(path.is_symlink() or not path.is_file() for path in (status, checkpoint)):
        raise ValueError("expected completed fit status and checkpoint files")
    with status.open("rb") as stream:
        stream.seek(max(0, status.stat().st_size - 256))
        tail = stream.read(256)
    if not tail.endswith(b"\n") or not TRAIN_DONE.fullmatch(tail.splitlines()[-1]):
        raise ValueError("expected a final TRAIN DONE in the fit status")

    # Validate and export the same checkpoint even if its path is replaced.
    snapshot = checkpoint.read_bytes()
    check_checkpoint(json.loads(verified_bytes(plan, plan_sha256)), fleet, io.BytesIO(snapshot))
    env = releases.load(55)["env"]
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)

    staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.", dir=out.parent))
    pair = export_unified_refresh(
        snapshot,
        unified=package_dir / Path(env["SHENGJI_PV_UNIFIED_CKPT"]).name,
        unified_sha256=env["SHENGJI_PV_UNIFIED_SHA256"],
        belief=package_dir / Path(env["SHENGJI_PV_BELIEF_CKPT"]).name,
        belief_sha256=env["SHENGJI_PV_BELIEF_SHA256"],
        out=staging / "pair",
    )
    # Claim a fresh destination, then publish both packages in one rename.
    out.mkdir()
    os.replace(staging / "pair", out)
    staging.rmdir()
    for package in pair.values():
        package["path"] = str(out / Path(package["path"]).name)
    return pair


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fleet", required=True, type=Path)
    parser.add_argument("--fit", required=True, type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--package-dir", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    print(json.dumps(publish(**vars(args)), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
