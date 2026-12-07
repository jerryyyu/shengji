"""Render the two same-initializer Smolgen DEV commands without starting a fit."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

from shengji.train import unified_readout as ur

from dev.s175 import matched_recipe, post_fit, r55_fit_inputs, suit_dev_loss

TRAIN_ROWS = 24_000_000
SMOLGEN_DIM = 16
MAX_SECONDS = 14_400
RESERVE_LEG = "codex-r55-tranche4-leg10-v1"


def build_plan(
    recipe: dict[str, Any], *, fleet: Path, reserve_sha: str,
    initializer_sha: str, output: Path,
) -> dict[str, Any]:
    """Omit one training-side leg and keep every other fit choice matched."""
    legs = {root.name: (root, seed0, heldout) for root, _, seed0, heldout in r55_fit_inputs.legs(fleet)}
    if RESERVE_LEG not in legs or legs[RESERVE_LEG][2]:
        raise ValueError("reserve must name a training-side R55 leg")
    reserve, seed0, _ = legs[RESERVE_LEG]
    reserve_extract = (reserve / "rt4-extract").resolve()
    train = [entry for entry in recipe["data"] if Path(entry).resolve() != reserve_extract]
    calib = [entry for entry in recipe["calib_data"] if Path(entry).resolve() != reserve_extract]
    if len(train) == len(recipe["data"]) or not train or not calib:
        raise ValueError("expected a fit recipe containing the reserved training extract and other data")
    manifest, actual = r55_fit_inputs._read(reserve / "store" / "manifest.json")
    if (actual, manifest["seed0"], manifest["clusters"]) != (reserve_sha, seed0, r55_fit_inputs.LEG_DEALS):
        raise ValueError("reserve store differs from its pinned cohort")
    match = dict(recipe, data=train, calib_data=calib, init_sha256=initializer_sha, max_train_rows=TRAIN_ROWS)
    suit_dev_loss._check_store_exposure(match, reserve / "store", reserve_sha, seed0)

    commands, identities = paired_commands(match, output)
    return {"argv": commands, "fit_settings_sha256": identities, "initializer_sha256": initializer_sha,
            "reserve_leg": RESERVE_LEG, "reserve_manifest_sha256": reserve_sha, "reserve_seed0": seed0,
            "max_train_rows": TRAIN_ROWS, "smolgen_dim": SMOLGEN_DIM}


def paired_commands(match: dict[str, Any], output: Path) -> tuple[dict[str, list[str]], dict[str, str]]:
    initializer = match["init_readout_ckpt"]
    if not initializer or any(match.get(key) for key in ("init", "init_ckpt", "scratch_arch", "declare", "smolgen_dim")):
        raise ValueError("expected a single baseline readout initializer and no declaration task")
    args_init = ["--init-readout-ckpt", initializer, "--init-sha256", match["init_sha256"]]
    commands, identities = {}, {}
    for arm in ("control", "treatment"):
        args = matched_recipe.joint_args(match, args_init, output / arm, match["device"], boundary=None, pause=False)
        args[args.index("--max-seconds") + 1] = str(MAX_SECONDS)
        args.extend(["--max-train-rows", str(TRAIN_ROWS), "--microbatch-rounds", str(match["microbatch_rounds"])])
        expected = dict(match)
        if arm == "treatment":
            args.extend(["--smolgen-dim", str(SMOLGEN_DIM)])
            expected["smolgen_dim"] = SMOLGEN_DIM
        actual_identity = ur._run_identity(ur.build_parser().parse_args(args))
        if actual_identity != expected:
            changed = sorted(key for key in actual_identity.keys() | expected.keys()
                             if actual_identity.get(key) != expected.get(key))
            raise ValueError(f"trainer identity differs from planned settings: {changed}")
        commands[arm] = [sys.executable, "-B", "-m", "shengji.train.unified_readout", *args]
        identities[arm] = post_fit.settings_digest(actual_identity)
    return commands, identities


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", required=True, type=Path)
    parser.add_argument("--recipe-sha256", required=True)
    parser.add_argument("--fleet", required=True, type=Path)
    parser.add_argument("--reserve-sha256", required=True)
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--fit-root", required=True, type=Path)
    args = parser.parse_args()
    raw = args.recipe.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.recipe_sha256:
        raise ValueError("baseline recipe differs from its pin")
    recipe = json.loads(raw)
    with Path(recipe["init_readout_ckpt"]).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != args.init_sha256:
            raise ValueError("baseline initializer differs from its pin")
    plan = build_plan(recipe, fleet=args.fleet.resolve(), reserve_sha=args.reserve_sha256,
                      initializer_sha=args.init_sha256, output=args.fit_root.resolve())
    print(json.dumps(plan, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
