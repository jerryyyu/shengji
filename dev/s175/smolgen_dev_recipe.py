"""Render the two same-initializer Smolgen DEV commands without starting a fit."""

import argparse
import hashlib
import json
import re
from pathlib import Path
import sys
from typing import Any

from shengji.train import unified_readout as ur
from shengji.train import unified_seq as us

from dev.s175 import matched_recipe, post_fit, r55_fit_inputs, suit_dev_loss

TRAIN_ROWS = 24_000_000
SMOLGEN_DIM = 16
MAX_SECONDS = 14_400
RESERVE_LEG = "codex-r55-tranche4-leg10-v1"


def prepare_settings(
    recipe: dict[str, Any], *, fleet: Path, reserve_sha: str, initializer_sha: str,
) -> tuple[dict[str, Any], int]:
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

    return match, seed0


def pin_selected_outcomes(match: dict[str, Any], inventory: dict[str, Any]) -> dict[str, int]:
    """Use the exact selected stores so archived raw trajectories are unnecessary."""
    windows = match["exclude_seed_window"]
    train = us._pick_entries(us.entries_for(match["data"], "train", exclude_seed_windows=windows),
                             match["max_train_rows"], match["seed"])
    calib = us.calibration_entries(match["calib_data"], max_rows=match["calib_rows"],
                                   seed=match["seed"], exclude_seed_windows=windows)
    if not train or not calib:
        raise ValueError("empty fit or calibration selection")
    index = us.OutcomeIndex(us.parse_store_map(match["store_map"]))
    stores = sorted({index.resolve(store, entry["dir"]) for entry in (*train, *calib) for store in entry["stores"]})
    pins = {}
    for store in stores:
        canonical = str(Path(store).resolve(strict=True))
        digest = inventory.get(canonical, {}).get("sha256")
        if store in inventory and inventory[store].get("sha256") != digest:
            raise ValueError(f"outcome alias disagrees with the canonical input pin: {store}")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"outcome store is missing an exact input pin: {store}")
        pins[store] = digest
    pinned = us.OutcomeIndex(pinned_manifests=pins)
    for store in pins:
        manifest = pinned._store(store)
        first = manifest["by_name"][manifest["names"][0]]
        if not (Path(store) / first["sidecar"]).is_file():
            raise ValueError(f"outcome sidecar is missing: {store}")
    match["outcome_manifest_pin"] = [f"{store}={digest}" for store, digest in pins.items()]
    return {"train_rows_before_seed_filter": sum(entry["rows"] for entry in train),
            "train_chunks": len(train), "calib_rows_before_seed_filter": sum(entry["rows"] for entry in calib),
            "calib_chunks": len(calib), "outcome_stores": len(pins)}


def paired_commands(match: dict[str, Any], output: Path) -> tuple[dict[str, list[str]], dict[str, str]]:
    initializer = match["init_readout_ckpt"]
    if not initializer or any(match.get(key) for key in ("init", "init_ckpt", "scratch_arch", "declare", "smolgen_dim")):
        raise ValueError("expected a single baseline readout initializer and no declaration task")
    args_init = ["--init-readout-ckpt", initializer, "--init-sha256", match["init_sha256"]]
    commands, identities = {}, {}
    for arm in ("control", "treatment"):
        args = matched_recipe.joint_args(match, args_init, output / arm, match.get("device", "cpu"), boundary=None, pause=False)
        args[args.index("--max-seconds") + 1] = str(MAX_SECONDS)
        args.extend(["--max-train-rows", str(TRAIN_ROWS), "--microbatch-rounds", str(match["microbatch_rounds"])])
        for pin in match.get("outcome_manifest_pin", ()):
            args.extend(["--outcome-manifest-pin", pin])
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
    parser.add_argument("--outcome-inventory", required=True, type=Path)
    parser.add_argument("--outcome-inventory-sha256", required=True)
    args = parser.parse_args()
    raw = args.recipe.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.recipe_sha256:
        raise ValueError("baseline recipe differs from its pin")
    recipe = json.loads(raw)
    with Path(recipe["init_readout_ckpt"]).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != args.init_sha256:
            raise ValueError("baseline initializer differs from its pin")
    inventory = args.outcome_inventory.read_bytes()
    if hashlib.sha256(inventory).hexdigest() != args.outcome_inventory_sha256:
        raise ValueError("outcome manifest inventory differs from its pin")
    match, seed0 = prepare_settings(recipe, fleet=args.fleet.resolve(), reserve_sha=args.reserve_sha256,
                                    initializer_sha=args.init_sha256)
    selection = pin_selected_outcomes(match, json.loads(inventory)["stores"])
    commands, identities = paired_commands(match, args.fit_root.resolve())
    plan = {"argv": commands, "fit_settings_sha256": identities, "initializer_sha256": args.init_sha256,
            "outcome_inventory_sha256": args.outcome_inventory_sha256, "selection": selection,
            "reserve_leg": RESERVE_LEG, "reserve_manifest_sha256": args.reserve_sha256, "reserve_seed0": seed0,
            "max_train_rows": TRAIN_ROWS, "smolgen_dim": SMOLGEN_DIM}
    print(json.dumps(plan, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
