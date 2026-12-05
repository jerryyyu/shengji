"""Compare declare-on and declare-off RT6 play on one sealed fixed holdout."""

import argparse
import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import torch

from shengji.luna.atomic_io import publish_exclusive_bytes
from shengji.train import belief_seq as bs, unified_readout as ur, unified_seq as us
from shengji.train.r55_declare_labels import pinned_json
from shengji.train.rt6_declare_labels import open_leg
from shengji.train.seed_clearance import STORE_DEAL_RECIPE_PREFIX

if __package__:
    from . import heldout_loss as held, post_fit, r55_fit_inputs as inputs
else:
    import heldout_loss as held
    import post_fit
    import r55_fit_inputs as inputs


BOOTSTRAP_DRAWS = 4096
BOOTSTRAP_SEED = 175
NOISE_SCHEMA = "shengji-rt6-control-seed-repeat-v1"


def _fit(root, settings, init):
    path, recipe, digest = post_fit.fit_inputs(Path(root), settings, init)
    model, saved = held._load_pinned_checkpoint(path, digest, "checkpoint differs from its fit terminal")
    return model, saved, recipe, digest


def _play_config(saved):
    config = dict(saved["config"])
    heads = dict(config.pop("heads", {}))
    heads.pop("declare_width", None)
    return dict(config, heads=heads) if heads else config


def _span(store):
    start = store["seed0"]
    count = store.get("clusters", len(store.get("shards", [])))
    recipe = str((store.get("seeds") or {}).get("deal") or "")
    if (type(start) is not int or start < 0 or type(count) is not int or count < 1
            or not recipe.startswith(STORE_DEAL_RECIPE_PREFIX)):
        raise ValueError("expected an exact seeded trajectory span for the play comparison")
    return start, start + count


def _check_exposure(recipe, declare, spans, guard):
    def forbid(start, stop):
        if any(start < hi and lo < stop for lo, hi in spans):
            raise ValueError("fixed play holdout overlaps training, calibration or declaration labels")

    index = us.OutcomeIndex(us.parse_store_map(recipe["store_map"]))
    seen = set()
    for root in dict.fromkeys([*recipe["data"], *recipe["calib_data"]]):
        guard()
        manifest, _ = inputs._read(Path(root) / "manifest.json")
        if not manifest["stores"]:
            raise ValueError("empty fit extract source list")
        for source in manifest["stores"]:
            store = Path(index.resolve(source, root)).resolve(strict=True)
            if store not in seen:
                guard()
                seen.add(store)
                outcome, _ = inputs._read(store / "manifest.json")
                forbid(*_span(outcome))
    if declare is None:
        return
    for store, terminal, digest in declare["legs"]:
        leg = open_leg(store, terminal, digest, model_sha=declare["model_sha"], before_read=guard)
        start = leg.manifest["seed0"]
        forbid(start, start + len(leg.keys))
    if declare.get("r55_prefix"):
        guard()
        _, checkpoint, digest, *_ = declare["r55_prefix"]
        for leg in pinned_json(Path(checkpoint), digest)["legs"]:
            forbid(leg["start"], leg["stop"])


def _check_seed_repeat(control, repeat):
    if ("declare" in control or "declare" in repeat
            or type(control.get("seed")) is not int or type(repeat.get("seed")) is not int
            or control["seed"] == repeat["seed"] or dict(control, seed=repeat["seed"]) != repeat):
        raise ValueError("expected play-only fit recipes differing only in their seed")

    def selections(recipe):
        train = ur._training_entries(SimpleNamespace(**recipe))
        calib = us.calibration_entries(
            recipe["calib_data"], max_rows=recipe["calib_rows"], seed=recipe["seed"],
            exclude_seed_windows=recipe["exclude_seed_window"],
        )
        return [sorted(entry["path"] for entry in split) for split in (train, calib)]

    if selections(control) != selections(repeat):
        raise ValueError("control seed repeat changed selected training or calibration chunks")


def _noise_margin(delta, lo, hi):
    return max(2 * abs(delta), (hi - lo) / 2)


def _noise_margins(games, sums, counts, losses):
    """Resample same-deal loss totals and target counts together."""
    order = sorted(range(len(games)), key=games.__getitem__)
    delta = (sums[:, 1] - sums[:, 0])[order]
    counts = counts[order]
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    draws = np.empty((BOOTSTRAP_DRAWS, len(held.LOSSES)))
    for start in range(0, len(draws), 64):
        batch = draws[start:start + 64]
        selected = rng.integers(len(games), size=(len(batch), len(games)))
        denominator = counts[selected].sum(axis=1)
        if np.any(denominator <= 0):
            raise ValueError("control seed repeat lacks deal support for a paired bootstrap")
        batch[:] = delta[selected].sum(axis=1) / denominator
    lo, hi = np.quantile(draws, [0.025, 0.975], axis=0)
    return {
        head: {
            "bootstrap_ci95": [float(lo[i]), float(hi[i])],
            "max_loss_increase": _noise_margin(losses[head]["delta"], float(lo[i]), float(hi[i])),
        }
        for i, head in enumerate(held.LOSSES)
    }


def _holdout_pins(holdout):
    return {
        str(Path(directory) / "rt4-extract"): {
            "rt4-extract/manifest.json": labels, "rt4-extract/hist/manifest.json": history,
            "store/manifest.json": outcome,
        }
        for directory, labels, history, outcome in holdout
    }


def _frozen_noise_bounds(args, control_sha, seed):
    path, digest = args.noise_report
    report = pinned_json(Path(path), digest)
    expected = dict(schema=NOISE_SCHEMA, status="DIAGNOSTIC", init_sha256=args.init_sha256,
                    control_sha256=control_sha, control_seed=seed, holdout_pins=_holdout_pins(args.holdout),
                    optimizer_updates_per_epoch=args.expected_epoch_updates,
                    bootstrap_seed=BOOTSTRAP_SEED, bootstrap_draws=BOOTSTRAP_DRAWS)
    if not isinstance(report, dict) or any(report.get(key) != value for key, value in expected.items()):
        raise ValueError("seed-repeat report differs from the frozen control or holdout")
    margins, losses = report.get("margins"), report.get("losses")
    if (not isinstance(margins, dict) or margins.keys() != held.LOSSES.keys()
            or not isinstance(losses, dict) or losses.keys() != held.LOSSES.keys()):
        raise ValueError("seed-repeat report must contain every play-loss bound")

    bounds = {}
    for head, margin in margins.items():
        try:
            lo, hi = margin["bootstrap_ci95"]
            delta = losses[head]["delta"]
            bound = margin["max_loss_increase"]
            if (not all(type(value) in (int, float) and math.isfinite(value) for value in (lo, hi, delta, bound))
                    or lo > hi or bound != _noise_margin(delta, lo, hi)):
                raise ValueError("invalid interval or bound")
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{head}: invalid seed-repeat bound") from exc
        bounds[head] = bound
    return bounds

def measure(args, guard):
    repeat = args.control_repeat is not None
    comparison_fit = args.control_repeat if repeat else args.joint
    guard()
    control, control_saved, control_run, control_sha = _fit(*args.control, args.init_sha256)
    bounds = args.max_loss_increase
    if args.noise_report is not None:
        guard()
        bounds = _frozen_noise_bounds(args, control_sha, control_run["seed"])
    guard()
    candidate, candidate_saved, candidate_run, candidate_sha = _fit(*comparison_fit, args.init_sha256)
    declare = candidate_run.get("declare")
    if repeat:
        _check_seed_repeat(control_run, candidate_run)
    elif (not isinstance(declare, dict) or not declare.get("play_holdout_checked")
          or {k: v for k, v in candidate_run.items() if k != "declare"} != control_run):
        raise ValueError("expected matched fit recipes differing only in declaration training")
    if _play_config(candidate_saved) != _play_config(control_saved) or candidate_sha == control_sha:
        raise ValueError("expected distinct fit checkpoints with the same play model configuration")
    if control_run.get("expected_epoch_updates") != args.expected_epoch_updates:
        raise ValueError("completed fits differ from the predeclared optimizer update schedule")
    selected = (control_saved["epoch"], candidate_saved["epoch"])
    if any(type(epoch) is not int or not 1 <= epoch <= len(args.expected_epoch_updates) for epoch in selected):
        raise ValueError("selected epoch is outside the predeclared optimizer update schedule")

    sealed = _holdout_pins(args.holdout)
    stores, spans = {}, []
    for directory, _, _, outcome in args.holdout:
        guard()
        root = Path(directory)
        if root != root.resolve(strict=True):
            raise ValueError("expected a canonical fixed play holdout path")
        store = str(root / "store")
        manifest, actual = inputs._read(Path(store) / "manifest.json")
        if actual != outcome:
            raise ValueError("fixed play holdout trajectory manifest differs from its seal")
        lo, hi = _span(manifest)
        if any(lo < end and start < hi for start, end in spans):
            raise ValueError("fixed play holdout spans overlap")
        spans.append((lo, hi))
        stores[store] = outcome
    for fit, saved in ((args.control[0], control_saved), (comparison_fit[0], candidate_saved)):
        held._check_exposure(fit, saved, list(map(Path, sealed)))
    _check_exposure(control_run, declare, spans, guard)
    index = held._SealedOutcomeIndex((), stores, sidecar_only=True)
    entries, coverage = held._entries(list(sealed), sealed=sealed, index=index)
    if sum(entry["rows"] for entry in entries) > args.max_rows:
        raise ValueError("fixed play holdout exceeds its row cap")
    verified = bs._Verified()

    def parts():
        for entry in entries:
            guard()
            yield us.load_unified_part(entry, verified, index)

    games, sums, counts = held.clustered_losses([control, candidate], parts(), rounds_per_batch=16)
    if len(games) != sum(hi - lo for lo, hi in spans):
        raise ValueError("fixed play holdout deal coverage differs from its reservation")
    losses = held._comparison(sums, counts, ["candidate"])["candidate"]
    if repeat:
        return dict(schema=NOISE_SCHEMA, status="DIAGNOSTIC",
                    optimizer_updates_per_epoch=args.expected_epoch_updates, init_sha256=args.init_sha256,
                    control_sha256=control_sha, repeat_sha256=candidate_sha,
                    control_seed=control_run["seed"], repeat_seed=candidate_run["seed"],
                    control_selected_epoch=selected[0], repeat_selected_epoch=selected[1],
                    holdout_pins=sealed, rows_by_extract=coverage, deals=len(games), losses=losses,
                    bootstrap_seed=BOOTSTRAP_SEED, bootstrap_draws=BOOTSTRAP_DRAWS,
                    margins=_noise_margins(games, sums, counts, losses))
    result = dict(schema="shengji-rt6-declare-play-control-v1", status="DIAGNOSTIC",
                optimizer_updates_per_epoch=args.expected_epoch_updates,
                init_sha256=args.init_sha256, control_sha256=control_sha, joint_sha256=candidate_sha,
                control_selected_epoch=control_saved["epoch"], joint_selected_epoch=candidate_saved["epoch"],
                control_selected_updates=sum(args.expected_epoch_updates[:selected[0]]),
                joint_selected_updates=sum(args.expected_epoch_updates[:selected[1]]),
                holdout_pins=sealed, rows_by_extract=coverage, deals=len(games),
                losses=losses)
    if bounds is not None:
        by_head = {head: losses[head]["delta_ci95"][1] <= bound for head, bound in bounds.items()}
        result["play_loss_gate"] = {
            "status": "PASS" if all(by_head.values()) else "FAIL",
            "max_loss_increase": bounds,
            "passed_by_head": by_head,
        }
        if args.noise_report is not None:
            result["play_loss_gate"]["noise_report_sha256"] = args.noise_report[1]
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", nargs=2, metavar=("FIT", "SETTINGS_SHA256"), required=True)
    comparison = parser.add_mutually_exclusive_group(required=True)
    for name in ("joint", "control-repeat"):
        comparison.add_argument("--" + name, nargs=2, metavar=("FIT", "SETTINGS_SHA256"))
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--expected-epoch-updates", type=int, nargs="+", required=True)
    parser.add_argument("--holdout", nargs=4, action="append", required=True,
                        metavar=("LEG", "EXTRACT_SHA256", "HISTORY_SHA256", "STORE_SHA256"))
    bound_flags = parser.add_mutually_exclusive_group()
    bound_flags.add_argument("--noise-report", nargs=2, metavar=("REPORT", "SHA256"),
                             help="Use the frozen control seed-repeat bounds for the joint comparison")
    bound_flags.add_argument("--max-loss-increase", nargs=2, action="append",
                             metavar=("HEAD", "BOUND"),
                             help="Require each head's paired 95%% CI upper endpoint to be at most its bound")
    parser.add_argument("--max-rows", type=int, required=True)
    parser.add_argument("--hold", type=Path, action="append", required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.max_rows < 1:
        parser.error("--max-rows must be positive")
    if min(args.expected_epoch_updates) < 1:
        parser.error("--expected-epoch-updates must be positive")
    if args.control_repeat is not None and (args.max_loss_increase is not None or args.noise_report is not None):
        parser.error("play-loss bounds apply to the joint comparison only")
    if args.max_loss_increase is not None:
        try:
            bounds = {head: float(bound) for head, bound in args.max_loss_increase}
        except ValueError:
            parser.error("play-loss bounds must be finite nonnegative numbers")
        if (bounds.keys() != held.LOSSES.keys() or len(args.max_loss_increase) != len(bounds)
                or not all(math.isfinite(bound) and bound >= 0 for bound in bounds.values())):
            parser.error("supply one finite nonnegative play-loss bound for each head")
        args.max_loss_increase = bounds
    if args.report.exists() or args.report.is_symlink():
        parser.error("fixed play control report already exists")

    def guard():
        if any(path.exists() or path.is_symlink() for path in args.hold):
            raise ValueError("HOLD on fixed play control")

    torch.set_num_threads(1)
    result = measure(args, guard)
    guard()
    publish_exclusive_bytes(args.report, (json.dumps(result, allow_nan=False) + "\n").encode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
