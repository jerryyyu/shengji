"""Instrument an isolated three-table R57 timing guest without changing the served server."""

import argparse
import json
import math
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np
import uvicorn
from shengji import releases
from shengji.engine import fast
from shengji.eval import served_config


def witness(record: object) -> dict[str, object] | None:
    """Project actual work from the admitted bot copy. Never log hands or model scores."""
    if not isinstance(record, dict):
        return None
    return {
        "model": (record.get("model_ids") or {}).get("value"),
        "pool": record.get("world_pool_reused", False),
        "complete": (
            record.get("evaluated") is True
            and record.get("fallback_reason") is None
            and record.get("worlds") == record.get("worlds_completed") == 64
        ),
    }


def observe(original: Callable) -> Callable:
    def logger(room: object, seat: int, bot: object, *, final: bool) -> Callable:
        emit = original(room, seat, bot, final=final)

        def event(kind: str, **fields: object) -> None:
            if kind == "completed":
                fields["declare_work"] = witness(getattr(bot, "last_declare_record", None))
            emit(kind, **fields)

        return event

    return logger


def check_work(logs: Path, report: dict[str, Any], *, pooled: bool, since: float) -> None:
    """Join terminal work evidence against the bench's guest-clock window per room."""
    rooms = report["per_room"]
    if len(rooms) != 3 or len({room["room"] for room in rooms}) != 3:
        raise ValueError("three distinct human rooms required")
    expected = {"model": "d87eed7e" if pooled else "f4f4127e", "pool": pooled, "complete": True}
    for room in rooms:
        calls = []
        name = room["room"]
        if not name or not name.isalnum() or not room["timings"] or not room["declarations"]:
            raise ValueError("inactive room")
        for line in (logs / f"{name}.jsonl").read_text().splitlines():
            row = json.loads(line)
            if (row.get("e"), row.get("phase"), row.get("event")) != ("model_search", "declare", "completed"):
                continue
            elapsed = row["elapsed_seconds"]
            start = row["t"] - elapsed - since
            if not 0 <= start < report["elapsed_s"]:
                continue
            queue = row["queue_seconds"]
            if (
                row["room"] != name
                or row.get("declare_work") != expected
                or not math.isfinite(elapsed)
                or not 0 <= queue <= elapsed
            ):
                raise ValueError("wrong declaration work or timing")
            calls.append(
                {
                    "room": name,
                    "event": "completed",
                    "start_s": start,
                    "elapsed_s": elapsed,
                    "queue_s": queue,
                    "final": row["final"],
                }
            )
        if calls != room["declarations"] or room["cut_at_shutdown"]:
            raise ValueError("declaration evidence differs from benchmark")


@dataclass(frozen=True)
class Arm:
    pooled: bool
    policy: str
    run_id: str


def verify_log(path: Path, pin: str) -> None:
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 32 * 1024**2:
        raise ValueError("invalid guest log")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != pin or not raw.endswith(b"\n"):
        raise ValueError("guest seal differs")


async def drive(
    url: str,
    output: Path,
    *,
    arm: Arm,
    drain_guest: Callable[[], float],
    fetch_log: Callable[[str, Path], str],
) -> int:
    """Drive three external guests, then stop the server once and verify all logs.

    The host wrapper supplies shutdown with a bracketed guest-minus-client clock
    offset and a sealed transfer per room. It owns the VM and wall deadline.
    """
    pooled, policy, run_id = arm.pooled, arm.policy, arm.run_id
    bench = import_module("scripts.ladder_capacity_bench")
    logs = output / "logs"
    logs.mkdir(mode=0o700)
    args = bench._parse(
        [
            "run",
            "--arm",
            "off",
            "--url",
            url,
            "--rooms",
            "3",
            "--think",
            "1",
            "--ping-every",
            "0.5",
            "--seed",
            "0",
            "--seconds",
            "600",
            "--warmup",
            "20",
            "--expect-bot",
            policy,
            "--run-id",
            run_id,
            "--logs",
            str(logs),
            "--out",
            str(output / "report.json"),
        ]
    )
    original, publish = bench.room_timings, bench.finish
    start = None
    offset = None

    def receive(directory: Path, room: str, since: float, *, elapsed: float) -> dict[str, Any]:
        nonlocal start, offset
        if directory != logs or not re.fullmatch("[A-Z0-9]{4}", room or ""):
            raise ValueError("unexpected guest room")
        if offset is None:
            offset = drain_guest()
            if not math.isfinite(offset):
                raise ValueError("missing guest clock")
            start = since + offset
        if since + offset != start:
            raise ValueError("mixed timing windows")
        path = logs / f"{room}.jsonl"
        if path.exists() or path.is_symlink():
            raise ValueError("repeated room")
        verify_log(path, fetch_log(room, path))
        return original(logs, room, start, elapsed=elapsed)

    def finish(report: dict[str, Any], floors: object, out: Path) -> int:
        if start is None or report["expect_bot"] != policy or report["run_id"] != run_id:
            raise ValueError("wrong guest report")
        check_work(logs, report, pooled=pooled, since=start)
        report.update(pooled=pooled, guest_start=start, clock_offset=offset)
        return publish(report, floors, out)

    with patch.object(bench, "room_timings", receive), patch.object(bench, "finish", finish):
        return await bench.run(args)


def _samples(report: dict[str, Any]) -> dict[str, list[float]]:
    bench = import_module("scripts.ladder_capacity_bench")
    if (
        report["verdict"] != "VALID"
        or bench.refusals(report, bench.Floors())
        or len({room["room"] for room in report["per_room"]}) != 3
    ):
        raise ValueError("invalid timing workload")
    samples: dict[str, list[float]] = {"play": [], "bury": [], "mid": [], "all": []}
    for room in report["per_room"]:
        phases = room.get("timing_phases")
        if not isinstance(phases, list) or room["cut_at_shutdown"] or not room["declarations"]:
            raise ValueError("missing phase or incomplete declaration evidence")
        for phase, seconds in zip(phases, room["timings"], strict=True):
            if phase not in ("play", "bury") or not bench._duration(seconds):
                raise ValueError("invalid acted phase")
            samples[phase].append(seconds)
        for call in room["declarations"]:
            if not bench._declaration_ok(call, room["room"], report["elapsed_s"]):
                raise ValueError("invalid queue-inclusive timing")
            samples["all"].append(call["elapsed_s"])
            if not call["final"]:
                samples["mid"].append(call["elapsed_s"])
    if not all(samples.values()):
        raise ValueError("incomplete phase coverage")
    return samples


def busy_tails(reports: list[dict[str, Any]], *, baseline: str, candidate: str) -> dict[str, Any]:
    """Compute timing components only. CPU identity and sealed ownership belong to the packet."""
    if not reports or len(reports) % 2 or baseline == candidate:
        raise ValueError("expected distinct policies and balanced arms")
    if len({r["run_id"] for r in reports}) != len(reports):
        raise ValueError("repeated run")
    by_arm: dict[str, dict[str, list[float]]] = {"baseline": {}, "candidate": {}}
    for index, report in enumerate(reports):
        pooled = index % 2 == 1
        expected = candidate if pooled else baseline
        if report["pooled"] is not pooled or report["expect_bot"] != expected:
            raise ValueError("unexpected policy or arm order")
        workload = ("arm", "rooms", "seconds", "think_s", "ping_every_s", "warmup_s", "seed", "at_caps")
        if tuple(report[k] for k in workload) != ("off", 3, 600, 1, 0.5, 20, 0, False):
            raise ValueError("unmatched workload")
        group = by_arm["candidate" if pooled else "baseline"]
        for phase, values in _samples(report).items():
            group.setdefault(phase, []).extend(values)
    tails = {
        arm: {
            phase: {"n": len(values), "p99_s": float(np.percentile(values, 99, method="linear"))}
            for phase, values in samples.items()
        }
        for arm, samples in by_arm.items()
    }
    delta = {
        phase: tails["candidate"][phase]["p99_s"] - tails["baseline"][phase]["p99_s"] for phase in ("play", "bury")
    }
    enough = tails["candidate"]["mid"]["n"] >= 1000
    within = all(tails["candidate"][phase]["p99_s"] <= 0.150 for phase in ("mid", "all"))
    return {
        "tails": tails,
        "delta_s": delta,
        "sufficient_sample": enough,
        "timing_bars_met": enough and within and max(delta.values()) <= 0,
    }


def serve(models: Path, *, pooled: bool) -> None:
    """Use a fresh process per arm. Only the candidate enables asynchronous declaration."""

    if (
        not fast.is_active()
        or "shengji.api.server" in sys.modules
        or not os.environ.get("FLY_APP_NAME", "").startswith("shengji-c2-load-")
        or any(k.startswith(("SHENGJI_PV_", "SHENGJI_CWV_", "SHENGJI_LADDER")) for k in os.environ)
    ):
        raise ValueError("requires a clean isolated timing guest")
    manifest = releases.load(releases.manifest_path(57))
    releases.validate(manifest)
    paths = releases.package_paths(manifest, models)
    if paths.keys() != manifest["packages"].keys() or manifest["release"] != 57:
        raise ValueError("incomplete R57 models")
    env = releases.local_env(manifest, paths)
    env["SHENGJI_ASYNC_DEAL_DECLARES"] = "1" if pooled else "0"

    if pooled:
        env = served_config.apply_overrides(env, ("udv",))
        env["SHENGJI_BOT"] = served_config.registry_name(env)
    os.environ.update(env)
    server = import_module("shengji.api.server")

    if server.DEAL_DELAY != 0.2 or server.ASYNC_DEAL_DECLARES is not pooled:
        raise ValueError("expected paced async rooms")
    make = server.make_bot

    def build(name: str, *, seed: int) -> object:
        bot = make(name, seed=seed)
        if name == env["SHENGJI_BOT"]:
            bot.unified_declare_reuse_world_pool = pooled
        return bot

    with (
        patch.object(server, "make_bot", build),
        patch.object(server, "_declare_logger", observe(server._declare_logger)),
    ):
        uvicorn.run(server.app, host="::", port=8080, workers=1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=["baseline", "pooled"])
    parser.add_argument("models", type=Path)
    args = parser.parse_args()
    serve(args.models, pooled=args.arm == "pooled")
