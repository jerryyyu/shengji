"""Capture the reserved async strength comparison and read its sealed tape once."""

import argparse
import asyncio
from hashlib import sha256
import json
import math
from pathlib import Path
import socket

import rt5_udv_room as timing
import rt5_udv_strength as strength
from rt5_udv_cohort import META_BYTES, ROOM_BYTES, _bytes, _hold, _sealed, _span
from shengji import seeds
from shengji.luna.benchmark_readout_receipt import run_once


def _sha(path):
    return sha256(path.read_bytes()).hexdigest()


def _reservation(root, digest):
    _hold(root)
    plan = json.loads(_sealed(root / "reservation.json", META_BYTES, digest))
    reader = plan["reader"]
    path = Path(__file__).resolve()
    if (plan["root"] != str(root) or root.resolve() != root or reader["path"] != str(path)
            or reader["sha256"] != _sha(path) or not reader["name"]
            or plan["producer_sha256"] != _sha(Path(strength.__file__))
            or plan["room_sha256"] != _sha(Path(strength.room.__file__))
            or plan["runtime_sha256"] != _sha(Path(strength.room.srv.__file__))
            or not _span(plan["seed0"], plan["deals"])):
        raise ValueError("strength reservation differs from the exact source or room span")
    bar = plan["bar"]
    if (bar.keys() != {"lb95_min", "max_play_fault_share"}
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in bar.values())
            or not 0 <= bar["max_play_fault_share"] <= 1):
        raise ValueError("expected the preregistered strength and fault bars")
    registry = seeds.load(seeds.DEFAULT_REGISTRY)
    window = seeds.find(registry, plan["window"])
    if window is None or (window["purpose"], window["seed0"], window["clusters"]) != (
            "screen", plan["seed0"], plan["deals"]):
        raise ValueError("strength reservation differs from its registered window")
    seeds.require_disjoint(registry, plan["seed0"], plan["deals"], exclude_name=plan["window"],
                           what=plan["window"])
    return plan


def _sides(plan):
    pair = json.loads(_sealed(Path(plan["pair_path"]), META_BYTES, plan["pair_sha256"]))
    return timing.build_sides([Path(path) for path in plan["package_dirs"]], timing.validate_pair(pair))


async def capture(root, reservation_sha256):
    plan = _reservation(root, reservation_sha256)
    if (socket.gethostname() != plan["host"] or not timing.fast.is_active()
            or timing._gelu_float32 is None or timing.timing.srv.DEAL_DELAY != 0.2
            or timing.rules_profile.active() != timing.rules_profile.DEFAULT):
        raise ValueError("expected the admitted host and compiled paced-room runtime")
    sides = _sides(plan)
    digest = sha256()
    size = rooms = 0
    with (root / "rooms.jsonl").open("xb") as stream:
        async for row in strength.collect(sides, plan["seed0"], plan["deals"], root, root / "HOLD"):
            _hold(root)
            line = (json.dumps(row, allow_nan=False) + "\n").encode()
            if len(line) > ROOM_BYTES:
                raise ValueError("room evidence exceeds its record bound")
            stream.write(line)
            digest.update(line)
            size += len(line)
            rooms += 1
    _hold(root)
    if rooms != 4 * plan["deals"]:
        raise ValueError("producer did not score all reserved rooms")
    terminal = dict(status="LANE DONE", reservation_sha256=reservation_sha256,
                    rooms=rooms, bytes=size, tape_sha256=digest.hexdigest())
    with (root / "terminal.json").open("x") as stream:
        print(json.dumps(terminal, sort_keys=True), file=stream)
    return _sha(root / "terminal.json")


def read(root, reservation_sha256, terminal_sha256, reader):
    plan = _reservation(root, reservation_sha256)
    if plan["reader"]["name"] != reader:
        raise ValueError("strength readout belongs to another reader")
    terminal = json.loads(_sealed(root / "terminal.json", META_BYTES, terminal_sha256))
    rooms = 4 * plan["deals"]
    if (terminal.get("status") != "LANE DONE" or terminal.get("reservation_sha256") != reservation_sha256
            or terminal.get("rooms") != rooms or type(terminal.get("bytes")) is not int
            or not 0 < terminal["bytes"] <= ROOM_BYTES * rooms):
        raise ValueError("strength terminal does not cover the reservation")
    identity = dict(root=str(root), reader=plan["reader"], reservation_sha256=reservation_sha256,
                    terminal_sha256=terminal_sha256)
    output = root / "readout"
    if output.exists() or output.is_symlink():
        receipt = json.loads(_bytes(output / "receipt.json", META_BYTES))
        if receipt.get("status") != "complete" or receipt.get("identity") != identity:
            raise ValueError("saved strength result belongs to another claim")
        result = json.loads(_sealed(output / "result.json", META_BYTES, receipt["result_sha256"]))
        _hold(root)
        return result
    sides = _sides(plan)

    def analyze():
        _hold(root)
        raw = _sealed(root / "rooms.jsonl", terminal["bytes"], terminal["tape_sha256"])
        lines = raw.splitlines()
        if len(raw) != terminal["bytes"] or len(lines) != rooms or not raw.endswith(b"\n"):
            raise ValueError("strength tape does not cover the reservation")
        bar = plan["bar"]
        result = strength.summarize(map(json.loads, lines), sides, plan["seed0"], plan["deals"],
                                    max_play_fault_share=bar["max_play_fault_share"])
        if "paired_delta" in result:
            result["verdict"] = "PASS" if result["paired_delta"]["ci95"][0] > bar["lb95_min"] else "FAIL"
        _hold(root)
        return dict(result, bar=bar)

    _hold(root)
    return run_once(output, identity, analyze)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--reservation-sha256", required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--capture", action="store_true")
    action.add_argument("--read", nargs=2, metavar=("TERMINAL_SHA256", "READER"))
    args = parser.parse_args()
    root = args.root.absolute()
    if args.read:
        print(json.dumps(read(root, args.reservation_sha256, *args.read), allow_nan=False))
    else:
        print(asyncio.run(capture(root, args.reservation_sha256)))
