"""Instrument an isolated three-table R57 timing guest without changing the served server."""

import argparse
import json
import math
import os
import sys
from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from typing import Any
from unittest.mock import patch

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
