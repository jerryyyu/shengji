"""Score the Smolgen attention-bias DEV proxy on one sealed training-side R55 reserve.

Use two completed joint fits from the same initializer. The fit recipes must
differ only in ``smolgen_dim`` (0/absent for control, positive integer for
treatment) and keep the reserved leg out of training and calibration.

Evaluates both legs of the predeclared DEV bar:
1. Leaf-value log loss relative reduction >= 1% with one-sided 80% deal-cluster
   bootstrap lower bound > 0 (all five heads are reported descriptively).
2. Paired NumPy serving inference p95 ratio <= 1.05 on matched decision roots
   at the same batch size (ABBA alternating repeats).
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import json
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns
from typing import Any

import numpy as np
import torch

from shengji.ai import belief_numpy as bn
from shengji.ai import unified_readout_numpy as rn
from shengji.train import belief_seq as bs
from shengji.train import unified_readout as ur
from shengji.train import unified_seq as us

if __package__:
    from . import heldout_loss as held
    from . import r55_fit_inputs
    from . import suit_dev_loss
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import heldout_loss as held
    import r55_fit_inputs
    import suit_dev_loss

PRIMARY_HEAD = "value"
BOOTSTRAP_DRAWS = 4096
BOOTSTRAP_SEED = 175
REQUIRED_REDUCTION = 0.01
MAX_P95_RATIO = 1.05


def verify_zero_init_parity(
    control_ckpt: Path | str,
    smolgen_dim: int,
    batch: Mapping[str, np.ndarray],
    *,
    atol: float = 1e-5,
) -> dict[str, float]:
    """Attach zero-initialized Smolgen to ``control_ckpt`` and verify output parity."""
    if type(smolgen_dim) is not int or smolgen_dim < 1:
        raise ValueError("smolgen_dim must be a positive integer")
    control, saved = ur.load_checkpoint(str(control_ckpt))
    treatment = ur._attach_zero_smolgen(saved, smolgen_dim)
    control.eval()
    treatment.eval()
    tb = us.to_device(batch, torch.device("cpu"))
    with torch.no_grad():
        c_out = control(tb)
        t_out = treatment(tb)
    diffs: dict[str, float] = {}
    for key in ("belief", "q", "policy", "leaf_value", "leaf_reply"):
        diff = float((c_out[key].float() - t_out[key].float()).abs().max())
        diffs[key] = diff
        if not np.isfinite(diff) or diff > atol:
            raise ValueError(f"zero-init parity failed on {key}: max abs diff {diff} > {atol}")
    return diffs


def _bootstrap_lower(baseline_val: np.ndarray, differences: np.ndarray) -> float:
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    draws: list[float] = []
    n_deals = len(baseline_val)
    for start in range(0, BOOTSTRAP_DRAWS, 64):
        batch = min(64, BOOTSTRAP_DRAWS - start)
        rows = rng.integers(n_deals, size=(batch, n_deals))
        denom = baseline_val[rows].sum(axis=1)
        if np.any(denom <= 0.0):
            raise ValueError("insufficient deal support for paired leaf-value bootstrap")
        draws.extend((differences[rows].sum(axis=1) / denom).tolist())
    return float(np.quantile(draws, 0.20))


def _proxy(sums: np.ndarray, counts: np.ndarray) -> dict[str, Any]:
    names = tuple(held.LOSSES)
    val_col = names.index(PRIMARY_HEAD)
    baseline_val = sums[:, 0, val_col]
    baseline_total = float(baseline_val.sum())
    if np.count_nonzero(counts[:, val_col]) < 2 or baseline_total <= 0.0:
        raise ValueError("leaf value needs positive baseline loss and at least two scored deals")
    differences = baseline_val - sums[:, 1, val_col]
    reduction = float(differences.sum() / baseline_total)
    lower = _bootstrap_lower(baseline_val, differences)

    heads = {}
    for col, name in enumerate(names):
        n = int(counts[:, col].sum())
        b_tot = float(sums[:, 0, col].sum())
        c_tot = float(sums[:, 1, col].sum())
        heads[name] = {
            "baseline_loss": float(b_tot / n) if n > 0 else 0.0,
            "candidate_loss": float(c_tot / n) if n > 0 else 0.0,
            "relative_reduction": float((b_tot - c_tot) / b_tot) if b_tot > 0.0 else 0.0,
            "targets": n,
        }
    return {
        "heads": heads,
        "leaf_value_relative_reduction": reduction,
        "one_sided_80pct_lower": lower,
        "loss_threshold_met": reduction >= REQUIRED_REDUCTION and lower > 0.0,
    }


def _root_input_from_part(part: Mapping[str, Any], ri: int) -> dict[str, Any]:
    rr = int(part["row_round"][ri])
    ply = int(part["row_ply"][ri])
    X_raw = np.asarray(part["X"][ri], np.float32)
    sizes = np.asarray(part["sizes"][ri], np.float32)
    rounds = part["_rounds"]
    return {
        "tok_int": np.asarray(rounds["tok_int"][rr, :ply], np.int64),
        "tok_f": np.asarray(rounds["tok_f"][rr, :ply], np.float32),
        "tok_cards": np.asarray(rounds["tok_cards"][rr, :ply], np.float32),
        "tok_att": np.asarray(rounds["tok_att"][rr, :ply], np.float32),
        "card_feat": np.asarray(rounds["card_feat"][rr], np.float32),
        "banker": int(rounds["banker"][rr]),
        "seat": int(part["row_seat"][ri]),
        "X": np.concatenate([X_raw, sizes / 25.0], axis=0),
        "row_card": bs.row_card_planes(X_raw[None])[0],
        "M": np.asarray(part["M"][ri], bool),
    }


def _extract_root_inputs(
    parts: Sequence[Mapping[str, Any]],
    max_roots: int,
    seed: int,
    *,
    first_lead_only: bool = False,
) -> list[dict[str, Any]]:
    """Build deterministic NumPy serving root inputs from sealed extract parts."""
    if max_roots < 1:
        raise ValueError("max_roots must be positive")
    pool = [
        (pi, ri)
        for pi, part in enumerate(parts)
        for ri in range(len(part["X"]))
        if not (first_lead_only and int(part["row_ply"][ri]) != 0)
    ]
    if not pool:
        raise ValueError("no eligible decision roots found for inference timing")
    rng = np.random.default_rng(seed)
    chosen = rng.choice(len(pool), size=min(max_roots, len(pool)), replace=False)
    return [_root_input_from_part(parts[pool[idx][0]], pool[idx][1]) for idx in sorted(int(i) for i in chosen)]


def _export_temp_package(model: Any, config: Mapping[str, Any], out_path: Path) -> rn.UnifiedReadoutNumpy:  # noqa: ANN401
    sd = {k: v.detach().cpu().float().numpy() for k, v in model.state_dict().items()}
    trunk = {k[len("trunk."):]: v for k, v in sd.items() if k.startswith("trunk.")}
    heads = {k: sd[k] for k in sd if k.startswith(("q_head.", "p_head."))}
    readout = {k[len("readout."):]: v for k, v in sd.items() if k.startswith("readout.")}
    sha = rn.save_package(out_path, config, trunk, heads, readout, {"temperature": 1.0})
    return rn.load_unified_readout_numpy(out_path, sha256=sha)


def _infer_timing_batch(model: rn.UnifiedReadoutNumpy, roots: Sequence[Mapping[str, Any]], batch_size: int) -> None:
    if batch_size == 1:
        root = roots[0]
        q, g = model.card_states(root, model.trunk.encode_history(root))
        states = ((q, g),)
    else:
        queries, contexts = model.first_lead_card_states(roots)
        states = zip(queries, contexts, strict=True)
    for q, g in states:
        model.policy_from_states(q)
        model.decision_cache(q, g)


def _validate_timing_inputs(
    control_pkg: rn.UnifiedReadoutNumpy,
    treatment_pkg: rn.UnifiedReadoutNumpy,
    inputs: Sequence[Mapping[str, Any]],
    *,
    repeats: int,
    batch_size: int,
) -> None:
    if repeats < 4 or repeats % 2 != 0:
        raise ValueError("repeats must be an even integer >= 4")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    if not inputs:
        raise ValueError("inputs must be non-empty")
    if len(inputs) % batch_size:
        raise ValueError("timing roots must fill whole fixed-size batches")
    c_cfg, t_cfg = control_pkg.trunk.config, treatment_pkg.trunk.config
    if ({k: c_cfg[k] for k in bn.CONFIG_KEYS} != {k: t_cfg[k] for k in bn.CONFIG_KEYS}
            or c_cfg.get("smolgen_dim", 0) != 0
            or int(t_cfg.get("smolgen_dim", 0)) < 1):
        raise ValueError("timing requires control (smolgen_dim=0) and treatment (smolgen_dim>0) of equal base trunk")
    if batch_size > 1 and any(len(inp["tok_int"]) != 0 for inp in inputs):
        raise ValueError("batch_size > 1 timing requires first-lead roots (empty play history)")


def measure_inference_timing(
    control_pkg: rn.UnifiedReadoutNumpy,
    treatment_pkg: rn.UnifiedReadoutNumpy,
    inputs: Sequence[Mapping[str, Any]],
    *,
    repeats: int = 20,
    batch_size: int = 1,
) -> dict[str, Any]:
    """Time trunk, policy and decision-cache work per matched invocation."""
    _validate_timing_inputs(control_pkg, treatment_pkg, inputs, repeats=repeats, batch_size=batch_size)
    batches = [inputs[start:start + batch_size] for start in range(0, len(inputs), batch_size)]
    models = (control_pkg, treatment_pkg)
    for batch in batches:
        for model in models:
            _infer_timing_batch(model, batch, batch_size)

    samples = np.zeros((repeats, len(batches), 2), dtype=np.int64)
    for rep in range(repeats):
        for index, batch in enumerate(batches):
            order = (0, 1) if (rep + index) % 2 == 0 else (1, 0)
            for arm in order:
                start = perf_counter_ns()
                _infer_timing_batch(models[arm], batch, batch_size)
                samples[rep, index, arm] = perf_counter_ns() - start
    if np.any(samples <= 0):
        raise ValueError("non-positive timer sample")

    p50 = np.quantile(samples, 0.50, axis=(0, 1))
    p95 = np.quantile(samples, 0.95, axis=(0, 1))
    p95_ratio = float(p95[1] / p95[0])
    return {
        "roots": len(inputs),
        "batch_size": batch_size,
        "repeats": repeats,
        "matched_invocations": repeats * len(batches),
        "baseline_p50_ns": float(p50[0]),
        "candidate_p50_ns": float(p50[1]),
        "baseline_p95_ns": float(p95[0]),
        "candidate_p95_ns": float(p95[1]),
        "p50_ratio": float(p50[1] / p50[0]),
        "p95_ratio": p95_ratio,
        "max_p95_ratio": MAX_P95_RATIO,
        "timing_threshold_met": p95_ratio <= MAX_P95_RATIO,
    }


def _check_paired_smolgen_fits(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
    *,
    control_steps: Sequence[int],
    treatment_steps: Sequence[int],
) -> int:
    smolgen_dim = right["run"].get("smolgen_dim", 0)
    run_ok = (
        left["run"].get("smolgen_dim", 0) == 0
        and type(smolgen_dim) is int
        and smolgen_dim >= 1
        and {**left["run"], "smolgen_dim": smolgen_dim} == right["run"]
    )
    if not run_ok or left["epoch"] != right["epoch"] or list(control_steps) != list(treatment_steps):
        raise ValueError("expected paired fits differing only in smolgen_dim with equal optimizer steps")
    left_trunk, right_trunk = dict(left["config"]["trunk"]), dict(right["config"]["trunk"])
    trunk_ok = (
        left_trunk.get("smolgen_dim", 0) == 0
        and right_trunk.get("smolgen_dim") == smolgen_dim
        and {**left_trunk, "smolgen_dim": smolgen_dim} == right_trunk
    )
    if not trunk_ok or left["config"]["heads"] != right["config"]["heads"] or left["config"]["readout"] != right["config"]["readout"]:
        raise ValueError("expected paired trunk configs differing only in smolgen_dim")
    return smolgen_dim


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fleet", required=True, type=Path)
    parser.add_argument("--reserve-leg", required=True)
    parser.add_argument("--r55-inputs", required=True, type=Path)
    parser.add_argument("--r55-inputs-sha256", required=True)
    parser.add_argument("--control", required=True, type=Path, help="completed control joint fit directory")
    parser.add_argument("--treatment", required=True, type=Path, help="completed Smolgen joint fit directory")
    parser.add_argument("--fit-settings-sha256", required=True, nargs=2, metavar=("CONTROL", "TREATMENT"))
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--max-rows", required=True, type=int)
    parser.add_argument("--timing-roots", type=int, default=32)
    parser.add_argument("--timing-repeats", type=int, default=20)
    parser.add_argument("--timing-batch-size", type=int, default=1)
    return parser


def _resolve_reserve(args: argparse.Namespace, parser: argparse.ArgumentParser) -> tuple[Path, int, dict[str, Any], str]:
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
    return root, seed0, pins[args.reserve_leg], actual


def _load_reserve_parts(
    root: Path,
    seed0: int,
    pin: Mapping[str, Any],
    *,
    max_rows: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    extract, store = root / "rt4-extract", root / "store"
    index = held._SealedOutcomeIndex((), {str(store): pin["store/manifest.json"]})
    entries, coverage = held._entries([str(extract)], sealed={str(extract): pin}, index=index)
    if index.manifests[str(store)]["seed0"] != seed0:
        raise ValueError("sealed trajectory seed differs from the reserve leg")
    rows = sum(entry["rows"] for entry in entries)
    if rows > max_rows:
        raise ValueError(f"reserve has {rows} rows, above the declared cap {max_rows}")
    verified = bs._Verified()
    return [us.load_unified_part(entry, verified, index) for entry in entries], coverage


def _time_packages(
    control_pair: tuple[Any, Mapping[str, Any]],
    treatment_pair: tuple[Any, Mapping[str, Any]],
    parts: Sequence[Mapping[str, Any]],
    *,
    args: argparse.Namespace,
) -> dict[str, Any]:
    timing_inputs = _extract_root_inputs(
        parts, args.timing_roots, BOOTSTRAP_SEED, first_lead_only=args.timing_batch_size > 1,
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        c_pkg = _export_temp_package(control_pair[0], control_pair[1]["config"], Path(tmpdir) / "control.npz")
        t_pkg = _export_temp_package(treatment_pair[0], treatment_pair[1]["config"], Path(tmpdir) / "treatment.npz")
    return measure_inference_timing(
        c_pkg, t_pkg, timing_inputs, repeats=args.timing_repeats, batch_size=args.timing_batch_size,
    )


def _score_reserve_loss(
    models: Sequence[Any],
    parts: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, Any], int, str]:
    deals, sums, counts = held.clustered_losses(list(models), parts, rounds_per_batch=16)
    if len(deals) != r55_fit_inputs.LEG_DEALS:
        raise ValueError("scored deal coverage differs from the reserved leg")
    order = np.argsort(np.asarray(deals, dtype=np.uint64))
    deal_sha = r55_fit_inputs.digest("\n".join(str(deals[i]) for i in order).encode())
    return _proxy(sums[order], counts[order]), len(deals), deal_sha


def _load_and_verify_fits(
    args: argparse.Namespace,
    *,
    root: Path,
    seed0: int,
    pin: Mapping[str, Any],
) -> tuple[tuple[Any, ...], tuple[Any, ...], int]:
    control, treatment = (
        suit_dev_loss._fit(fit, settings, args.init_sha256)
        for fit, settings in zip((args.control, args.treatment), args.fit_settings_sha256, strict=True)
    )
    smolgen_dim = _check_paired_smolgen_fits(
        control[1], treatment[1], control_steps=control[2], treatment_steps=treatment[2],
    )
    for fit, result in zip((args.control, args.treatment), (control[1], treatment[1]), strict=True):
        held._check_exposure(fit, result, [root / "rt4-extract"])
    suit_dev_loss._check_store_exposure(control[1]["run"], root / "store", pin["store/manifest.json"], seed0)
    return control, treatment, smolgen_dim


def _build_report(
    args: argparse.Namespace,
    *,
    reserve: tuple[int, dict[str, Any], str],
    fits: tuple[tuple[Any, ...], tuple[Any, ...], int],
    scored: tuple[dict[str, Any], int, str, dict[str, Any]],
) -> dict[str, Any]:
    seed0, coverage, actual = reserve
    control, treatment, smolgen_dim = fits
    loss_report, n_deals, deal_sha, timing_report = scored
    return {
        "schema": "shengji-smolgen-attention-bias-dev-v2",
        "status": "DIAGNOSTIC",
        "reserve_leg": args.reserve_leg,
        "seed0": seed0,
        "deals": n_deals,
        "rows_by_extract": coverage,
        "row_cap": args.max_rows,
        "r55_inputs_sha256": actual,
        "init_sha256": args.init_sha256,
        "smolgen_dim": smolgen_dim,
        "control_sha256": control[3],
        "treatment_sha256": treatment[3],
        "fit_settings_sha256": list(args.fit_settings_sha256),
        "optimizer_steps_by_epoch": control[2],
        "selected_epoch": control[1]["epoch"],
        "deal_hashes_sha256": deal_sha,
        "bootstrap_draws": BOOTSTRAP_DRAWS,
        "bootstrap_seed": BOOTSTRAP_SEED,
        **loss_report,
        "inference_timing": timing_report,
        "proxy_threshold_met": bool(loss_report["loss_threshold_met"] and timing_report["timing_threshold_met"]),
    }


def _evaluate_reserve(
    args: argparse.Namespace,
    *,
    reserve: tuple[Path, int, Mapping[str, Any], str],
    fits: tuple[tuple[Any, ...], tuple[Any, ...], int],
) -> dict[str, Any]:
    parts, coverage = _load_reserve_parts(reserve[0], reserve[1], reserve[2], max_rows=args.max_rows)
    loss_report, n_deals, deal_sha = _score_reserve_loss((fits[0][0], fits[1][0]), parts)
    timing_report = _time_packages((fits[0][0], fits[0][1]), (fits[1][0], fits[1][1]), parts, args=args)
    return _build_report(
        args,
        reserve=(reserve[1], coverage, reserve[3]),
        fits=fits,
        scored=(loss_report, n_deals, deal_sha, timing_report),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    reserve = _resolve_reserve(args, parser)
    torch.set_num_threads(1)
    fits = _load_and_verify_fits(args, root=reserve[0], seed0=reserve[1], pin=reserve[2])
    report = _evaluate_reserve(args, reserve=reserve, fits=fits)
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
