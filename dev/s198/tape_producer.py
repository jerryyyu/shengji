"""Write a matched S198 tape as JSONL to stdout.

Run as python -m dev.s198.tape_producer from the repository root. Select the
historical release for the replacement tape or release 55 for the control.
Both invocations take the same registered window and use the same play cap.
"""

import argparse
import json
from pathlib import Path

from dev.s198 import role_replacements as reader
from shengji import releases, seeds
from shengji.engine import fast, rules_profile


def _build_side(manifest, directories):
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, directory.resolve()))
    if missing := sorted(set(manifest["packages"]) - paths.keys()):
        raise ValueError(f"R{manifest['release']} is missing local packages: {missing}")
    return reader.screen_duel.duel.Side(releases.local_env(manifest, paths))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=int, required=True,
                        choices=(*reader.HISTORICAL_RELEASES, reader.BASELINE_RELEASE),
                        help="replacement release, or 55 for the independent control tape")
    parser.add_argument("--package-dir", type=Path, action="append", required=True)
    parser.add_argument("--window", required=True)
    parser.add_argument("--registry", type=Path, default=seeds.DEFAULT_REGISTRY)
    parser.add_argument("--start-seed", type=int, help="first seed in this batch, defaults to the window start")
    parser.add_argument("--deals", type=int, help="batch size, defaults to the rest of the window")
    args = parser.parse_args(argv)
    seed0, reserved = reader.reservation(args.window, args.registry)
    start = seed0 if args.start_seed is None else args.start_seed
    count = seed0 + reserved - start if args.deals is None else args.deals
    if start < seed0 or count < 1 or start + count > seed0 + reserved:
        parser.error("batch must be nonempty and wholly within the registered window")
    if rules_profile.active() != rules_profile.DEFAULT or rules_profile.requested() != rules_profile.DEFAULT:
        parser.error("S198 requires the default rules")
    if not fast.is_active():
        parser.error("S198 requires the compiled engine (SHENGJI_FAST=1)")

    base, base_sha = reader.load_manifest(reader.BASELINE_RELEASE)
    defender = _build_side(base, args.package_dir)
    selected, selected_sha, challenger = base, base_sha, defender
    if args.release != reader.BASELINE_RELEASE:
        selected, selected_sha = reader.load_manifest(args.release)
        challenger = _build_side(selected, args.package_dir)
    common = dict(
        schema=reader.TAPE_SCHEMA, kind=reader.TAPE_KIND, arm=f"r{args.release}", seed0=seed0,
        names=dict(ex=challenger.name, defender=defender.name),
        policies={"ex": reader.policy_identity(selected["release"], selected_sha),
                  "def": reader.policy_identity(base["release"], base_sha)},
    )
    faulted = False
    for seed in range(start, start + count):
        slot = dict(common, seed=seed)
        try:
            mirrors = reader.screen_duel.duel.play_deal(
                seed, seed0, defender, challenger, reader.screen_duel.PLAY_CAP_SECONDS,
                record_tricks=True, record_deal=True,
            )
            encoded = json.dumps(dict(slot, status="complete", mirrors=mirrors), allow_nan=False)
        except Exception as exc:
            faulted = True
            encoded = json.dumps(dict(slot, status="fault", error=type(exc).__name__, detail=str(exc)[:500]))
        print(encoded, flush=True)
    return int(faulted)


if __name__ == "__main__":
    raise SystemExit(main())
