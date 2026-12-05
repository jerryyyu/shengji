"""Compare two independent W64 labels on the training trajectory."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path

from shengji import releases
from shengji.engine import fast, rules_profile
from shengji.luna.atomic_io import publish_exclusive_bytes

from .declare_duel import _bd64_baseline
from .distill_pilot import INDEPENDENT_SEED_OFFSET, collect_shard, registered_window, SHARD

TRAIN_SHARDS = (0, 1, 2, 3)
TEACHER_SEED_OFFSET = INDEPENDENT_SEED_OFFSET


def read_sealed_training(directory, manifest, digest):
    return read_sealed_shards(directory, manifest, digest, "teacher", TRAIN_SHARDS)


def read_sealed_shards(directory, manifest, digest, kind, shards):
    return list(iter_sealed_shards(directory, manifest, digest, kind, shards))


def iter_sealed_shards(directory, manifest, digest, kind, shards, *, exact=False, before_read=None):
    manifest_bytes = manifest.read_bytes()
    if sha256(manifest_bytes).hexdigest() != digest:
        raise ValueError(f"{kind} manifest digest differs")
    entries = {}
    for line in manifest_bytes.decode().splitlines():
        checksum, name = line.split(maxsplit=1)
        name = Path(name.strip()).name
        if name in entries:
            raise ValueError(f"duplicate manifest entry for {name}")
        entries[name] = checksum
    names = [f"{kind}-{shard:02d}.json" for shard in shards]
    if exact and entries.keys() != set(names):
        raise ValueError(f"{kind} manifest inventory differs")
    for name in names:
        if before_read is not None:
            before_read()
        payload = (directory / name).read_bytes()
        if sha256(payload).hexdigest() != entries.get(name):
            raise ValueError(f"label seal differs for {name}")
        yield json.loads(payload)


def compare(reference, replay, *, model_sha, seed0):
    agreements = 0
    forward, reverse = [], []
    for shard, old, new in zip(TRAIN_SHARDS, reference, replay, strict=True):
        expected = ("teacher", shard, model_sha)
        first = seed0 + shard * SHARD
        for packet in (old, new):
            identity = (packet["kind"], packet["shard"], packet["model_sha"])
            if identity != expected or [deal["seed"] for deal in packet["deals"]] != list(range(first, first + SHARD)):
                raise ValueError("incorrect teacher shard identity or reservation")
        for base, alt in zip(old["deals"], new["deals"], strict=True):
            if base["key"] != alt["key"]:
                raise ValueError("replay deal key differs from training")
            for left, right in zip(base["rows"], alt["rows"], strict=True):
                if (left["actor"], left["candidates"]) != (right["actor"], right["candidates"]):
                    raise ValueError("replay actor state or ordered ballot differs")
                cards = [candidate["cards"] for candidate in left["candidates"]]
                a, b = cards.index(left["choice"]), cards.index(right["choice"])
                av, bv = left["values"], right["values"]
                if len(av) != len(cards) or len(bv) != len(cards) or not all(map(math.isfinite, av + bv)):
                    raise ValueError("invalid W64 scores")
                agreements += a == b
                forward.append(max(0.0, av[a] - av[b]))
                reverse.append(max(0.0, bv[b] - bv[a]))
    count = len(forward)
    if count == 0:
        raise ValueError("no paired admitted calls")
    return dict(admitted=count, agreements=agreements, agreement=agreements / count,
                mean_positive_w64_regret=sum(forward) / count,
                mean_positive_w64_regret_reverse=sum(reverse) / count)


def main():
    from dev.s175.screen_duel import duel

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rt5-pair", type=Path, required=True)
    parser.add_argument("--packages", type=Path, action="append", required=True)
    parser.add_argument("--teacher-dir", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha", required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.report.exists():
        parser.error("report already exists")
    if not fast.activate() or rules_profile.active() != rules_profile.DEFAULT:
        parser.error("compiled engine and default rules profile required")
    reference = read_sealed_training(args.teacher_dir, args.manifest, args.manifest_sha)
    teacher = _bd64_baseline(args.packages, args.rt5_pair)
    model_sha = teacher.make(0).unified_value_model.package_sha256
    manifest = releases.load(55)
    paths = {}
    for directory in args.packages:
        paths.update(releases.package_paths(manifest, directory))
    incumbent = duel.Side(releases.local_env(manifest, paths))
    replay = (json.loads(json.dumps(collect_shard("teacher", shard, teacher, incumbent, model_sha,
                                                 teacher_seed_offset=TEACHER_SEED_OFFSET)))
              for shard in TRAIN_SHARDS)
    report = compare(reference, replay, model_sha=model_sha, seed0=registered_window("teacher"))
    report.update(model_sha=model_sha, input_manifest_sha=args.manifest_sha,
                  shards=TRAIN_SHARDS, teacher_seed_offset=TEACHER_SEED_OFFSET)
    publish_exclusive_bytes(args.report, (json.dumps(report, allow_nan=False) + "\n").encode())


if __name__ == "__main__":
    main()
