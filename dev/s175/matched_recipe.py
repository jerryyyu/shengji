"""Plan the two matched fits or run a fit segment with pinned R55 inputs."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import sys

import torch

from shengji import releases
from shengji.train import unified_readout as ur

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "scripts"))
from rt4m_joint import RECIPE_SHA256
from sz2_joint_segment import joint_args

if __package__:
    from . import r55_fit_inputs
    from .heldout_loss import REPORT_NAME
    from .post_fit import add_split_cache_arg, settings_digest, split_cache_settings, stage_commands
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import r55_fit_inputs
    from heldout_loss import REPORT_NAME
    from post_fit import add_split_cache_arg, settings_digest, split_cache_settings, stage_commands


MPS_MICROBATCH_ROUNDS = 4


def init_digest(path, medium):
    raw = path.read_bytes()
    saved = torch.load(io.BytesIO(raw), weights_only=True, map_location="meta")
    pins = releases.load(55)["packages"]
    meta = saved["initialization"]
    cfg = saved["config"]["trunk"]
    shape = tuple(cfg[k] for k in ("d", "heads", "enc_layers", "xattn_layers", "x_hidden"))
    if (saved["schema"] != ur.CKPT_SCHEMA or
            meta["unified_sha256"] != pins["ut-rt4-e2951d35"]["sha256"] or
            meta["belief_sha256"] != pins["ut-rt4-belief-35e225cf"]["sha256"] or
            shape != ((288, 6, 6, 6, 256) if medium else (192, 4, 4, 4, 256)) or
            (medium and saved["config"]["heads"].get("outcome_history_width") != 192) or
            ("depth_seed" in meta) != medium):
        raise ValueError(f"{path}: wrong production initializer for this arm")
    return hashlib.sha256(raw).hexdigest()


def build_plan(base, fleet, initializers, output, device, *, cache_sample_rows=None, bf16=False,
               small_bf16_fused=False, compress_cache=False, split_cache=None, suit_aug=False,
               smolgen_dim: int = 0, cache_internal_stride=None, cache_calibration_only_internal=False):
    """Keep RT4's old mix and inner calibration set. New self-play has UT-GEN2 weights."""
    if type(smolgen_dim) is not int or smolgen_dim < 0:
        raise ValueError("smolgen_dim must be a non-negative integer")
    if (compress_cache or split_cache) and cache_sample_rows is None:
        raise ValueError("configured cache planning requires a cache sample row cap")
    split_cache = split_cache_settings(split_cache, internal_stride=cache_internal_stride,
                                       calibration_only_internal=cache_calibration_only_internal)
    if cache_sample_rows is not None and cache_sample_rows < 1:
        raise ValueError("cache sample must contain at least one row")
    if small_bf16_fused and (bf16 or device != "mps"):
        raise ValueError("the small bf16/fused recipe requires MPS and a separate fp32 medium arm")
    fit, heldout = [], []
    for root, _, _, is_heldout in r55_fit_inputs.legs(fleet):
        target = heldout if is_heldout else fit
        target.append(str(root / "rt4-extract"))
    if set(base["data"] + base["calib_data"]) & set(fit + heldout):
        raise ValueError("baseline recipe overlaps the new data")
    if len(set(Path(i).resolve() for i in initializers)) != 2 or len(initializers) != 2:
        raise ValueError("two distinct production-warm initializers required")
    recipe = dict(base, data=[*base["data"], *fit],
                  corpus_weight=[*base["corpus_weight"], f"{fleet}/codex-r55-tranche=policy:2,reply:2"])
    # A prefix matching a second corpus would quietly change a head's training weight.
    tagged = [{"dir": d} for d in recipe["data"]]
    ur.weight_entries(tagged, ur.parse_corpus_weights(recipe["corpus_weight"]))
    arms = {}
    init_pins = {}
    fit_pins = {}
    for arm, init in zip(("A", "B"), initializers, strict=True):
        init_pins[arm] = init_digest(init, medium=arm == "B")
        args = joint_args(recipe, ["--init-readout-ckpt", str(init)], output / arm, device, None, False)
        expected = dict(recipe, init_readout_ckpt=str(init))
        if device == "cpu":
            expected.pop("device", None)
        else:
            expected["device"] = device
        if device == "mps":
            # Bound training and calibration forwards while preserving the logical optimizer batch.
            args.extend(["--microbatch-rounds", str(MPS_MICROBATCH_ROUNDS)])
            expected["microbatch_rounds"] = MPS_MICROBATCH_ROUNDS
        if suit_aug:
            args.append("--suit-aug")
            expected["suit_aug"] = True
        if smolgen_dim:
            args.extend(["--smolgen-dim", str(smolgen_dim)])
            expected["smolgen_dim"] = smolgen_dim
        if bf16 or (arm == "A" and small_bf16_fused):
            args.append("--bf16")
            expected["bf16"] = True
        if arm == "A" and small_bf16_fused:
            args.extend(["--fused-adamw", "--bind-optimizer-mode", "--require-finite-grad"])
            expected.update(fused_adamw=True, require_finite_grad=True)
        parsed = ur._run_identity(ur.build_parser().parse_args(args))
        if parsed != expected:
            raise ValueError(f"trainer identity drift: {sorted(k for k in parsed.keys() | expected.keys() if parsed.get(k) != expected.get(k))}")
        arms[arm] = args
        fit_pins[arm] = settings_digest(parsed)
    plan = dict(arms=arms, init_sha256=init_pins, r55_fit=fit, r55_heldout=heldout)
    if cache_sample_rows is not None:
        plan.update(stage_commands(output, device, fit_pins, init_pins,
                                   cache_sample_rows=cache_sample_rows, compress_cache=compress_cache,
                                   split_cache=split_cache, cache_internal_stride=cache_internal_stride,
                                   cache_calibration_only_internal=cache_calibration_only_internal))
    return plan


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    action = ap.add_mutually_exclusive_group()
    action.add_argument("--capture-inputs", action="store_true", help="print manifest pins for the sealed 500k corpus")
    action.add_argument("--run-arm", choices=("A", "B"), help="verify inputs and run or resume one fitted arm")
    ap.add_argument("--r55-inputs", type=Path, help="reviewed JSON from --capture-inputs")
    ap.add_argument("--r55-inputs-sha256", help="digest of the reviewed input JSON")
    ap.add_argument("--rt4-recipe", type=Path)
    ap.add_argument("--fleet", type=Path, required=True)
    ap.add_argument("--small-init", type=Path)
    ap.add_argument("--medium-init", type=Path)
    ap.add_argument("--out-root", type=Path)
    ap.add_argument("--device", choices=("cpu", "mps"))
    ap.add_argument("--compress-cache", action="store_true", help="render lossless compressed cache commands")
    add_split_cache_arg(ap)
    ap.add_argument("--cache-sample-rows", type=int, help="also render polish-cache commands for this training-row cap")
    ap.add_argument("--suit-aug", action="store_true", help="augment joint training batches with suit permutations")
    ap.add_argument("--smolgen-dim", type=int, default=0,
                    help="hidden width of zero-initialized board-dependent card attention bias (0 disables)")
    ap.add_argument("--bf16", action="store_true", help="use a bf16 training forward for both joint fits")
    ap.add_argument("--small-bf16-fused", action="store_true",
                    help="use the precision qualification treatment for the small MPS arm and fp32 for medium")
    a = ap.parse_args(argv)
    if a.capture_inputs:
        print(json.dumps(r55_fit_inputs.capture(a.fleet), indent=2, sort_keys=True))
        return 0
    for argument in ("rt4_recipe", "small_init", "medium_init", "out_root", "device"):
        if getattr(a, argument) is None:
            ap.error(f"--{argument.replace('_', '-')} is required to plan or run a fit")
    if bool(a.r55_inputs) != bool(a.r55_inputs_sha256) or (a.run_arm and not a.r55_inputs):
        ap.error("a fit requires both --r55-inputs and --r55-inputs-sha256")
    raw = a.rt4_recipe.read_bytes()
    if hashlib.sha256(raw).hexdigest() != RECIPE_SHA256:
        raise ValueError("baseline does not match the production RT4 joint recipe")
    base = json.loads(raw)
    fleet = a.fleet.resolve()
    if a.run_arm:
        r55_fit_inputs.check(fleet, a.r55_inputs, a.r55_inputs_sha256, base["store_map"])
    plan = build_plan(base, fleet, [a.small_init, a.medium_init], a.out_root, a.device,
                      cache_sample_rows=a.cache_sample_rows, bf16=a.bf16, small_bf16_fused=a.small_bf16_fused,
                      compress_cache=a.compress_cache, split_cache=a.split_cache, suit_aug=a.suit_aug,
                      smolgen_dim=a.smolgen_dim, cache_internal_stride=a.cache_internal_stride,
                      cache_calibration_only_internal=a.cache_calibration_only_internal)
    trainer_argv = plan.pop("arms")
    if a.run_arm:
        r55_fit_inputs.bind_fit(a.out_root, a.r55_inputs_sha256)
        return ur.main(trainer_argv[a.run_arm])
    plan["fit_settings"] = {arm: ur._run_identity(ur.build_parser().parse_args(args))
                            for arm, args in trainer_argv.items()}
    if a.r55_inputs:
        common = ["dev/s175/matched_recipe.py", "--rt4-recipe", str(a.rt4_recipe),
                  "--fleet", str(fleet), "--small-init", str(a.small_init),
                  "--medium-init", str(a.medium_init), "--out-root", str(a.out_root),
                  "--device", a.device, "--r55-inputs", str(a.r55_inputs),
                  "--r55-inputs-sha256", a.r55_inputs_sha256]
        if a.suit_aug:
            common.append("--suit-aug")
        if a.smolgen_dim:
            common.extend(["--smolgen-dim", str(a.smolgen_dim)])
        if a.bf16:
            common.append("--bf16")
        if a.small_bf16_fused:
            common.append("--small-bf16-fused")
        plan["fit_commands"] = {arm: common + ["--run-arm", arm] for arm in trainer_argv}
        comparison = ["dev/s175/heldout_loss.py", "--baseline", str(a.small_init),
                      "--baseline-sha256", plan["init_sha256"]["A"],
                      "--medium-init-sha256", plan["init_sha256"]["B"],
                      "--fleet", str(fleet), "--out-root", str(a.out_root),
                      "--r55-inputs", str(a.r55_inputs), "--r55-inputs-sha256", a.r55_inputs_sha256,
                      "--fit-settings-sha256", *(settings_digest(run) for run in plan["fit_settings"].values())]
        for arm in trainer_argv:
            comparison.extend(["--candidate", str(a.out_root / arm / "polish/selected.pt")])
        comparison.extend(["--data", *plan["r55_heldout"]])
        for mapping in base["store_map"]:
            comparison.extend(["--store-map", mapping])
        plan["heldout_comparison"] = comparison + ["--output", str(a.out_root / REPORT_NAME)]
        exports = {
            arm: ["dev/s175/screen_export.py", "--out-root", str(a.out_root), "--arm", arm,
                  "--r55-inputs-sha256", a.r55_inputs_sha256,
                  "--fit-settings-sha256", settings_digest(plan["fit_settings"][arm]),
                  "--init-sha256", plan["init_sha256"][arm]]
            for arm in trainer_argv
        }
        plan["screen_exports"] = exports
        plan["screen_duel_words"] = {
            arm: argv + ["--duel-words", "--baseline-sha256", plan["init_sha256"]["A"]]
            for arm, argv in exports.items()
        }
        plan["screen_duels"] = {
            arm: ["dev/s175/screen_duel.py", *argv[1:], "--baseline-sha256", plan["init_sha256"]["A"]]
            for arm, argv in exports.items()
        }
    print(json.dumps(plan, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
