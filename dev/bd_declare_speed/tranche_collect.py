"""Collect ordered historical W64 shards and publish sealed training prefixes."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

from shengji import releases
from shengji.engine import fast, rules_profile
from shengji.luna.atomic_io import publish_exclusive_bytes

from . import tranche_teacher as tranche
from .declare_duel import _bd64_baseline
from .scale_teacher import MODEL_SHA

WORKERS = 24
PAIR_SHA = "1030d303d8f672a9c140b0e065c27089a2d408fd066d49e5a26dafb214c716d6"


def write_json(path, payload, *, existing_equal_ok=False, repair_partial=False):
    raw = (json.dumps(payload, sort_keys=True, allow_nan=False) + "\n").encode()
    publish_exclusive_bytes(path, raw, existing_equal_ok=existing_equal_ok,
                            repair_incomplete_partial=repair_partial)


def init_worker(pair, packages):
    from dev.s175.screen_duel import duel

    global teacher, incumbent
    if not fast.activate() or rules_profile.active() != rules_profile.DEFAULT:
        raise ValueError("compiled engine and default rules profile required")
    teacher = _bd64_baseline(packages, pair)
    if teacher.make(0).unified_value_model.package_sha256 != MODEL_SHA:
        raise ValueError("historical collection requires the pinned RT5 A trunk")
    manifest = releases.load(55)
    paths = releases.package_paths(manifest, packages[0])
    incumbent = duel.Side(releases.local_env(manifest, paths))


def produce_shard(directory, leg, index):
    packet = tranche.collect_shard(leg, index, teacher, incumbent, MODEL_SHA)
    write_json(directory / tranche.shard_name(index), packet, repair_partial=True)


def open_collection(root, identity):
    root.mkdir(exist_ok=True)
    if root.is_symlink():
        raise ValueError("collection directory must be local")
    receipt = root / "collection.json"
    if not receipt.exists() and any(root.iterdir()):
        raise ValueError("collection directory has no run identity")
    write_json(receipt, identity, existing_equal_ok=True)


def collect_legs(root, legs, pool, *, run_shard=produce_shard):
    for leg in legs:
        directory = root / leg.name
        directory.mkdir(exist_ok=True)
        if directory.is_symlink():
            raise ValueError("leg directory must be local")
        if (directory / "SHA256SUMS").exists():
            _, entries = tranche.checked_leg_entries(directory, leg)
            if any((directory / name).is_symlink() or not (directory / name).is_file() for _, name in entries):
                raise ValueError(f"{leg.name}: sealed leg is missing shard files")
            print(f"leg={leg.name} already_sealed", flush=True)
            continue
        missing = [index for index in range(leg.shard_count)
                   if not (directory / tranche.shard_name(index)).exists()]
        futures = [pool.submit(run_shard, directory, leg, index) for index in missing]
        try:
            for count, future in enumerate(as_completed(futures), 1):
                future.result()
                if count % 8 == 0 or count == len(futures):
                    print(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} "
                          f"leg={leg.name} completed={count}/{len(futures)}", flush=True)
        except BaseException:
            for future in futures:
                future.cancel()
            raise
        digest = tranche.seal_leg(directory, leg, MODEL_SHA)
        print(f"leg={leg.name} deals={leg.stop - leg.start} seal={digest}", flush=True)


def publish_prefixes(root, legs, pins):
    seals = {}
    for leg in legs:
        directory = root / leg.name
        manifest = directory / "SHA256SUMS"
        if not manifest.exists():
            break
        raw, _ = tranche.checked_leg_entries(directory, leg)
        seals[leg.name] = sha256(raw).hexdigest()
    for name, count, deals in tranche.checkpoint_prefixes(legs, tranche.pilot.SCALE_COUNT):
        if count > len(seals):
            break
        path = root / f"checkpoint-{name}.json"
        payload = tranche.checkpoint_payload(name, legs, seals, **pins)
        write_json(path, payload, existing_equal_ok=True)
        print(f"checkpoint={name} deals={deals} sha256={sha256(path.read_bytes()).hexdigest()}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("collect", "publish"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--inventory", required=True, type=Path)
    parser.add_argument("--inventory-sha", required=True)
    parser.add_argument("--source-manifests", required=True, type=Path)
    parser.add_argument("--source-manifests-sha", required=True)
    parser.add_argument("--source-head", required=True)
    parser.add_argument("--pair", type=Path)
    parser.add_argument("--packages", type=Path)
    parser.add_argument("--fresh-manifest", type=Path)
    parser.add_argument("--fresh-sha")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{40}", args.source_head):
        parser.error("expected the exact source commit")
    legs = tranche.load_legs(args.inventory, args.inventory_sha, args.source_manifests, args.source_manifests_sha)
    pins = dict(model_sha=MODEL_SHA, inventory_sha=args.inventory_sha,
                source_manifests_sha=args.source_manifests_sha)
    identity = dict(**pins, source_head=args.source_head, pair_sha=PAIR_SHA)
    if args.action == "collect":
        if (args.pair is None or args.packages is None
                or sha256(tranche.read_regular(args.pair)).hexdigest() != PAIR_SHA):
            parser.error("historical collection requires the pinned Ultra pair and packages")
        open_collection(args.out, identity)
        with ProcessPoolExecutor(max_workers=WORKERS, initializer=init_worker,
                                 initargs=(args.pair, [args.packages])) as pool:
            collect_legs(args.out, legs, pool)
    else:
        if (args.fresh_manifest is None or args.fresh_sha is None
                or sha256(tranche.read_regular(args.fresh_manifest)).hexdigest() != args.fresh_sha):
            parser.error("a verified fresh teacher manifest is required")
        if args.out.is_symlink() or json.loads(tranche.read_regular(args.out / "collection.json")) != identity:
            parser.error("historical collection identity differs")
        publish_prefixes(args.out, legs, dict(**pins, fresh_sha=args.fresh_sha))


if __name__ == "__main__":
    main()
