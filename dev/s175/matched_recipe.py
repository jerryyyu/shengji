"""Print the two matched joint-trainer commands and their separate evaluation legs."""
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
from sz2_cache_arm import WORKERS
from sz2_joint_segment import joint_args

if __package__:
    from .post_fit import settings_digest
else:
    from post_fit import settings_digest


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


def build_plan(base, fleet, initializers, output, device, *, cache_sample_rows=None):
    """Keep RT4's old mix and inner calibration set. New self-play has UT-GEN2 weights."""
    if cache_sample_rows is not None and cache_sample_rows < 1:
        raise ValueError("cache sample must contain at least one row")
    fit, heldout = [], []
    for tranche in range(1, 6):
        for leg in range(1, 11):
            root = fleet / f"codex-r55-tranche{tranche}-leg{leg:02}-v1"
            target = heldout if tranche == 5 and leg >= 9 else fit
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
        parsed = ur._run_identity(ur.build_parser().parse_args(args))
        expected = dict(recipe, init_readout_ckpt=str(init))
        if device == "cpu":
            expected.pop("device", None)
        else:
            expected["device"] = device
        if parsed != expected:
            raise ValueError(f"trainer identity drift: {sorted(k for k in parsed.keys() | expected.keys() if parsed.get(k) != expected.get(k))}")
        arms[arm] = args
        fit_pins[arm] = settings_digest(parsed)
    plan = dict(arms=arms, init_sha256=init_pins, r55_fit=fit, r55_heldout=heldout)
    comparison = ["dev/s175/heldout_loss.py", "--baseline", str(initializers[0])]
    for arm in arms:
        comparison.extend(["--candidate", str(output / arm / "polish" / "selected.pt")])
    comparison.extend(["--data", *heldout])
    for mapping in recipe["store_map"]:
        comparison.extend(["--store-map", mapping])
    plan["heldout_comparison"] = comparison
    if cache_sample_rows is not None:
        post_fit = {
            arm: ["dev/s175/post_fit.py", "--fit", str(output / arm), "--arm", arm,
                  "--fit-settings-sha256", fit_pins[arm], "--init-sha256", init_pins[arm],
                  "--cache-sample-rows", str(cache_sample_rows), "--device", device]
            for arm in arms
        }
        plan["cache_partitions"] = {
            arm: [argv + ["--cache-worker", str(worker)] for worker in range(WORKERS)]
            for arm, argv in post_fit.items()
        }
        plan["polish"] = {arm: argv + ["--polish"] for arm, argv in post_fit.items()}
        plan["finish_polish_selection"] = {
            arm: argv + ["--finish-selection"] for arm, argv in post_fit.items()
        }
    return plan


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rt4-recipe", required=True, type=Path)
    ap.add_argument("--fleet", type=Path, required=True)
    ap.add_argument("--small-init", type=Path, required=True)
    ap.add_argument("--medium-init", type=Path, required=True)
    ap.add_argument("--out-root", type=Path, required=True)
    ap.add_argument("--device", choices=("cpu", "mps"), required=True)
    ap.add_argument("--cache-sample-rows", type=int, help="also render polish-cache commands for this training-row cap")
    a = ap.parse_args(argv)
    raw = a.rt4_recipe.read_bytes()
    if hashlib.sha256(raw).hexdigest() != RECIPE_SHA256:
        raise ValueError("baseline does not match the production RT4 joint recipe")
    print(json.dumps(build_plan(json.loads(raw), a.fleet, [a.small_init, a.medium_init], a.out_root, a.device, cache_sample_rows=a.cache_sample_rows),
                     indent=2))


if __name__ == "__main__":
    main()
