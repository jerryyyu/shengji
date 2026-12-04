"""Paced three-arm RT5 UDV declaration evidence through the actual room path."""

import argparse
import asyncio
from functools import partial
import json
import os
import re
from pathlib import Path
import sys

import fly_declare_timing as timing
from bd64_timing import rt5_envs
from dev.bd_declare_speed.bot import wrap_with_fast_declare
from dev.bd_declare_speed.screen import arm_config
from shengji.ai.unified_numpy import _gelu_float32
from shengji.engine import fast, rules_profile
from shengji.eval import served_config

ARMS = ("incumbent", "full_w64", "optimized_one")
ADAPTIVE_SUFFIX = "-adaptive-w16-w64"
TARGET_SECONDS = 0.150
CARD_GAP_SECONDS = 0.800


class AdaptiveSide:
    def __init__(self, full):
        self.full = full
        self.name = full.name + ADAPTIVE_SUFFIX

    def make(self, seed):
        bot = wrap_with_fast_declare(self.full.make(seed), arm_config("early_stop_w16"))
        bot.policy_name = self.name
        return bot


def build_sides(directories, pair):
    incumbent_env, rt5_env = rt5_envs(directories, pair)
    full_env = served_config.apply_overrides(rt5_env, ("udv",))
    full_env["SHENGJI_BOT"] = served_config.registry_name(full_env)
    incumbent = timing.dev.duel.Side(incumbent_env)
    full = timing.dev.duel.Side(full_env)
    return dict(zip(ARMS, (incumbent, full, AdaptiveSide(full)), strict=True))


def _receipt(stage, record):
    if not isinstance(record, dict) or not record.get("policy", "").endswith(ADAPTIVE_SUFFIX):
        return timing.dev.duel._receipt(stage, record)
    try:
        if stage != "declare" or record["evaluated"] is not True or record["fallback_reason"] is not None:
            raise ValueError("adaptive declaration fell back or abandoned")
        worlds, complete = record["worlds"], record["worlds_completed"]
        outcomes = len(record["outcome_means"])
        pruned = record.get("fast_declare_pruned", [])
        if (type(worlds) is not int or worlds != 64 or type(complete) is not int or complete not in (16, 64)
                or not outcomes or not isinstance(pruned, list)
                or any(type(i) is not int or not 0 <= i < outcomes for i in pruned)
                or len(set(pruned)) != len(pruned) or len(pruned) >= outcomes
                or (complete == 16 and pruned)):
            raise ValueError("invalid adaptive declaration work")
        value = record["unified_value"]
        expected_rows = 16 * outcomes + (complete - 16) * (outcomes - len(pruned))
        return dict(stage=stage, model=record["model_ids"]["value"], fallback=None,
                    expected_rows=expected_rows, value=value)
    except (KeyError, ValueError, TypeError) as exc:
        return dict(stage=stage, fault=str(exc), evaluated=record.get("evaluated"),
                    fallback=record.get("fallback_reason"))


async def collect(sides, seed0, count, scratch, hold, *, start=0):
    if set(sides) != set(ARMS) or count < 1 or start < 0:
        raise ValueError("expected three registered timing arms and a nonempty shard")
    timed = partial(timing.timed_mirror, seed0=seed0, receipt_for=_receipt, compare_choices=True)
    for index in range(start, start + count):
        rotation = index % len(ARMS)
        order = ARMS[rotation:] + ARMS[:rotation]
        for arm in order:
            for mirror in (0, 1):
                if hold.exists() or hold.is_symlink():
                    raise ValueError("HOLD before next timed room")
                row = await asyncio.wait_for(
                    timed(seed0 + index, mirror, sides["incumbent"], sides[arm], scratch), timeout=45)
                yield dict(seed=seed0 + index, arm=arm, row=row)


def summarize(records, sides, seed0, count, *, start=0):
    """Refuse incomplete or faulted rooms before scoring timing or agreement."""
    readout = timing.dev.readout
    lanes = {arm: {} for arm in ARMS}
    timings = {arm: dict(admitted=[], card_gap=[], longest_gap=[], declare_total=[], deal_total=[]) for arm in ARMS}
    incumbent = sides["incumbent"].name
    model = sides["full_w64"].env["SHENGJI_PV_UNIFIED_SHA256"][:8]
    for record in records:
        seed, arm, row = record["seed"], record["arm"], record["row"]
        mirror = row["mirror"]
        if (not seed0 + start <= seed < seed0 + start + count
                or type(mirror) is not int or mirror not in (0, 1) or row["ex_team"] != mirror
                or row["names"] != {"def": incumbent, "ex": sides[arm].name}
                or row["declare_worlds"] != {"def": 64, "ex": 64}
                or (seed, mirror) in lanes[arm]
                or (row["round_kind"], row["trump_rank"], row["planned_banker"])
                != timing.dev.duel.round_plan(seed - seed0)):
            raise ValueError("wrong or duplicate paced timing mirror")
        errors = readout._declare_accounting(f"{arm} {seed} {mirror}", row)
        if errors:
            raise ValueError(errors[0])
        admitted = []
        for entry in row["declares"]:
            side = "ex" if entry["seat"] % 2 == mirror else "def"
            completed = entry["completed"]
            if (entry["side"] != side or entry["evaluated"] is not True or entry["fallback_reason"] is not None
                    or type(entry["worlds"]) is not int or entry["worlds"] != 64
                    or type(completed) is not int
                    or completed not in ((16, 64) if arm == "optimized_one" and side == "ex" else (64,))):
                raise ValueError(f"{arm}: incomplete or faulted declaration")
            errors = readout._site_reasons(arm, "declare", entry["receipt"],
                                           side == "ex" and arm != "incumbent", unified_model=model)
            if errors:
                raise ValueError(errors[0])
            admitted.append(side)
        gaps, details = row["card_gaps"], row["declare_details"]
        trace = row["declare_comparison"]
        secs = [call["seconds"] for call in details]
        calls = row["declare_calls"]
        wall = row["admitted_wall"]
        deal_total = row["first_card_to_declare_close"]
        if (len(gaps) != 99 or len(details) != len(calls) or len(trace) != len(calls)
                or len(wall) != len(admitted)
                or any(not readout._timing(value) for value in (*gaps, *secs, *wall, deal_total))
                or sum(gaps) > deal_total
                or any(choice[0] != i or detail["call"] != i or detail["seat"] != call[1]
                       or detail["final"] != call[2]
                       for i, (choice, detail, call) in enumerate(zip(trace, details, calls, strict=True)))):
            raise ValueError(f"{arm}: incomplete or inconsistent paced-room timing")
        timings[arm]["admitted"].extend(seconds for side, seconds in zip(admitted, wall, strict=True)
                                        if side == "ex")
        timings[arm]["card_gap"].extend(gaps)
        timings[arm]["longest_gap"].append(max(gaps))
        timings[arm]["deal_total"].append(deal_total)
        timings[arm]["declare_total"].append(sum(wall) + sum(
            secs[index] for index, call in enumerate(calls) if not call[3]))
        lanes[arm][seed, mirror] = row
    expected = {(seed, mirror) for seed in range(seed0 + start, seed0 + start + count) for mirror in (0, 1)}
    if not expected or any(set(rows) != expected or not timings[arm]["admitted"] for arm, rows in lanes.items()):
        raise ValueError("timing reservation is incomplete or lacks admitted calls")
    for seed in range(seed0 + start, seed0 + start + count):
        keys = {lanes[arm][seed, mirror]["deal_key"] for arm in ARMS for mirror in (0, 1)}
        if len(keys) != 1 or not re.fullmatch(r"deck:[a-f0-9]{64}", next(iter(keys))):
            raise ValueError("timing arms and mirrors do not share the reserved deck")
    timing_report = {arm: {metric: readout.latency(values) for metric, values in samples.items()}
                     for arm, samples in timings.items()}
    comparison = dict(matched=0, changed=0, unmatched=0)
    for key in sorted(expected):
        candidate, full = (lanes[arm][key] for arm in ("optimized_one", "full_w64"))
        for one, w64, call, other in zip(candidate["declare_comparison"], full["declare_comparison"],
                                         candidate["declare_calls"], full["declare_calls"], strict=True):
            if not (call[3] or other[3]) or call[1] % 2 != key[1]:
                continue
            if call[1:3] != other[1:3] or not one[1] or one[1] != w64[1]:
                comparison["unmatched"] += 1
            else:
                comparison["matched"] += 1
                comparison["changed"] += int(one[2] != w64[2])
    if not comparison["matched"]:
        raise ValueError("no matched full-W64 declaration opportunities")
    candidate = timing_report["optimized_one"]
    r55 = timing_report["incumbent"]
    pace_deltas = {metric: candidate[metric]["p99"] - r55[metric]["p99"]
                   for metric in ("card_gap", "longest_gap", "deal_total")}
    enough = candidate["admitted"]["n"] >= 1000
    return dict(timing=timing_report, agreement_vs_full_w64=comparison,
                faults=dict(incomplete=0, fallbacks=0, abandons=0),
                sufficient_sample=enough, p99_delta_vs_r55_seconds=pace_deltas,
                clears_150ms=enough and candidate["admitted"]["p99"] <= TARGET_SECONDS,
                keeps_r55_deal_pace=enough and all(delta <= 0 for delta in pace_deltas.values())
                and candidate["longest_gap"]["p99"] <= CARD_GAP_SECONDS)


def main():
    from dev.bd_declare_speed.declare_duel import _read_rt5_a_pair

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", required=True)
    parser.add_argument("--inputs", type=Path, action="append", required=True)
    parser.add_argument("--rt5-pair", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--seed0", type=int, required=True)
    parser.add_argument("--start-index", type=int, default=0)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if (sys.platform != "linux" or os.environ.get("FLY_APP_NAME") != args.app
            or not os.environ.get("FLY_MACHINE_ID") or len(os.sched_getaffinity(0)) != 1):
        parser.error("expected the assigned isolated one-CPU Fly machine")
    if (not fast.is_active() or _gelu_float32 is None or rules_profile.active() != rules_profile.DEFAULT
            or timing.srv.DEAL_DELAY != 0.2):
        parser.error("expected the compiled room runtime and its served cadence")
    if args.seed0 < 0 or args.start_index < 0 or args.count <= 0:
        parser.error("expected a nonempty nonnegative timing span")
    sides = build_sides(args.inputs, _read_rt5_a_pair(args.rt5_pair))
    hold = args.scratch / "launcher.HOLD"

    async def capture():
        with args.out.open("x") as out:
            async for row in collect(sides, args.seed0, args.count, args.scratch, hold,
                                     start=args.start_index):
                print(json.dumps(row, allow_nan=False), file=out, flush=True)

    asyncio.run(capture())
    if hold.exists() or hold.is_symlink():
        raise ValueError("HOLD before timing summary")
    with args.out.open() as tape:
        report = summarize(map(json.loads, tape), sides, args.seed0, args.count, start=args.start_index)
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
