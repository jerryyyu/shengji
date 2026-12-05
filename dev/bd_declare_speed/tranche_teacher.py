"""Validate historical deal spans and collect W64 labels on both seat mirrors."""
from __future__ import annotations

from argparse import ArgumentParser
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import random

from shengji import seeds
from shengji.engine.game import Game
from shengji.harvest.trajectory import mirror_seat_seeds
from shengji.luna.atomic_io import publish_exclusive_bytes
from shengji.train.data import deal_key

from . import distill_pilot as pilot
from .declare_duel import _start_round_for
from .distill_teacher import deal_rows

SPAN_RECIPE = "seed0 + cluster; Game(random.Random(seed))"
KIND = "r55_tranche_teacher"
CHECKPOINT_KIND = "r55_tranche_checkpoint"
CHECKPOINT_TARGETS = (131072, 262144)


@dataclass(frozen=True)
class Leg:
    name: str
    start: int
    stop: int

    @property
    def shard_count(self) -> int:
        return (self.stop - self.start + pilot.SHARD - 1) // pilot.SHARD

    def shard_seeds(self, shard: int) -> range:
        begin = self.start + shard * pilot.SHARD
        if not self.start <= begin < self.stop:
            raise ValueError(f"{self.name}: shard outside leg")
        return range(begin, min(begin + pilot.SHARD, self.stop))


def pinned_json(path: Path, digest: str):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"{path.name}: input seal differs")
    return json.loads(raw)


def load_legs(inventory: Path, inventory_sha: str, manifests: Path, manifest_sha: str) -> tuple[Leg, ...]:
    spans = pinned_json(inventory, inventory_sha)
    records = pinned_json(manifests, manifest_sha)
    if not spans or not isinstance(spans, dict) or set(spans) != set(records):
        raise ValueError("leg inventory and source manifests differ")
    parents = [
        seeds.span_of(window)
        for window in seeds.load()["windows"]
        if window["purpose"] == "trajectory" and window["name"].startswith("r55-loop-tranche")
    ]
    protected = [(start, start + pilot.window_count(kind)) for kind, (_, _, start, _) in pilot.WINDOWS.items()]
    legs = []
    for name, entry in spans.items():
        start, stop = entry["span"]
        record = records[name]
        size = stop - start
        if (Path(name).name != name or name in ("", ".", "..") or size <= 0 or entry["recipe"] != SPAN_RECIPE
                or (record["seed0"], record["clusters"], record["rounds"]) != (start, size, 2 * size)
                or record["seed_window"]["span"] != [start, stop]
                or record["sha256"] != entry["sha256"]
                or any(record.get(key) is not None for key in ("round_mode", "round_recipe", "deal_recipe"))):
            raise ValueError(f"{name}: historical first-round recipe or mirrors differ")
        if (sum(lo <= start < stop <= hi for lo, hi in parents) != 1
                or any(seeds.overlap_span((start, stop), span) for span in protected)
                or (legs and start < legs[-1].stop)):
            raise ValueError(f"{name}: unregistered, overlapping or out-of-order leg")
        legs.append(Leg(name, start, stop))
    return tuple(legs)


def historical_round(seed: int):
    return Game(random.Random(seed)).start_round()


def validate_exposure(legs: tuple[Leg, ...]) -> None:
    keys = set()
    for kind in pilot.WINDOWS:
        start = pilot.registered_window(kind)
        window_keys = {
            deal_key(_start_round_for(seed, start)[0].deck)
            for seed in range(start, start + pilot.window_count(kind))
        }
        pilot.validate_keys(window_keys, kind)
        keys.update(window_keys)
    for leg in legs:
        for seed in range(leg.start, leg.stop):
            key = deal_key(historical_round(seed).deck)
            if key in keys:
                raise ValueError(f"{leg.name}: repeated or protected deal key at {seed}")
            keys.add(key)


def collect_shard(leg: Leg, shard: int, teacher, incumbent, model_sha: str, *, score=None):
    deals = []
    for seed in leg.shard_seeds(shard):
        rows, mirror_counts = [], []
        rnd = historical_round(seed)
        key = deal_key(rnd.deck)
        for mirror in range(2):
            if mirror:
                rnd = historical_round(seed)
            seat_seeds = mirror_seat_seeds(seed, mirror)
            mirror_rows = deal_rows(rnd, [incumbent.make(s) for s in seat_seeds],
                                    [teacher.make(s) for s in seat_seeds], model_sha=model_sha, score=score)
            rows.extend(mirror_rows)
            mirror_counts.append(len(mirror_rows))
        deals.append(dict(seed=seed, key=key, rows=rows, mirror_counts=mirror_counts))
    return dict(kind=KIND, leg=leg.name, shard=shard, model_sha=model_sha, deals=deals)



def shard_name(index: int) -> str:
    return f"{KIND}-{index:02d}.json"


def read_regular(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path.name}: expected a regular file")
    return path.read_bytes()


def validate_shard(raw: bytes, leg: Leg, index: int, model_sha: str):
    packet = json.loads(raw)
    if (packet["kind"], packet["leg"], packet["shard"], packet["model_sha"]) != (
            KIND, leg.name, index, model_sha):
        raise ValueError(f"{leg.name}: shard identity differs")
    for seed, deal in zip(leg.shard_seeds(index), packet["deals"], strict=True):
        counts = deal["mirror_counts"]
        if (deal["seed"] != seed or deal["key"] != deal_key(historical_round(seed).deck)
                or len(counts) != 2 or any(type(count) is not int or count < 0 for count in counts)
                or not isinstance(deal["rows"], list) or sum(counts) != len(deal["rows"])):
            raise ValueError(f"{leg.name}: deal key or mirror coverage differs")
    return packet


def seal_leg(directory: Path, leg: Leg, model_sha: str) -> str:
    if directory.is_symlink():
        raise ValueError("expected a local leg directory")
    manifest = directory / "SHA256SUMS"
    if manifest.exists() or manifest.is_symlink():
        raise ValueError(f"{leg.name}: training leg already sealed")
    lines = []
    for index in range(leg.shard_count):
        name = shard_name(index)
        raw = read_regular(directory / name)
        validate_shard(raw, leg, index, model_sha)
        lines.append(f"{sha256(raw).hexdigest()}  {name}\n")
    seal = "".join(lines).encode()
    publish_exclusive_bytes(manifest, seal, repair_incomplete_partial=True)
    return sha256(seal).hexdigest()


def checked_leg_entries(directory: Path, leg: Leg):
    if directory.is_symlink():
        raise ValueError("expected a local leg directory")
    manifest = read_regular(directory / "SHA256SUMS")
    entries = [line.split("  ", 1) for line in manifest.decode().splitlines()]
    names = [shard_name(index) for index in range(leg.shard_count)]
    if len(entries) != len(names) or any(
            len(entry) != 2 or entry[1] != name or not valid_digest(entry[0])
            for entry, name in zip(entries, names, strict=True)):
        raise ValueError(f"{leg.name}: leg seal must cover the ordered shards")
    return manifest, entries


def valid_digest(value: str) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def iter_sealed_leg(directory: Path, digest: str, leg: Leg, model_sha: str, *, before_read=lambda: None):
    manifest, entries = checked_leg_entries(directory, leg)
    if sha256(manifest).hexdigest() != digest:
        raise ValueError(f"{leg.name}: leg seal differs")
    for index, (expected, name) in enumerate(entries):
        before_read()
        raw = read_regular(directory / name)
        if sha256(raw).hexdigest() != expected:
            raise ValueError(f"{leg.name}: {name} differs from leg seal")
        yield validate_shard(raw, leg, index, model_sha)


def checkpoint_prefixes(legs: tuple[Leg, ...], fresh_deals: int):
    """Use the first complete leg that reaches each cumulative deal target."""
    total = fresh_deals
    next_target = iter(CHECKPOINT_TARGETS)
    target = next(next_target, None)
    for count, leg in enumerate(legs, 1):
        total += leg.stop - leg.start
        while target is not None and total >= target:
            yield str(target), count, total
            target = next(next_target, None)
    yield "final", len(legs), total


def checkpoint_payload(name, legs, seals, *, model_sha, fresh_sha, inventory_sha, source_manifests_sha):
    try:
        _, count, deal_count = next(
            prefix for prefix in checkpoint_prefixes(legs, pilot.SCALE_COUNT) if prefix[0] == name)
    except StopIteration:
        raise ValueError(f"unknown or unreachable tranche checkpoint {name!r}") from None
    entries = []
    for leg in legs[:count]:
        digest = seals.get(leg.name, "")
        if not valid_digest(digest):
            raise ValueError(f"{leg.name}: checkpoint is missing a leg seal")
        entries.append(dict(name=leg.name, start=leg.start, stop=leg.stop, sha256=digest))
    return dict(kind=CHECKPOINT_KIND, name=name, model_sha=model_sha, fresh_sha=fresh_sha,
                inventory_sha=inventory_sha, source_manifests_sha=source_manifests_sha,
                deals=deal_count, label_rounds=pilot.SCALE_COUNT + 2 * (deal_count - pilot.SCALE_COUNT),
                legs=entries)


def seal_checkpoint(path: Path, name, legs, seals, **pins) -> str:
    payload = checkpoint_payload(name, legs, seals, **pins)
    raw = (json.dumps(payload, sort_keys=True) + "\n").encode()
    publish_exclusive_bytes(path, raw)
    return sha256(raw).hexdigest()


def iter_checkpoint_deals(root: Path, checkpoint: Path, digest: str, legs: tuple[Leg, ...], *,
                          before_read, **pins):
    """Yield sealed historical deals from an exact prefix, one shard at a time."""
    before_read()
    payload = pinned_json(checkpoint, digest)
    entries = payload["legs"]
    seals = {entry["name"]: entry["sha256"] for entry in entries}
    if payload != checkpoint_payload(payload["name"], legs, seals, **pins):
        raise ValueError("tranche checkpoint inputs, count or prefix differ")
    for leg, entry in zip(legs[:len(entries)], entries, strict=True):
        before_read()
        for packet in iter_sealed_leg(root / leg.name, entry["sha256"], leg, pins["model_sha"],
                                      before_read=before_read):
            yield packet["deals"]


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("inventory", "manifests"):
        parser.add_argument(f"--{name}", type=Path, required=True)
        parser.add_argument(f"--{name}-sha", required=True)
    args = parser.parse_args()
    legs = load_legs(args.inventory, args.inventory_sha, args.manifests, args.manifests_sha)
    validate_exposure(legs)
    deals = sum(leg.stop - leg.start for leg in legs)
    print(f"legs={len(legs)} deals={deals} mirrored_rounds={2 * deals}")


if __name__ == "__main__":
    main()
