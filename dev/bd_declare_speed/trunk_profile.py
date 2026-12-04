"""Matched adaptive declare timing on pinned RT5 A, including the full deal path."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
from pathlib import Path
from time import perf_counter

import numpy as np

from dev.bd_declare_speed.bot import wrap_with_fast_declare
from dev.bd_declare_speed.screen import arm_config
from shengji.ai.belief_numpy import decision_inputs
from shengji.ai.unified_numpy import _gelu_float32
from shengji.engine import fast, rules_profile

MIN_ADMITTED = 1000
ULTRA_ARMS = ("adaptive", "optimized")
FLY_CONTROL_ARMS = ("full_w64", "optimized_one", "optimized")


def _run_deal(bots, seed, seed0, model, *, adaptive=True):
    from dev.bd_declare_speed.declare_duel import _start_round_for
    from dev.s170 import site_evidence

    rnd, _ = _start_round_for(seed, seed0)
    choices, admitted_ms = [], []
    faults = dict(incomplete=0, fallback=0, abandon=0, scorer=0)
    total_ms = 0.0
    stage2_calls = 0

    def declare(seat, final):
        nonlocal total_ms, stage2_calls
        bot = bots[seat]
        _, admitted = bot.declare_gate(rnd, seat, final=final)
        telemetry = getattr(bot, "_fd_totals", None) or {}
        counts = tuple(telemetry.get(key, 0) for key in ("early_stopped", "stage2_runs", "unified_errors"))
        start = perf_counter()
        cards = bot.decide_declare(rnd, seat, final=final)
        ms = (perf_counter() - start) * 1000
        total_ms += ms
        record = bot.last_declare_record
        if admitted:
            admitted_ms.append(ms)
            if not isinstance(record, dict):
                faults["incomplete"] += 1
            else:
                after = getattr(bot, "_fd_totals", None) or {}
                early = after.get("early_stopped", 0) - counts[0]
                late = after.get("stage2_runs", 0) - counts[1]
                stage2_calls += late
                complete = record.get("worlds_completed")
                worlds = record.get("worlds")
                outcomes = record.get("outcome_means")
                valid_worlds = type(complete) is int and complete == (16 if early else 64)
                valid_stage = not adaptive or early + late == 1 or (
                    not (early or late) and len(outcomes or ()) == 1)
                faults["incomplete"] += int(record.get("evaluated") is not True or worlds != 64
                                            or not valid_worlds or not valid_stage)
                faults["fallback"] += int(record.get("fallback_reason") is not None
                                          or bool(record.get("leaf_first_trick_fallbacks"))
                                          or bool((record.get("pass_worlds") or {}).get("fallbacks")))
                faults["abandon"] += int(record.get("evaluated") is False)
                value = record.get("unified_value") or {}
                bad_scorer = (value.get("package") != model or value.get("error") is not None
                              or not value.get("rows") or after.get("unified_errors", 0) != counts[2])
                if not adaptive:
                    try:
                        site_evidence.validate(site_evidence.project("declare", record), "declare",
                                               enabled=True, unified_model=model)
                    except (ValueError, KeyError, TypeError):
                        bad_scorer = True
                faults["scorer"] += int(bad_scorer)
        elif record is not None:
            faults["incomplete"] += 1
        choices.append((seat, final, admitted, tuple(sorted(cards or ()))))
        if cards:
            rnd.declare(seat, cards)

    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        declare(seat, False)
    for seat in range(4):
        declare(seat, True)
    rnd.finalize_declare()
    return dict(choices=choices, banker=rnd.banker, admitted_ms=admitted_ms,
                total_ms=total_ms, stage2_calls=stage2_calls, faults=faults)


def compare(side, seed0, deals, project_all, *, arms=ULTRA_ARMS):
    from dev.s175.screen_duel import duel

    cfg = arm_config("early_stop_w16")
    model = side.env["SHENGJI_PV_UNIFIED_SHA256"][:8]
    rows = []
    for seed in range(seed0, seed0 + deals):
        pair = {}
        index = seed - seed0
        rotation = index % len(arms)
        order = arms[rotation:] + arms[:rotation]
        if len(arms) > 2 and (index // len(arms)) % 2:
            order = order[::-1]
        for arm in order:
            adaptive = arm != "full_w64"
            bots = [side.make(duel.seat_seed(seed, seat)) for seat in range(4)]
            if adaptive:
                bots = [wrap_with_fast_declare(bot, cfg) for bot in bots]
            for bot in bots:
                if arm == "adaptive":
                    bot.unified_declare_projection = {"first_lead_inputs": partial(
                        decision_inputs, reuse_card_features=False)}
                elif arm == "optimized":
                    bot.unified_declare_projection = {"first_lead_map": project_all}
            pair[arm] = _run_deal(bots, seed, seed0, model, adaptive=adaptive)
        rows.append(dict(seed=seed, **pair))
    return rows


def summarize(rows, arm_names=ULTRA_ARMS):
    arms = {}
    for arm in arm_names:
        calls = [ms for row in rows for ms in row[arm]["admitted_ms"]]
        if not calls:
            raise ValueError(f"{arm}: no admitted declarations")
        totals = [row[arm]["total_ms"] for row in rows]
        arms[arm] = dict(admitted_calls=len(calls),
                         stage2_calls=sum(row[arm]["stage2_calls"] for row in rows),
                         admitted_ms=np.quantile(calls, [0.5, 0.9, 0.99]).tolist(),
                         per_round_total_ms=np.quantile(totals, [0.5, 0.9, 0.99]).tolist(),
                         faults={key: sum(row[arm]["faults"][key] for row in rows)
                                 for key in rows[0][arm]["faults"]})
    reference = "adaptive" if arm_names == ULTRA_ARMS else "optimized_one"
    matched = sum(row[reference]["choices"] == row["optimized"]["choices"]
                  and row[reference]["banker"] == row["optimized"]["banker"] for row in rows)
    valid = matched == len(rows) and all(not any(arm["faults"].values()) for arm in arms.values())
    enough_calls = all(arm["admitted_calls"] >= MIN_ADMITTED
                       and (name == "full_w64" or arm["stage2_calls"] > 0)
                       for name, arm in arms.items())
    timing_arm = "optimized_one" if "full_w64" in arms else "optimized"
    result = dict(deals=len(rows), matched_deals=matched, valid=valid, arms=arms,
                  min_admitted_calls=MIN_ADMITTED, sufficient_sample=enough_calls,
                  clears_150ms=valid and enough_calls and arms[timing_arm]["admitted_ms"][2] <= 150)
    if "full_w64" in arms:
        matched_calls = agreement_calls = 0
        for row in rows:
            for one, w64 in zip(row[reference]["choices"], row["full_w64"]["choices"], strict=True):
                if one[:2] != w64[:2]:
                    raise ValueError("declare opportunity schedule differs across matched deals")
                if one[2] and w64[2]:
                    matched_calls += 1
                    agreement_calls += int(one[3] == w64[3])
                if one[3] != w64[3]:
                    break
        result["agreement_vs_full_w64"] = dict(
            matched_admitted_calls_through_first_difference=matched_calls,
            agreed_admitted_calls_through_first_difference=agreement_calls,
            matched_deals=sum(row[reference]["choices"] == row["full_w64"]["choices"]
                              and row[reference]["banker"] == row["full_w64"]["banker"] for row in rows),
            matched_bankers=sum(row[reference]["banker"] == row["full_w64"]["banker"] for row in rows),
        )
    return result


def main():
    from dev.bd_declare_speed.declare_duel import _bd64_baseline

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rt5-pair", type=Path, required=True)
    parser.add_argument("--packages", type=Path, action="append", required=True)
    parser.add_argument("--start", type=int, required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--fly-controls", action="store_true",
                        help="compare full W64 and the one- and two-worker optimized arms")
    args = parser.parse_args()
    if args.count <= 0:
        parser.error("--count must be positive")
    if not fast.activate() or _gelu_float32 is None:
        parser.error("current compiled engine and first-lead GELU required")
    if rules_profile.active() != rules_profile.DEFAULT:
        parser.error("default rules profile required")
    side = _bd64_baseline(args.packages, args.rt5_pair)
    arms = FLY_CONTROL_ARMS if args.fly_controls else ULTRA_ARMS
    with args.out.open("x") as out, ThreadPoolExecutor(max_workers=2) as executor:
        rows = compare(side, args.start, args.count, executor.map, arms=arms)
        report = summarize(rows, arms)
        json.dump(dict(report=report, rows=rows), out, allow_nan=False)
    print(json.dumps(report))
    if not report["valid"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
