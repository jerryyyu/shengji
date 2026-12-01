"""Play both mirrors of caller-supplied deals with an eligible RT5 arm and served R55."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "server/scripts"), str(ROOT / "dev/s170")]

import duel
import readout
from arms import PLAY_CAP_SECONDS
from shengji import releases
from shengji.engine import fast
from shengji.eval import served_config

if __package__:
    from .screen_export import verified_duel_env
else:
    from screen_export import verified_duel_env


SCHEMA = "s175-paired-deal-v1"
KIND = "screen"
PAIR_KEYS = {f"SHENGJI_PV_{model}_{field}" for model in ("UNIFIED", "BELIEF") for field in ("CKPT", "SHA256")}


def side_envs(directories, package_env):
    manifest = releases.load(55)
    if set(package_env) != PAIR_KEYS:
        raise ValueError("the challenger must supply exactly one unified and belief package pair")
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, Path(directory).resolve()))
    if set(paths) != set(manifest["packages"]):
        raise ValueError(f"missing release 55 packages: {sorted(set(manifest['packages']) - set(paths))}")
    control = releases.local_env(manifest, paths)
    challenger = dict(control, **package_env)
    name = served_config.registry_name(challenger)
    if name == control["SHENGJI_BOT"]:
        raise ValueError("the challenger and release 55 registered the same policy name")
    challenger["SHENGJI_BOT"] = name
    return control, challenger


def validate_slots(slots, *, arm, seed0, deals, challenger_name):
    """Apply the paired producer's common validity rules before a downstream outcome read."""
    if arm not in ("A", "B"):
        raise ValueError(f"unknown matched fit arm {arm!r}")
    defender_name = releases.load(55)["bot_name"]
    if not challenger_name or challenger_name == defender_name:
        raise ValueError("the cohort requires distinct challenger and release 55 policy names")
    for seed, slot in slots.items():
        if (type(seed) is not int or slot.get("schema") != SCHEMA or type(slot.get("seed")) is not int
                or type(slot.get("seed0")) is not int or slot["seed0"] != seed0):
            raise ValueError("wrong S175 slot identity")
        kind, rank, banker = duel.round_plan(seed - seed0)
        for mirror in slot.get("mirrors", ()):
            if ((mirror.get("round_kind"), mirror.get("trump_rank"), mirror.get("planned_banker"))
                    != (kind, rank, banker) or (banker is not None and mirror.get("banker") != banker)):
                raise ValueError(f"seed {seed}: round differs from the paired seed plan")
    return readout.validate_mirrors(
        slots, arm=arm, kind=KIND, seed0=seed0, deals=deals,
        names={"def": defender_name, "ex": challenger_name}, sites=(), suffix=None,
        play_cap=PLAY_CAP_SECONDS,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-root", required=True, type=Path)
    parser.add_argument("--arm", required=True, choices=("A", "B"))
    parser.add_argument("--r55-inputs-sha256", required=True)
    parser.add_argument("--fit-settings-sha256", required=True)
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--baseline-sha256", required=True)
    parser.add_argument("--package-dir", action="append", type=Path, required=True,
                        help="directory with R55 packages by their manifest basenames, repeatable")
    parser.add_argument("--seed0", required=True, type=int, help="first deal seed in the caller's reservation")
    parser.add_argument("--start-seed", type=int, help="first seed in this batch, defaults to --seed0")
    parser.add_argument("--deals", required=True, type=int, help="number of contiguous deal seeds in this batch")
    args = parser.parse_args(argv)
    start = args.seed0 if args.start_seed is None else args.start_seed
    if not 0 <= args.seed0 <= start or args.deals < 1:
        parser.error("the batch must start at or after a nonnegative --seed0 and contain at least one deal")

    package_env = verified_duel_env(args.out_root, args.arm, args.r55_inputs_sha256,
                                    args.fit_settings_sha256, args.init_sha256, args.baseline_sha256)
    defender, challenger = side_envs(args.package_dir, package_env)
    if not fast.is_active():
        raise ValueError("the paired producer requires the compiled R55 engine (SHENGJI_FAST=1)")
    control, candidate = duel.Side(defender), duel.Side(challenger)
    faulted = False
    names = dict(defender=control.name, ex=candidate.name)
    for seed in range(start, start + args.deals):
        slot = dict(schema=SCHEMA, arm=args.arm, kind=KIND, seed=seed, seed0=args.seed0)
        try:
            mirrors = duel.play_deal(seed, args.seed0, control, candidate, PLAY_CAP_SECONDS)
            encoded = json.dumps(dict(slot, status="complete", names=names, mirrors=mirrors), allow_nan=False)
        except Exception as exc:
            faulted = True
            encoded = json.dumps(dict(slot, status="fault", error=type(exc).__name__, detail=str(exc)[:500]))
        print(encoded, flush=True)
    return int(faulted)


if __name__ == "__main__":
    raise SystemExit(main())
