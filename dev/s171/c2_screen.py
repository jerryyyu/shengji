"""C2 duel worker pool. The outer lane owns RELEASE, queue admission and host lock."""

import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import c2_smoke as smoke
import rt5_udv_strength_packet as packet
from rt5_udv_cohort import META_BYTES, _bytes, _sealed

SHARDS = 392


def check_side(row: dict[str, Any]) -> None:
    turns = row["played_turns"]
    if (
        type(turns) is not int
        or turns <= 0
        or type(row["belief_observed"]) is not int
        or row["belief_observed"] != turns
    ):
        raise ValueError("incomplete smoke coverage")
    observed = row.get("bury_belief_observed")
    if type(observed) is not int or observed < 0:
        raise ValueError("incomplete smoke bury coverage")
    for field in (
        "play_fallbacks",
        "belief_fallbacks",
        "belief_unobserved",
        "bury_belief_fallbacks",
        "bury_belief_unobserved",
    ):
        if type(row.get(field)) is not int or row[field] != 0:
            raise ValueError("smoke stop bar")
    elapsed = row["play_elapsed_s"]
    peak, tail = elapsed["max"], elapsed["p999"]
    if not all(type(v) in (int, float) and math.isfinite(v) for v in (peak, tail)) or not 0 <= tail <= peak <= 1.75:
        raise ValueError("smoke play headroom")


def require_smoke(receipt_pin: str, plan_pin: str) -> dict[str, Any]:
    """Consume only a separately reviewed saved result, never the room tapes."""
    root = smoke.ROOT
    smoke.guard(root)
    lines = _bytes(root / "launcher.status", META_BYTES).decode().splitlines()
    terminals = [line.split() for line in lines if line.startswith(("LANE DONE ", "LANE ABORT ", "LANE PAUSED "))]
    if (
        len(terminals) != 1
        or len(terminals[0]) != 7
        or terminals[0][:3] != ["LANE", "DONE", root.name]
        or terminals[0][6] != "rc=0"
    ):
        raise ValueError("expected one completed smoke")
    terminal_pin = terminals[0][5]
    terminal = json.loads(_sealed(root / "terminal.json", META_BYTES, terminal_pin))
    if (
        terminals[0][4] != "smoke"
        or terminal["status"] != "LANE DONE"
        or terminal["rooms"] != 32
        or terminal["reservation_sha256"] != plan_pin
    ):
        raise ValueError("wrong smoke terminal")
    plan = json.loads(_sealed(root / "reservation.json", META_BYTES, plan_pin))
    sources = [
        Path(m.__file__).resolve() for m in (packet, packet.strength, packet.strength.room, packet.strength.room.srv)
    ]
    if not re.fullmatch("[a-f0-9]{40}", plan["head"]):
        raise ValueError("invalid smoke revision")
    expected = smoke.smoke_plan(plan["head"], sources)
    if json.dumps(plan, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError("smoke workload or source differs from duel")
    directory = root / "readout"
    receipt = json.loads(_sealed(directory / "receipt.json", META_BYTES, receipt_pin))
    identity = {
        "reader": expected["reader"],
        "root": str(root),
        "terminal_sha256": terminal_pin,
        "reservation_sha256": plan_pin,
    }
    if receipt["status"] != "complete" or receipt["identity"] != identity:
        raise ValueError("wrong saved smoke identity")
    result = json.loads(_sealed(directory / "result.json", META_BYTES, receipt["result_sha256"]))
    if result["rooms"] != 32 or set(result["work"]) != {"ex", "def"}:
        raise ValueError("incomplete smoke")
    for side in result["work"].values():
        check_side(side)
    if sum(side["bury_belief_observed"] for side in result["work"].values()) != result["rooms"]:
        raise ValueError("incomplete smoke bury coverage")
    smoke.guard(root)
    return result


def deadlines(result: dict[str, Any]) -> dict[str, float]:
    walls = result["room_wall_s"]
    if (
        not isinstance(walls, list)
        or len(walls) != 32
        or not all(type(v) in (int, float) and 0 < v <= 600 for v in walls)
    ):
        raise ValueError("invalid smoke room durations")
    rate = 60 * len(walls) / sum(walls)
    if type(result["rooms_per_worker_minute"]) not in (float, int) or result["rooms_per_worker_minute"] != rate:
        raise ValueError("inconsistent smoke throughput")
    # Allow twice the projected time for ten mirrored deals plus worker startup.
    shard = math.ceil(2 * 20 * 60 / rate) + 120
    waves = math.ceil(SHARDS / smoke.WORKERS)
    return {"rooms_per_worker_minute": rate, "shard_seconds": shard, "lane_seconds": waves * shard + 180 + 300}


def guard(root: Path) -> None:
    smoke.guard(root)
    smoke.guard(smoke.ROOT)
    if os.path.lexists(root.parent / "codex_s217.HOLD"):
        raise RuntimeError("consolidation held")


def reap(root: Path, active: dict[int, tuple[subprocess.Popen, float]], pins: list[str]) -> None:
    for index, (child, deadline) in list(active.items()):
        status = child.poll()
        if time.monotonic() >= deadline:
            raise TimeoutError(f"shard {index} watchdog")
        if status is None:
            continue
        if status:
            raise RuntimeError(f"shard {index} exited {status}")
        pin = (root / f"child-{index}.log").read_text().strip().splitlines()[-1]
        if not re.fullmatch("[0-9a-f]{64}", pin):
            raise ValueError("invalid terminal pin")
        pins[index] = pin
        del active[index]


def start(root: Path, command: list[str], index: int) -> subprocess.Popen:
    guard(root)
    with (root / f"child-{index}.log").open("xb") as log:
        return subprocess.Popen([*command, "--capture", "--shard-index", str(index)], stdout=log)


def progress(root: Path, active: int, sealed: int) -> None:
    with (root / "progress.jsonl").open("a") as log:
        print(json.dumps({"utc_s": time.time(), "active": active, "sealed": sealed}), file=log)


def supervise(root: Path, command: list[str], *, shard_seconds: float) -> None:
    """Refill free slots without restarting any shard. Seal in reservation order."""
    active: dict[int, tuple[subprocess.Popen, float]] = {}
    pins = [""] * SHARDS
    count = 0
    heartbeat = 0.0
    try:
        while count < SHARDS or active:
            guard(root)
            reap(root, active, pins)
            while count < SHARDS and len(active) < smoke.WORKERS:
                active[count] = start(root, command, count), time.monotonic() + shard_seconds
                count += 1
            if time.monotonic() >= heartbeat:
                progress(root, len(active), count - len(active))
                heartbeat = time.monotonic() + 30
            if active:
                time.sleep(0.2)
    finally:
        for child, _ in active.values():
            if child.poll() is None:
                child.kill()
        for child, _ in active.values():
            child.wait(timeout=5)
    guard(root)
    subprocess.run([*command, "--seal-shards", *pins], check=True, timeout=180)


def capture(root: Path, reservation_pin: str) -> None:
    guard(root)
    plan = packet._reservation(root, reservation_pin)
    if (
        plan.get("direct_release") != 57
        or plan.get("smoke")
        or plan["workers"] != smoke.WORKERS
        or plan["shards"] != [10] * SHARDS
    ):
        raise ValueError("wrong duel workload")
    shard_seconds = plan["shard_seconds"]
    if type(shard_seconds) is not int or shard_seconds <= 0:
        raise ValueError("invalid shard watchdog")
    timing = deadlines(require_smoke(plan["smoke_receipt_sha256"], plan["smoke_reservation_sha256"]))
    if any(plan.get(k) != v for k, v in timing.items()):
        raise ValueError("duel deadlines differ from smoke throughput")
    command = [sys.executable, "-B", packet.__file__, str(root), "--reservation-sha256", reservation_pin]
    supervise(root, command, shard_seconds=shard_seconds)
