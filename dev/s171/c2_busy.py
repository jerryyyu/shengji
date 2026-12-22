"""Instrument an isolated three-table R57 timing guest without changing the served server."""

import argparse
import json
import math
import os
import re
import signal
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Any
from unittest.mock import patch

import c2_pace
import numpy as np
import uvicorn
from shengji import releases
from shengji.engine import fast
from shengji.eval import served_config
from shengji.native_check import require_all_native


def witness(record: object) -> dict[str, object] | None:
    """Project actual work from the admitted bot copy. Never log hands or model scores."""
    if not isinstance(record, dict):
        return None
    return {
        "model": (record.get("model_ids") or {}).get("value"),
        "pool": record.get("world_pool_reused", False),
        "evaluated": record.get("evaluated"),
        "reason": record.get("fallback_reason"),
        "target": record.get("worlds"),
        "completed": record.get("worlds_completed"),
    }


def observe(original: Callable) -> Callable:
    def logger(room: object, seat: int, bot: object, *, final: bool) -> Callable:
        emit = original(room, seat, bot, final=final)

        def event(kind: str, **fields: object) -> None:
            if kind == "completed":
                work = witness(getattr(bot, "last_declare_record", None))
                if work is not None:
                    work["pool_enabled"] = getattr(bot, "unified_declare_reuse_world_pool", None)
                fields["declare_work"] = work
            emit(kind, **fields)

        return event

    return logger


def _work_status(work: dict[str, Any], *, pooled: bool) -> str:
    expected = "d87eed7e" if pooled else "f4f4127e"
    if not isinstance(work, dict) or work.get("model") != expected or work.get("pool_enabled") is not pooled:
        raise ValueError("wrong declaration work binding")
    completed = work["completed"]
    if work["target"] != 64 or type(completed) is not int or not 0 <= completed <= 64:
        raise ValueError("wrong declaration work count")
    # The caller deadline can expire before the first sampler construction.
    early = completed == 0 and (
        work["reason"] == "error" or (work["reason"] == "hard_budget" and work["evaluated"] is False)
    )
    if work.get("pool") is not pooled and not (early and work.get("pool") is False):
        raise ValueError("wrong declaration sampler")
    if work["reason"] == "hard_budget":
        return "budget"
    if work["reason"] == "error":
        return "search-error"
    if work["reason"] is not None or (completed == 64 and work["evaluated"] is not True):
        raise ValueError("wrong declaration work status")
    return "short" if completed < 64 else "complete"


def _bury_status(row: dict[str, Any]) -> str:
    expected = {"value": "d87eed7e", "prior": None, "belief": "1885595c"}
    if row.get("bury_requested_arm") != "hybrid" or row.get("bury_model_ids") != expected:
        raise ValueError("wrong bury binding")
    status, reason = row.get("bury_search_status"), row.get("bury_fallback_reason")
    if status == "fallback" and reason in ("budget", "search-error"):
        return reason
    if row.get("bury_wide_k") != 64 or row.get("bury_worlds") != 32:
        raise ValueError("wrong bury work")
    recoveries = row.get("bury_belief_fallbacks")
    if status != "complete" or reason is not None or type(recoveries) is not int or recoveries < 0:
        raise ValueError("missing or inconsistent bury evidence")
    return "belief" if recoveries else "complete"


def _turn_counts() -> dict[str, int]:
    return {"budget": 0, "search-error": 0, "belief": 0, "complete": 0}


def _play_status(play: dict[str, Any], timing: dict[str, Any], room: str) -> str:
    policy = import_module("shengji.train.pv_search_policy")

    if play.get("room") != room or any(play.get(k) != timing[k] for k in ("room", "round", "seat")):
        raise ValueError("unmatched play timing")
    decision = play.get("decision")
    if not isinstance(decision, dict):
        raise ValueError("missing play decision")
    # Both arms vary declaration only. Even a fallback records the bound play packages.
    if decision.get("model_ids") != {"value": "d87eed7e", "prior": "d87eed7e", "belief": "1885595c"}:
        raise ValueError("wrong play model binding")
    schema, complete = decision.get("schema"), decision.get("work_complete")
    reason = decision.get("reason")
    if schema == policy.FALLBACK_SCHEMA and complete is False and reason in ("budget", "search-error"):
        return reason
    belief = decision.get("belief_fallback_any", decision.get("belief_fallback"))
    worlds = decision.get("worlds")
    if schema != policy.RECORD_SCHEMA or complete is not True or type(worlds) is not int or worlds != 64:
        raise ValueError("invalid play work")
    if type(belief) is not int or belief not in (0, 1):
        raise ValueError("invalid play work")
    return "belief" if belief else "complete"


def _room_rows(path: Path, room: dict[str, Any], report: dict[str, Any], *, since: float) -> Iterator[dict[str, Any]]:
    """Commit logs the bot's play before its timing under the same room lock."""
    bench = import_module("scripts.ladder_capacity_bench")
    end = since + report["elapsed_s"]
    play = {}
    for line in path.read_text().splitlines():
        row = json.loads(line)
        if row.get("e") == "play":
            play = row if row.get("bot") is True else {}
        elif row.get("e") == "bot_timing" and row.get("acted"):
            measured = since <= bench._turn_start(row) < end
            if measured and row.get("phase") == "play":
                report["play_counts"][_play_status(play, row, room["room"])] += 1
            if measured and row.get("phase") == "bury":
                report["bury_counts"][_bury_status(row)] += 1
            play = {}
        elif row.get("e") == "trump" and row.get("room") == room["room"] and since <= row["t"] < end:
            c2_pace.collect(room, row)
        yield row


def check_work(logs: Path, report: dict[str, Any], *, pooled: bool, since: float) -> None:
    """Join terminal work evidence against the bench's guest-clock window per room."""
    rooms = report["per_room"]
    if len(rooms) != 3 or len({room["room"] for room in rooms}) != 3:
        raise ValueError("three distinct human rooms required")
    report["bury_counts"] = _turn_counts()
    report["play_counts"] = _turn_counts()
    statuses = []
    for room in rooms:
        room.update(publication_gaps=[], missing_deals=0, last_card_to_trump_s=[])
        calls = []
        name = room["room"]
        if not name or not name.isalnum() or not room["timings"] or not room["declarations"]:
            raise ValueError("inactive room")
        for row in _room_rows(logs / f"{name}.jsonl", room, report, since=since):
            if (row.get("e"), row.get("phase"), row.get("event")) != ("model_search", "declare", "completed"):
                continue
            elapsed = row["elapsed_seconds"]
            start = row["t"] - elapsed - since
            if not 0 <= start < report["elapsed_s"]:
                continue
            queue = row["queue_seconds"]
            if row["room"] != name or not math.isfinite(elapsed) or not 0 <= queue <= elapsed:
                raise ValueError("wrong declaration work or timing")
            statuses.append(_work_status(row.get("declare_work"), pooled=pooled))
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
    report["declare_counts"] = {key: statuses.count(key) for key in ("budget", "short", "search-error", "complete")}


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
        status = publish(report, floors, out)
        if status == 0:
            # A valid capacity run can lack phases required by the timing reader.
            _samples(report)
        return status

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
    samples: dict[str, list[float]] = {"play": [], "bury": [], "mid": [], "all": [], "mid_compute": [], "all_compute": []}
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
            compute = call["elapsed_s"] - call["queue_s"]
            samples["all_compute"].append(compute)
            samples["all"].append(call["elapsed_s"])
            if not call["final"]:
                samples["mid_compute"].append(compute)
                samples["mid"].append(call["elapsed_s"])
    if not all(samples.values()):
        raise ValueError("incomplete phase coverage")
    return samples


def _accumulate(total: dict[str, int], counts: dict[str, int], n: int) -> None:
    if (
        counts.keys() != total.keys()
        or any(type(v) is not int or v < 0 for v in counts.values())
        or sum(counts.values()) != n
    ):
        raise ValueError("work counts differ")
    for key, value in counts.items():
        total[key] += value


def busy_tails(reports: list[dict[str, Any]], *, baseline: str, candidate: str) -> dict[str, Any]:
    """Compute timing components only. CPU identity and sealed ownership belong to the packet."""
    if not reports or len(reports) % 2 or baseline == candidate:
        raise ValueError("expected distinct policies and balanced arms")
    if len({r["run_id"] for r in reports}) != len(reports):
        raise ValueError("repeated run")
    return score_blocks(reduce_reports(reports, baseline=baseline, candidate=candidate))


def reduce_reports(reports: list[dict[str, Any]], *, baseline: str, candidate: str) -> list[dict[str, Any]]:
    reduced = []
    for index, report in enumerate(reports):
        pooled = index % 4 in (1, 2)
        expected = candidate if pooled else baseline
        if report["pooled"] is not pooled or report["expect_bot"] != expected:
            raise ValueError("unexpected policy or arm order")
        workload = ("arm", "rooms", "seconds", "think_s", "ping_every_s", "warmup_s", "seed", "at_caps")
        if tuple(report[k] for k in workload) != ("off", 3, 600, 1, 0.5, 20, 0, False):
            raise ValueError("unmatched workload")
        pace = ("publication_gaps", "missing_deals", "last_card_to_trump_s")
        reduced.append({
            **{key: report[key] for key in ("pooled", "run_id", "declare_counts")},
            **{key: report.get(key, {}) for key in ("play_counts", "bury_counts")},
            "clock_gap_ns": report.get("clock_gap_ns"),
            "samples": _samples(report),
            "per_room": [{k: room[k] for k in pace if k in room} for room in report["per_room"]],
        })
    return reduced


def score_blocks(reports: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {arm: {"budget": 0, "short": 0, "search-error": 0, "complete": 0} for arm in ("baseline", "candidate")}
    work = {phase: {arm: _turn_counts() for arm in counts} for phase in ("play", "bury")}
    by_arm: dict[str, dict[str, list[float]]] = {"baseline": {}, "candidate": {}}
    blocks: dict[str, list[dict[str, list[float]]]] = {arm: [] for arm in counts}
    for report in reports:
        arm = "candidate" if report["pooled"] else "baseline"
        samples = report["samples"]
        blocks[arm].append(samples)
        _accumulate(counts[arm], report["declare_counts"], len(samples["all"]))
        for phase, totals in work.items():
            _accumulate(totals[arm], report.get(f"{phase}_counts", {}), len(samples[phase]))
        for phase, values in samples.items():
            by_arm[arm].setdefault(phase, []).extend(values)
    result = _evaluate(by_arm, counts)
    score = import_module("c2_phase").phase
    result["phases"] = {}
    for phase, totals in work.items():
        pairs = [(a[phase], b[phase]) for a, b in zip(blocks["baseline"], blocks["candidate"], strict=True)]
        result["phases"][phase] = score(pairs)
        result[f"{phase}_counts"] = totals
        if any(arm["complete"] != sum(arm.values()) for arm in totals.values()):
            result["timing_bars_met"] = False
    result["timing_verdict"] = _verdict(result, counts, work)
    result["pace_at_trump"] = {
        "baseline": c2_pace.summary([r for r in reports if not r["pooled"]]),
        "candidate": c2_pace.summary([r for r in reports if r["pooled"]]),
    }
    return result


def _verdict(
    result: dict[str, Any], counts: dict[str, dict[str, int]], work: dict[str, dict[str, dict[str, int]]]
) -> str:
    turns = [arm for totals in work.values() for arm in totals.values()]
    if any(arm["budget"] for arm in [*counts.values(), *turns]):
        verdict = "FAIL"
    elif any(arm["search-error"] or arm["belief"] for arm in turns) or any(
        arm["short"] or arm["search-error"] for arm in counts.values()
    ):
        verdict = "NOT CLEARED"
    elif not result["sufficient_sample"]:
        verdict = "INCONCLUSIVE"
    elif not result["clears_150ms"] or any(p["verdict"] == "FAIL" for p in result["phases"].values()):
        verdict = "FAIL"
    else:
        passed = all(result["phases"][phase]["verdict"] == "PASS" for phase in ("play", "bury"))
        verdict = "PASS" if result["timing_bars_met"] and passed else "INCONCLUSIVE"
    return verdict


def _evaluate(by_arm: dict[str, dict[str, list[float]]], counts: dict[str, dict[str, int]]) -> dict[str, Any]:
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
    tolerance = import_module("c2_phase").tolerance
    limits = {phase: float(tolerance(tails["baseline"][phase]["p99_s"])) for phase in delta}
    phase_ok = all(tails["candidate"][phase]["p99_s"] <= limit for phase, limit in limits.items())
    enough = tails["candidate"]["mid"]["n"] >= 1000
    within = all(tails["candidate"][phase]["p99_s"] <= 0.150 for phase in ("mid", "all"))
    # A fast percentile can hide a deadline or missing worlds on either side.
    complete = all(not arm["budget"] and not arm["short"] and not arm["search-error"] for arm in counts.values())
    clears = enough and within and complete
    return {
        "declare_counts": counts,
        "phase_limits_s": limits,
        "clears_150ms": clears,
        "tails": tails,
        "delta_s": delta,
        "sufficient_sample": enough,
        "timing_bars_met": clears and phase_ok,
    }


def _require_complete_logs(failures: int) -> None:
    # A later successful append can hide a missing timing event in a well-formed log.
    if failures:
        raise RuntimeError("room log write failed")


def timing_env(base: dict[str, str], *, pooled: bool) -> dict[str, str]:
    if any(
        base.get(key) != "3" for key in ("SHENGJI_PV_SERVING_BUDGET_SECONDS", "SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS")
    ):
        raise ValueError("expected three-second timing budgets")
    env = dict(base, SHENGJI_ASYNC_DEAL_DECLARES="1" if pooled else "0")
    if pooled:
        expected = dict(env, SHENGJI_PV_UNIFIED_DECLARE_VALUE="1")
        if served_config.apply_overrides(env, ("udv",)) != expected:
            raise ValueError("unexpected timing policy override")
        env = expected
        env["SHENGJI_BOT"] = served_config.registry_name(env)
    return env


def serve(models: Path, *, pooled: bool) -> None:
    """Use a fresh process per arm. Only the candidate enables asynchronous declaration."""

    if (
        not fast.is_active()
        or "shengji.api.server" in sys.modules
        or not os.environ.get("FLY_APP_NAME", "").startswith("shengji-c2-load-")
        or any(k.startswith(("SHENGJI_PV_", "SHENGJI_CWV_", "SHENGJI_LADDER")) for k in os.environ)
    ):
        raise ValueError("requires a clean isolated timing guest")
    if "SHENGJI_ALLOW_PURE" in os.environ:
        raise ValueError("pure fallback forbidden")
    identity = os.environ["C2_RUN_ID"]
    if not identity.startswith("pooled-" if pooled else "baseline-"):
        raise ValueError("wrong guest arm")
    require_all_native("C2 Fly")
    path = releases.manifest_path(57)
    if sha256(path.read_bytes()).hexdigest() != "6319518fa6e7d27ae45462a21952cafd066d593bac55c175ed0d12dd14bb6c51":
        raise ValueError("unexpected timing manifest")
    manifest = releases.load(path)
    releases.validate(manifest)
    paths = releases.package_paths(manifest, models)
    if paths.keys() != manifest["packages"].keys() or manifest["release"] != 57:
        raise ValueError("incomplete R57 models")
    env = timing_env(releases.local_env(manifest, paths), pooled=pooled)
    os.environ.update(env)
    server = import_module("shengji.api.server")

    if server.DEAL_DELAY != 0.2 or server.ASYNC_DEAL_DECLARES is not pooled:
        raise ValueError("expected paced async rooms")
    make = server.make_bot

    def build(name: str, *, seed: int) -> object:
        bot = make(name, seed=seed)
        if name == env["SHENGJI_BOT"]:
            if bot.serving_budget_seconds != 3 or bot.bury_serving_budget_seconds != 3:
                raise ValueError("unexpected timing bot budgets")
            bot.unified_declare_reuse_world_pool = pooled
        return bot

    pace = c2_pace.Pace()
    with (
        patch.object(server, "broadcast", pace.observe(server.broadcast)),
        patch.object(server.Room, "log_event", pace.attach(server.Room.log_event)),
        patch.object(server, "make_bot", build),
        patch.object(server, "_declare_logger", observe(server._declare_logger)),
    ):
        app = import_module("c2_transfer").clocked(server.app, identity)
        uvicorn.run(app, host="::", port=8080, workers=1, proxy_headers=False)
    _require_complete_logs(server.ACTIVITY.record_write_failures)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=["baseline", "pooled"])
    parser.add_argument("models", type=Path)
    args = parser.parse_args()
    # Uvicorn replays SIGINT after completing its graceful shutdown.
    signal.signal(signal.SIGINT, lambda *_: None)
    serve(args.models, pooled=args.arm == "pooled")
