"""Validate historical deal spans and collect W64 labels on both seat mirrors."""
from __future__ import annotations

from argparse import ArgumentParser
from pathlib import Path

from shengji.harvest.trajectory import mirror_seat_seeds
from shengji.train.data import deal_key

from . import distill_pilot as pilot
from .declare_duel import _start_round_for
from .distill_teacher import deal_rows

from shengji.train import r55_declare_labels as seals
from shengji.train.r55_declare_labels import (
    CHECKPOINT_KIND, CHECKPOINT_TARGETS, KIND, SPAN_RECIPE, Leg,
    checked_leg_entries, historical_round, iter_sealed_leg, pinned_json,
    read_regular, seal_leg, shard_name, valid_digest, validate_shard,
)


def load_legs(inventory: Path, inventory_sha: str, manifests: Path, manifest_sha: str) -> tuple[Leg, ...]:
    protected = [(start, start + pilot.window_count(kind)) for kind, (_, _, start, _) in pilot.WINDOWS.items()]
    return seals.load_legs(inventory, inventory_sha, manifests, manifest_sha, protected=protected)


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



def checkpoint_prefixes(legs, fresh_deals):
    return seals.checkpoint_prefixes(legs, fresh_deals, targets=CHECKPOINT_TARGETS)


def checkpoint_payload(name, legs, leg_seals, **pins):
    return seals.checkpoint_payload(name, legs, leg_seals, fresh_deals=pilot.SCALE_COUNT,
                                    targets=CHECKPOINT_TARGETS, **pins)


def seal_checkpoint(path, name, legs, leg_seals, **pins):
    return seals.seal_checkpoint(path, name, legs, leg_seals, fresh_deals=pilot.SCALE_COUNT,
                                 targets=CHECKPOINT_TARGETS, **pins)


def iter_checkpoint_deals(root, checkpoint, digest, legs, *, before_read, **pins):
    return seals.iter_checkpoint_deals(root, checkpoint, digest, legs, before_read=before_read,
                                       fresh_deals=pilot.SCALE_COUNT, targets=CHECKPOINT_TARGETS, **pins)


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
