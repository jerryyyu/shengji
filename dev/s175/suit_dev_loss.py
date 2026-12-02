"""Score the suit-augmentation DEV proxy on one sealed training-side R55 reserve.

Use two completed joint fits from the same initializer. The fit recipes must
differ only in the augmentation flag and keep the reserved leg out of training
and calibration. Pin the reserve from the existing R55 input inventory and set
a row cap before scoring. The production holdout legs are reserved for RT5.
Use the actual fit and calibration extract paths on the scoring host. The
result is diagnostic pending lineage and deal-exposure clearance. Scope the
fit to one uninterrupted run per arm so the trainer logs count all updates.
"""
import argparse
import json
from pathlib import Path
import re
import sys

import numpy as np
import torch

from shengji.train import belief_seq as bs
from shengji.train import unified_seq as us

if __package__:
    from . import heldout_loss as held
    from . import post_fit, r55_fit_inputs
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import heldout_loss as held
    import post_fit
    import r55_fit_inputs

HEADS = ("policy", "reply")
BOOTSTRAP_DRAWS = 4096
BOOTSTRAP_SEED = 175
REQUIRED_REDUCTION = .01


def _fit(fit, settings_pin, init_pin):
    checkpoint, recipe, digest = post_fit.fit_inputs(fit.resolve(strict=True), settings_pin, init_pin)
    status = (checkpoint.parent / "status.log").read_text().splitlines()
    epochs = [re.fullmatch(r"\S+ EPOCH (\d+) train .+ steps=(\d+) \([^)]*\)", line)
              for line in status if " EPOCH " in line]
    model, saved = held._load_pinned_checkpoint(checkpoint, digest, "joint checkpoint differs from the fit terminal")
    selected = saved.get("epoch")
    if (any(" RESUME " in line for line in status) or not epochs or len(epochs) != recipe["epochs"]
            or any(match is None or int(match[1]) != index or int(match[2]) <= 0
                   for index, match in enumerate(epochs, 1))
            or type(selected) is not int or not 1 <= selected <= len(epochs)):
        raise ValueError(f"{fit}: expected a fresh, completed fit with a measured optimizer update count")
    return model, saved, [int(match[2]) for match in epochs], digest


def _check_store_exposure(recipe, reserve_path, reserve_sha, seed0):
    """Catch the same store copied, mapped or extracted under a distinct path."""
    index = us.OutcomeIndex(us.parse_store_map(recipe["store_map"]))
    seen = set()
    for directory in set(recipe["data"] + recipe["calib_data"]):
        manifest, _ = r55_fit_inputs._read(Path(directory) / "manifest.json")
        if not manifest["stores"]:
            raise ValueError(f"{directory}: no fit outcome stores")
        for recorded in manifest["stores"]:
            store = Path(index.resolve(recorded, directory)).resolve(strict=True)
            if store in seen:
                continue
            seen.add(store)
            source, digest = r55_fit_inputs._read(store / "manifest.json")
            start, clusters = source["seed0"], source["clusters"]
            if type(start) is not int or type(clusters) is not int or start < 0 or clusters < 1:
                raise ValueError(f"{store}: invalid trajectory seed span")
            if (store == reserve_path or digest == reserve_sha
                    or (start < seed0 + r55_fit_inputs.LEG_DEALS and seed0 < start + clusters)):
                raise ValueError(f"{directory}: fit or calibration store overlaps the reserved leg")


def _proxy(sums, counts):
    names = tuple(held.LOSSES)
    columns = [names.index(head) for head in HEADS]
    baseline, candidate = sums[:, :, columns].transpose(1, 0, 2)
    counts = counts[:, columns]
    baseline_totals = baseline.sum(axis=0)
    if np.any(np.count_nonzero(counts, axis=0) < 2) or np.any(baseline_totals <= 0):
        raise ValueError("policy and reply each need positive baseline loss and two scored deals")
    differences = baseline - candidate
    relative = differences.sum(axis=0) / baseline_totals
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    draws = []
    for start in range(0, BOOTSTRAP_DRAWS, 64):
        batch = min(64, BOOTSTRAP_DRAWS - start)
        rows = rng.integers(len(counts), size=(batch, len(counts)))
        denom = baseline[rows].sum(axis=1)
        if np.any(denom <= 0):
            raise ValueError("insufficient deal support for a paired policy/reply bootstrap")
        draws.extend(np.mean(differences[rows].sum(axis=1) / denom, axis=1))
    lower = float(np.quantile(draws, .20))
    average = float(relative.mean())
    return dict(
        heads={name: dict(baseline_loss=float(baseline_totals[i] / counts[:, i].sum()),
                          candidate_loss=float(candidate[:, i].sum() / counts[:, i].sum()),
                          relative_reduction=float(relative[i]), targets=int(counts[:, i].sum()))
               for i, name in enumerate(HEADS)},
        mean_relative_reduction=average,
        one_sided_80pct_lower=lower,
        proxy_threshold_met=average >= REQUIRED_REDUCTION and bool(np.all(relative >= 0)) and lower > 0,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fleet", required=True, type=Path)
    parser.add_argument("--reserve-leg", required=True)
    parser.add_argument("--r55-inputs", required=True, type=Path)
    parser.add_argument("--r55-inputs-sha256", required=True)
    parser.add_argument("--control", required=True, type=Path, help="completed joint fit directory")
    parser.add_argument("--treatment", required=True, type=Path, help="completed suit-augmented joint fit directory")
    parser.add_argument("--fit-settings-sha256", required=True, nargs=2, metavar=("CONTROL", "TREATMENT"))
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--max-rows", required=True, type=int)
    args = parser.parse_args(argv)
    if args.max_rows < 1:
        parser.error("--max-rows must be positive")

    legs = {root.name: (root, seed, heldout) for root, _, seed, heldout in r55_fit_inputs.legs(args.fleet.resolve())}
    if args.reserve_leg not in legs or legs[args.reserve_leg][2]:
        parser.error("--reserve-leg must name a training-side R55 leg")
    root, seed0, _ = legs[args.reserve_leg]
    if root != root.resolve(strict=True):
        raise ValueError("reserve leg path must be canonical")
    pins, actual = r55_fit_inputs._read(args.r55_inputs)
    if actual != args.r55_inputs_sha256:
        raise ValueError("R55 input pin differs from the frozen inventory")
    pin = pins[args.reserve_leg]

    torch.set_num_threads(1)
    fits = (args.control, args.treatment)
    control, treatment = [_fit(fit, settings, args.init_sha256)
                          for fit, settings in zip(fits, args.fit_settings_sha256, strict=True)]
    control_model, left, control_steps, control_sha = control
    treatment_model, right, treatment_steps, treatment_sha = treatment
    if (left["run"].get("suit_aug", False) is not False or right["run"].get("suit_aug") is not True
            or {**left["run"], "suit_aug": True} != right["run"]
            or left["config"] != right["config"] or left["epoch"] != right["epoch"]
            or control_steps != treatment_steps):
        raise ValueError("expected paired fits differing only in suit augmentation")
    extract, store = root / "rt4-extract", root / "store"
    for fit, result in zip(fits, (left, right), strict=True):
        held._check_exposure(fit, result, [extract])
    _check_store_exposure(left["run"], store, pin["store/manifest.json"], seed0)

    index = held._SealedOutcomeIndex((), {str(store): pin["store/manifest.json"]})
    entries, coverage = held._entries([str(extract)], sealed={str(extract): pin}, index=index)
    if index.manifests[str(store)]["seed0"] != seed0:
        raise ValueError("sealed trajectory seed differs from the reserve leg")
    rows = sum(entry["rows"] for entry in entries)
    if rows > args.max_rows:
        raise ValueError(f"reserve has {rows} rows, above the declared cap {args.max_rows}")
    verified = bs._Verified()
    parts = (us.load_unified_part(entry, verified, index) for entry in entries)
    deals, sums, counts = held.clustered_losses([control_model, treatment_model], parts, rounds_per_batch=16)
    if len(deals) != r55_fit_inputs.LEG_DEALS:
        raise ValueError("scored deal coverage differs from the reserved leg")
    order = np.argsort(np.asarray(deals, dtype=np.uint64))
    result = dict(schema="shengji-suit-augmentation-dev-v1", status="DIAGNOSTIC",
                  reserve_leg=args.reserve_leg, seed0=seed0, deals=len(deals), rows_by_extract=coverage,
                  row_cap=args.max_rows, r55_inputs_sha256=actual, init_sha256=args.init_sha256,
                  control_sha256=control_sha, treatment_sha256=treatment_sha,
                  fit_settings_sha256=args.fit_settings_sha256, optimizer_steps_by_epoch=control_steps,
                  selected_epoch=left["epoch"],
                  deal_hashes_sha256=r55_fit_inputs.digest("\n".join(str(deals[i]) for i in order).encode()),
                  bootstrap_draws=BOOTSTRAP_DRAWS, bootstrap_seed=BOOTSTRAP_SEED,
                  **_proxy(sums[order], counts[order]))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
