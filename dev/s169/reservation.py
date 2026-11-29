"""The registered windows for the paired probe and its validity pilots."""

import argparse
import json
from pathlib import Path
import random

from shengji.engine.game import Game
from shengji.train.data import deal_key
from shengji.train.leaf_screen import _game_factory_for
from shengji.train.seed_clearance import key_for_seed

from duel import round_plan
from paired_probe import ARM_DEALS, estimate, play_pair, validate_probe
from targeted_oracle import ARMS, OracleProbeError

SEED0 = 2720000000
PILOT_DEALS = 20


def window(arm, kind):
    if arm not in ARMS:
        raise OracleProbeError(f"unknown arm {arm!r}")
    index = ARMS.index(arm)
    if kind == "duel":
        return SEED0 + index * ARM_DEALS, ARM_DEALS
    if kind == "pilot":
        return SEED0 + len(ARMS) * ARM_DEALS + index * PILOT_DEALS, PILOT_DEALS
    raise OracleProbeError(f"unknown reservation kind {kind!r}")


def require_seed(arm, kind, seed):
    first, count = window(arm, kind)
    if type(seed) is not int or not first <= seed < first + count:
        raise OracleProbeError(f"seed is outside the {arm} {kind} reservation")
    return first


def play_reserved_pair(side, arm, kind, seed):
    first = require_seed(arm, kind, seed)
    result = play_pair(side, arm, seed, first)
    return {**result, "kind": kind}


def read_reservation(slots, arm, kind):
    first, count = window(arm, kind)
    result = validate_probe(slots, arm, first, count, kind)
    if result["verdict"] != "VALID":
        return result
    if kind == "duel":
        return estimate(slots, result)
    verdict = "PILOT_HOLD" if (result["draws"]["control_fill"] or result["draws"]["treated_fill"]) else "PILOT_VALID"
    return {**result, "verdict": verdict}


def candidate():
    """Generate deck identities through the same round factory as the probe."""
    items = []
    for kind in ("duel", "pilot"):
        for arm in ARMS:
            first, count = window(arm, kind)
            for index in range(count):
                seed = first + index
                round_kind, rank, banker = round_plan(index)
                factory = Game if round_kind == "first" else _game_factory_for(rank, banker)
                rnd = factory(random.Random(seed)).start_round()
                key = deal_key(rnd.deck)
                if key != key_for_seed(seed):
                    raise OracleProbeError(f"clearance and runner deck differ at {seed}")
                items.append(dict(arm=arm, kind=kind, seed=seed, deal_key=key, round_kind=round_kind))
    if len({row["deal_key"] for row in items}) != len(items):
        raise OracleProbeError("reservation has repeated decks")
    return dict(schema="s169-candidate-v1", deals=items)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("x") as output:
        json.dump(candidate(), output, sort_keys=True, indent=2)
        output.write("\n")
