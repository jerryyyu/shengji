"""Wire pinned S190 selections to the existing paired serving-leaf timer."""

import argparse
from contextlib import redirect_stdout
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def _package(source, selected_sha, directory, name, temperature, ur, selected_readout):
    # The exporter reopens its input. Give it a verified copy in the scratch
    # directory so its metadata and weights come from the same checkpoint.
    checkpoint = directory / f"{name}.pt"
    checkpoint.write_bytes(selected_readout._checkpoint_bytes(source, selected_sha))
    package = directory / f"{name}.npz"
    with redirect_stdout(io.StringIO()) as stdout:
        if ur.main(["export", "--ckpt", str(checkpoint), "--out", str(package),
                    "--temperature", str(temperature)]):
            raise ValueError(f"{name}: could not export the selected checkpoint")
    digest = json.loads(stdout.getvalue())["sha256"]
    return package, digest


def _check_leaf_parity(model, package, digest, selected_sha, rows):
    """Check the projected leaf heads on the nonterminal decisions used by the timer."""
    import numpy as np
    import torch

    from shengji.ai import unified_readout_numpy as rn
    from sz2_export_parity import TOLERANCE

    exported = rn.load_unified_readout_numpy(package, digest)
    if exported.metadata.get("source_checkpoint_sha256") != selected_sha:
        raise ValueError("leaf parity package differs from the selected checkpoint")
    cards, context = zip(*(projected for projected, _, _ in rows))
    planes = np.stack([planes for _, planes, _ in rows])
    scalars = np.stack([scalars for _, _, scalars in rows])
    with torch.no_grad():
        value, reply = model.readout.body(
            torch.from_numpy(np.stack(cards)), torch.from_numpy(np.stack(context)),
            torch.from_numpy(planes.reshape(-1, rn.N_PLANES, rn.N_CARDS).astype(np.float32)),
            torch.from_numpy(scalars),
        )
        expected = {"value_probs": value.double().softmax(-1).numpy(), "reply_logits": reply.numpy()}
    fused = [exported.fused_stem(projected) for projected, _, _ in rows]
    actual = {
        "value_probs": np.concatenate([
            exported.leaf_value_probs_fused(stem, plane[None], scalar[None])
            for stem, plane, scalar in zip(fused, planes, scalars)
        ]),
        "reply_logits": np.concatenate([
            exported.leaf_reply_logits_fused(stem, plane[None], scalar[None])
            for stem, plane, scalar in zip(fused, planes, scalars)
        ]),
    }
    worst = {}
    for head, target in expected.items():
        observed = actual[head]
        if observed.shape != target.shape or not observed.size:
            raise ValueError(f"leaf parity shape mismatch or empty outputs for {head}")
        error = np.abs(observed - target)
        if not np.isfinite(error).all() or (delta := float(error.max())) >= TOLERANCE:
            raise ValueError(f"leaf parity exceeds tolerance for {head}")
        worst[head] = delta
    return {"parity": "OK", "package": digest, "rows": len(rows), "max_abs_diff": worst,
            "tolerance": TOLERANCE, "scope": "timed nonterminal trick-end projections"}


def _run(args):
    import torch

    from dev.s175.leaf_timing import _cache_rows
    from dev.s190 import selected_readout
    from shengji.train import unified_readout as ur

    fit_root, scratch = (path.resolve(strict=True) for path in (args.fit, args.scratch))
    post_fit = selected_readout.post_fit
    if fit_root.name not in ("A", "B") or not scratch.is_dir() or post_fit.overlapping_directories(fit_root.parent, scratch):
        raise ValueError("expected an RT5 A or B fit and separate S190 scratch root")
    if args.scratch.is_symlink() or args.fit.is_symlink():
        raise ValueError("expected local fit and scratch roots")
    cache = fit_root / "cache"
    marker = cache / ur.CACHE_ENCODE
    if cache.is_symlink() or marker.is_symlink() or not marker.is_file():
        raise ValueError("expected a local cache producer binding")
    placement = json.loads(marker.read_text()).get("placement")
    ur.check_cache_placement(cache, placement)
    if placement and post_fit.overlapping_directories(Path(placement["external"]).parent, scratch):
        raise ValueError("S190 scratch overlaps the external RT5 cache")

    fit, recipe, fit_sha = post_fit.fit_inputs(fit_root, args.fit_settings_sha256, args.init_sha256)
    if fit_sha != args.fit_sha256:
        raise ValueError("fit differs from its reserved checkpoint")
    if any(post_fit.overlapping_directories(Path(source).resolve(), scratch)
           for source in (*recipe["data"], *recipe["calib_data"])):
        raise ValueError("S190 scratch overlaps a fit or calibration input")
    fit_meta = torch.load(fit, weights_only=True, map_location="meta", mmap=True)
    width = fit_meta["config"]["readout"]["width"]

    selected = {"baseline": args.baseline_sha256, args.variant: args.candidate_sha256}
    arms = {**selected_readout.VARIANTS, **selected_readout.COMBO_VARIANTS}
    models, identities, epochs = {}, {}, {}
    for arm, digest in selected.items():
        directory = scratch / arm
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError(f"{directory}: expected a local polish directory")
        wide, end_only = arms[arm]
        models[arm], _, identities[arm], epochs[arm] = selected_readout._selected(
            directory, fit, recipe, fit_sha, width, digest, wide=wide, end_only=end_only,
        )
    if identities["baseline"] != identities[args.variant]:
        raise ValueError("S190 arms disagree on the shared cache or matched polish settings")

    shard_path, shard_sha = args.cache_shard
    shard = Path(shard_path)
    if (shard.is_symlink() or not shard.is_file()
            or not re.fullmatch(r"(?:train|calib)-\d{4,}\.npz", shard.name)
            or ur.cache_shard_path(cache, placement, shard.name) != shard.resolve()):
        raise ValueError("timed shard is outside the matched RT5 cache")
    stat = shard.stat()
    file_identity = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    if identities["baseline"][1]["files"].get(shard.name) != file_identity:
        raise ValueError("timed shard differs from the polish input inventory")

    arch = models["baseline"].config["readout"]
    rows = _cache_rows(shard, shard_sha, args.frames, dp=arch["dp"], dc=arch["dc"])
    parity = {}
    with tempfile.TemporaryDirectory(prefix="leaf-timing-", dir=scratch) as directory:
        packages = {}
        for arm, digest in selected.items():
            package, package_sha = _package(scratch / arm / "selected.pt", digest, Path(directory),
                                            arm, args.temperature, ur, selected_readout)
            parity[arm] = _check_leaf_parity(models[arm], package, package_sha, digest, rows)
            packages[arm] = package, package_sha
        baseline, candidate = packages["baseline"], packages[args.variant]
        # Selection and export import NumPy. Start the timer in a fresh process
        # so its normal CLI controls BLAS threads before NumPy initializes.
        command = [
            sys.executable, "-m", "dev.s175.leaf_timing",
            "--baseline", str(baseline[0]), baseline[1],
            "--candidate", str(candidate[0]), candidate[1],
            "--cache-shard", str(shard.resolve()), shard_sha,
            "--frames", str(args.frames), "--repeats", str(args.repeats),
            "--threads", str(args.threads), "--max-load5", str(args.max_load5),
        ]
        for size in args.batch_size:
            command.extend(("--batch-size", str(size)))
        result = subprocess.run(command, cwd=Path(__file__).resolve().parents[2],
                                capture_output=True, text=True)
        if result.returncode:
            raise ValueError(result.stderr.strip() or "serving leaf timer failed")
        report = json.loads(result.stdout)
    return dict(report, fit_sha256=fit_sha, candidate_variant=args.variant, leaf_parity=parity,
                selected_sha256=selected, selected_epochs=epochs, temperature=args.temperature)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit", "--fit-b", type=Path, required=True)
    parser.add_argument("--fit-sha256", required=True)
    parser.add_argument("--fit-settings-sha256", required=True)
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--variant", choices=("wide", "end-only", "combo"), required=True)
    parser.add_argument("--baseline-sha256", required=True)
    parser.add_argument("--candidate-sha256", required=True)
    parser.add_argument("--cache-shard", nargs=2, required=True, metavar=("NPZ", "SHA256"))
    parser.add_argument("--temperature", type=float, required=True)
    parser.add_argument("--batch-size", action="append", type=int, required=True)
    parser.add_argument("--frames", type=int, default=12)
    parser.add_argument("--repeats", type=int, default=100)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--max-load5", type=float, required=True)
    args = parser.parse_args(argv)
    pins = (args.fit_sha256, args.fit_settings_sha256, args.init_sha256, args.baseline_sha256,
            args.candidate_sha256, args.cache_shard[1])
    if any(not re.fullmatch(r"[0-9a-f]{64}", pin) for pin in pins):
        parser.error("each input requires a lowercase SHA-256 pin")
    if not math.isfinite(args.temperature) or args.temperature <= 0:
        parser.error("temperature must be finite and positive")
    if args.frames < 1:
        parser.error("frames must be positive")
    try:
        print(json.dumps(_run(args), allow_nan=False))
    except (KeyError, OSError, ValueError) as exc:
        print(f"S190 leaf timing refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
