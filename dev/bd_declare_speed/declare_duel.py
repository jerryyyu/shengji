"""Profile and run paired Mini DEV duels for Fast-Declare BD speedups."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import time

import numpy as np

from dev.bd_declare_speed.bot import wrap_with_fast_declare
from dev.bd_declare_speed.screen import (
    ARMS,
    SCHEMA,
    FastDeclareConfig,
    arm_config,
    load_bd64_policy,
    validate_tape_identity,
)
from dev.s170 import site_evidence
from dev.s175 import screen_duel
from dev.s198 import role_replacements as matched
from shengji import releases, seeds
from shengji.engine import fast, rules_profile
from shengji.engine.game import Game
from shengji.eval import served_config
from shengji.train.seed_clearance import key_for_seed

RT5_A_UNIFIED_SHA256 = "d87eed7e92acc9b17ed1743a47ef282218bd10cd86e19f44c186a2e38ed8456f"
RT5_A_BELIEF_SHA256 = "1885595cebbb370409bbec7484e8f2690b769b26b8e9041693e72267aa89fb41"
DEALS = 1_000
PLAY_CAP = 300
MIN_MEAN = -0.005
MIN_LB80 = -0.015
# Tied directly to the Fly BD tail-latency blocker (0.63-0.97 s vs <= 0.60 s deal smoothness).
MAX_DECLARE_P90_RATIO = 0.62
MAX_PLAY_P90_GAP = 0.5
_TELEMETRY = (
    "declare_calls",
    "evaluated",
    "event_skipped",
    "early_stopped",
    "stage2_runs",
    "pruned_outcomes",
    "worlds_scored",
    "worlds_saved",
    "leaves_scored",
    "leaves_saved",
    "unified_rows",
    "unified_trunk_forwards",
    "unified_errors",
    "fallbacks",
)


def _read_rt5_a_pair(path):
    pair = json.loads(path.read_bytes())
    if (not isinstance(pair, dict) or pair.keys() != screen_duel.PAIR_KEYS
            or pair["SHENGJI_PV_UNIFIED_SHA256"] != RT5_A_UNIFIED_SHA256
            or pair["SHENGJI_PV_BELIEF_SHA256"] != RT5_A_BELIEF_SHA256):
        raise ValueError("expected the exact RT5 A unified and belief serving packages")
    return pair


def _bd64_baseline(directories, rt5_pair=None):
    manifest = releases.load(55)
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, Path(directory).resolve()))
    if set(paths) != set(manifest["packages"]):
        missing = sorted(set(manifest["packages"]) - set(paths))
        raise ValueError(f"all pinned R55 packages must be available locally; missing {missing}")
    env = releases.local_env(manifest, paths)
    if rt5_pair is not None:
        env.update(_read_rt5_a_pair(rt5_pair))
    env = served_config.apply_overrides(env, ("ubv", "udv"))
    env["SHENGJI_BOT"] = served_config.registry_name(env)
    side = screen_duel.duel.Side(env)
    probe = side.make(0)
    if probe.serving_budget_seconds != 3:
        raise ValueError("BD64 fast-declare harness requires R55's 3-second serving budget")
    if not getattr(probe, "value_declare", False) or getattr(probe, "value_declare_worlds", None) != 64:
        raise ValueError("BD64 baseline must enable 64-world value declarations")
    if set(getattr(probe, "unified_sites", ())) != {"bury", "declare"}:
        raise ValueError("BD64 baseline must enable unified bury and declare value sites")
    return side


def _candidate_name(baseline, arm):
    return f"{baseline}+fd-{arm}"


class Candidate:
    def __init__(self, baseline, arm: str):
        self.baseline = baseline
        self.env = baseline.env
        self.arm = arm
        self.bots = []

    def make(self, seed: int):
        bot = wrap_with_fast_declare(self.baseline.make(seed), arm_config(self.arm))
        bot.policy_name = _candidate_name(bot.policy_name, self.arm)
        self.bots.append(bot)
        return bot

    def telemetry(self) -> dict[str, int]:
        return {
            key: sum(int((bot._fd_totals or {}).get(key, 0)) for bot in self.bots)
            for key in _TELEMETRY
        }


def _row(arm: str, seed: int, start: int, baseline, policy):
    candidate = Candidate(baseline, arm)
    mirrors = screen_duel.duel.play_deal(
        seed, start, baseline, candidate, PLAY_CAP, record_tricks=True, record_deal=True
    )
    return {
        "schema": SCHEMA,
        "arm": arm,
        "arm_config": asdict(arm_config(arm)),
        "seed": seed,
        "seed0": start,
        "mirrors": mirrors,
        "release_sha256": policy["manifest_sha256"],
        "candidate": candidate.telemetry(),
    }


def _validate_mirror(mirror, where: str, arm: str, seed: int, seed0: int, policy: dict, cfg: FastDeclareConfig):
    common = screen_duel.readout
    kind, rank, fixed = screen_duel.duel.round_plan(seed - seed0)
    if (
        not isinstance(mirror, dict)
        or mirror.get("mirror") not in (0, 1)
        or mirror.get("ex_team") != mirror["mirror"]
        or (mirror.get("round_kind"), mirror.get("trump_rank"), mirror.get("planned_banker")) != (kind, rank, fixed)
        or type(mirror.get("planned_banker")) is not type(fixed)
        or (fixed is not None and mirror.get("banker") != fixed)
    ):
        raise ValueError(f"{where}: round metadata differs from paired plan")
    if mirror.get("names") != {"ex": _candidate_name(policy["bot_name"], arm), "def": policy["bot_name"]}:
        raise ValueError(f"{where}: policy names differ from pinned BD64")
    if mirror.get("declare_worlds") != {"ex": policy["declare_worlds"], "def": policy["declare_worlds"]}:
        raise ValueError(f"{where}: configured declare worlds differ from BD64")
    if mirror.get("deal_key") != key_for_seed(seed):
        raise ValueError(f"{where}: deal differs from the reserved generator")
    if mirror.get("play_cap") != PLAY_CAP:
        raise ValueError(f"{where}: wrong play cap")

    screen_duel._validate_score(mirror, where)
    checks = common._declare_accounting(where, mirror)
    if checks:
        raise ValueError("; ".join(checks))

    bury = mirror.get("bury")
    if not isinstance(bury, dict) or not common._timing(bury.get("seconds")) or bury.get("fallback_reason") is not None:
        raise ValueError(f"{where}: invalid bury completion")
    site_evidence.validate(bury["receipt"], "bury", enabled=True, unified_model=policy["unified_model"])

    ex_declares = 0
    for declare in mirror["declares"]:
        side = "ex" if declare["seat"] % 2 == mirror["ex_team"] else "def"
        if (
            declare.get("side") != side
            or declare.get("evaluated") is not True
            or declare.get("fallback_reason") is not None
            or not common._timing(declare.get("seconds"))
            or declare.get("worlds") != policy["declare_worlds"]
        ):
            raise ValueError(f"{where}: invalid declaration completion on side {side}")
        if side == "def":
            if declare.get("completed") != policy["declare_worlds"]:
                raise ValueError(f"{where}: BD64 control declaration did not complete all worlds")
            site_evidence.validate(declare["receipt"], "declare", enabled=True, unified_model=policy["unified_model"])
        else:
            ex_declares += 1
            if declare.get("completed") not in (cfg.screen_worlds, policy["declare_worlds"]):
                raise ValueError(f"{where}: candidate declaration completed unexpected world count")

    wall, cap = mirror.get("play_wall"), mirror.get("play_cap")
    if not common._timing(wall) or not common._timing(cap) or wall > cap:
        raise ValueError(f"{where}: malformed play wall or cap")
    plays = []
    for side, status, worlds, belief, seconds in mirror["plays"]:
        if status != "search" or type(belief) is not int or belief != 0 or not common._timing(seconds):
            raise ValueError(f"{where}: incomplete play or belief fallback on side {side}")
        plays.append((side, status, worlds))
    result = common.va.worlds_delivered(plays, {"ex": policy["play_worlds"], "def": policy["play_worlds"]})
    if result["verdict"] != common.va.VALID:
        raise ValueError(f"{where}: {result['reasons']}")
    return ex_declares


def _validate(row, arm: str, seed: int, seed0: int, policy: dict):
    cfg = arm_config(arm)
    validate_tape_identity(row, arm, seed, seed0, policy)
    mirrors = row.get("mirrors")
    if not isinstance(mirrors, list) or len(mirrors) != 2 or [m.get("mirror") for m in mirrors] != [0, 1]:
        raise ValueError(f"seed {seed}: expected mirrors [0, 1]")
    ex_declares = 0
    for mirror in mirrors:
        ex_declares += _validate_mirror(mirror, f"seed {seed} mirror {mirror['mirror']}", arm, seed, seed0, policy, cfg)

    telemetry = row.get("candidate")
    if (
        not isinstance(telemetry, dict)
        or set(telemetry) != set(_TELEMETRY)
        or any(type(v) is not int or v < 0 for v in telemetry.values())
        or telemetry["fallbacks"]
        or telemetry["unified_errors"]
        or telemetry["evaluated"] != ex_declares
        or telemetry["early_stopped"] + telemetry["stage2_runs"] > telemetry["evaluated"]
        or telemetry["unified_rows"] != telemetry["leaves_scored"]
        or (arm == "early_stop_w16" and telemetry["event_skipped"])
    ):
        raise ValueError(f"seed {seed}: invalid fast-declare telemetry or fault evidence")
    return mirrors


def summarize(slots, arm: str, seed0: int, deals: int, policy: dict):
    deltas = []
    def_play, ex_play = [], []
    def_decl, ex_decl = [], []
    totals = {key: 0 for key in _TELEMETRY}
    for seed, row in zip(range(seed0, seed0 + deals), slots, strict=True):
        mirrors = _validate(row, arm, seed, seed0, policy)
        deltas.append(sum(mirror["ex_levels"] for mirror in mirrors) / 2.0)
        for mirror in mirrors:
            for side, _, _, _, seconds in mirror["plays"]:
                (ex_play if side == "ex" else def_play).append(seconds)
            for decl in mirror["declares"]:
                (ex_decl if decl["side"] == "ex" else def_decl).append(decl["seconds"])
        for key in _TELEMETRY:
            totals[key] += row["candidate"][key]
    if not totals["evaluated"] or not (totals["early_stopped"] or totals["stage2_runs"]):
        raise ValueError("candidate did not exercise two-stage declaration screening")
    if arm == "early_stop_w16_gated" and not totals["event_skipped"]:
        raise ValueError("early_stop_w16_gated did not exercise event-driven mid-deal gating")

    levels = screen_duel.readout.boot(deltas)
    def_play_p90, ex_play_p90 = [float(np.quantile(s, 0.9)) for s in (def_play, ex_play)]
    def_decl_total = float(sum(def_decl))
    ex_decl_total = float(sum(ex_decl))
    def_decl_p50 = float(np.quantile(def_decl, 0.5)) if def_decl else 0.0
    ex_decl_p50 = float(np.quantile(ex_decl, 0.5)) if ex_decl else 0.0
    def_decl_p90 = float(np.quantile(def_decl, 0.9)) if def_decl else 0.0
    ex_decl_p90 = float(np.quantile(ex_decl, 0.9)) if ex_decl else 0.0
    def_decl_p99 = float(np.quantile(def_decl, 0.99)) if def_decl else 0.0
    ex_decl_p99 = float(np.quantile(ex_decl, 0.99)) if ex_decl else 0.0
    speedup = (def_decl_total / ex_decl_total) if ex_decl_total > 0 else float("inf")
    p90_ratio = (ex_decl_p90 / def_decl_p90) if def_decl_p90 > 0 else 0.0
    passed = (
        levels["mean"] >= MIN_MEAN
        and levels["lb80"] >= MIN_LB80
        and p90_ratio <= MAX_DECLARE_P90_RATIO
        and ex_play_p90 <= def_play_p90 + MAX_PLAY_P90_GAP
    )
    return {
        "arm": arm,
        "deals": deals,
        "levels": levels,
        "play_p90_seconds": {"def": def_play_p90, "ex": ex_play_p90},
        "declare_latency": {
            "def_calls": len(def_decl),
            "ex_calls": len(ex_decl),
            "def_total_seconds": def_decl_total,
            "ex_total_seconds": ex_decl_total,
            "total_speedup": speedup,
            "def_p50_seconds": def_decl_p50,
            "ex_p50_seconds": ex_decl_p50,
            "def_p90_seconds": def_decl_p90,
            "ex_p90_seconds": ex_decl_p90,
            "p90_ratio": p90_ratio,
            "def_p99_seconds": def_decl_p99,
            "ex_p99_seconds": ex_decl_p99,
        },
        "telemetry": totals,
        "dev_pass": passed if deals == DEALS else None,
    }


def _norm_cards(cards):
    return None if cards is None else tuple(sorted(cards))


def _start_round_for(seed: int, seed0: int):
    kind, rank, fixed = screen_duel.duel.round_plan(seed - seed0)
    if kind == "first":
        game = Game(random.Random(seed))
    else:
        game = screen_duel.duel._game_factory_for(rank, fixed)(random.Random(seed))
    return game.start_round(), kind


def _check_profile_declare(bot, admitted: bool, where: str, screen_worlds: int | None = None):
    record = bot.last_declare_record
    if not admitted:
        if record is not None:
            raise ValueError(f"{where}: unexpected declaration record after a skip")
        return
    worlds = bot.value_declare_worlds
    if (not isinstance(record, dict) or record.get("evaluated") is not True
            or record.get("fallback_reason") is not None or record.get("worlds") != worlds
            or record.get("worlds_completed") not in (worlds, screen_worlds)
            or type(record.get("worlds_completed")) is not int):
        raise ValueError(f"{where}: incomplete declaration: {record}")
    model = bot.unified_value_model.package_sha256[:8]
    if screen_worlds is None:
        site_evidence.validate(site_evidence.project("declare", record), "declare",
                               enabled=True, unified_model=model)
    else:
        value = record.get("unified_value")
        if (not isinstance(value, dict) or value.get("package") != model
                or value.get("error") is not None):
            raise ValueError(f"{where}: incomplete unified scoring")


def profile_deals(arm: str, seed0: int, count: int, baseline) -> dict:
    """Measure matched-state declaration agreement, end-of-deal parity, and wall-clock speedup."""
    cfg = arm_config(arm)
    bd_ms: list[float] = []
    cand_ms: list[float] = []
    cand_eval_ms: list[float] = []
    matched_calls = 0
    matched_agreed = 0
    skipped_calls = 0
    skipped_agreed = 0
    evaluated_calls = 0
    evaluated_agreed = 0
    deal_banker_agreed = 0
    deal_decl_agreed = 0
    totals = {key: 0 for key in _TELEMETRY}

    with served_config.process_env(baseline.env):
        for offset in range(count):
            seed = seed0 + offset
            bd_bots = [baseline.make(screen_duel.duel.seat_seed(seed, s)) for s in range(4)]
            cand_shadow = [wrap_with_fast_declare(baseline.make(screen_duel.duel.seat_seed(seed, s)), cfg) for s in range(4)]

            # Pass 1: walk the exact BD64 deal trajectory and compare both bots at every admitted call,
            # alternating which bot runs first on each call to avoid warm-cache timing bias.
            rnd, _ = _start_round_for(seed, seed0)

            def _compare_call(seat: int, final: bool):
                nonlocal matched_calls, matched_agreed, skipped_calls, skipped_agreed
                nonlocal evaluated_calls, evaluated_agreed
                base = bd_bots[seat]
                candidate = cand_shadow[seat]
                _, admitted = base.declare_gate(rnd, seat, final=final)
                if not admitted:
                    cards = base.decide_declare(rnd, seat, final=final)
                    _check_profile_declare(base, False, f"baseline deal {seed} seat {seat}")
                    return cards
                _, candidate_admitted = candidate.declare_gate(rnd, seat, final=final)
                if not candidate_admitted and (not cfg.event_gate or final):
                    raise ValueError(f"matched candidate deal {seed} seat {seat}: unexpected skip")
                cand_first = (matched_calls % 2) == 1
                if cand_first:
                    t1 = time.perf_counter()
                    cand_cards = candidate.decide_declare(rnd, seat, final=final)
                    t_cand = (time.perf_counter() - t1) * 1000.0
                    t0 = time.perf_counter()
                    bd_cards = base.decide_declare(rnd, seat, final=final)
                    t_bd = (time.perf_counter() - t0) * 1000.0
                else:
                    t0 = time.perf_counter()
                    bd_cards = base.decide_declare(rnd, seat, final=final)
                    t_bd = (time.perf_counter() - t0) * 1000.0
                    t1 = time.perf_counter()
                    cand_cards = candidate.decide_declare(rnd, seat, final=final)
                    t_cand = (time.perf_counter() - t1) * 1000.0
                _check_profile_declare(base, True, f"baseline deal {seed} seat {seat}")
                _check_profile_declare(candidate, candidate_admitted,
                                       f"matched candidate deal {seed} seat {seat}", cfg.screen_worlds)
                bd_ms.append(t_bd)
                cand_ms.append(t_cand)
                matched_calls += 1
                agree = _norm_cards(bd_cards) == _norm_cards(cand_cards)
                matched_agreed += int(agree)
                if not candidate_admitted:
                    skipped_calls += 1
                    skipped_agreed += int(agree)
                else:
                    evaluated_calls += 1
                    evaluated_agreed += int(agree)
                    cand_eval_ms.append(t_cand)
                return bd_cards

            while rnd.phase == "deal":
                seat, _, _ = rnd.deal_next()
                bd_cards = _compare_call(seat, False)
                if bd_cards:
                    rnd.declare(seat, bd_cards)
            for seat in range(4):
                bd_cards = _compare_call(seat, True)
                if bd_cards:
                    rnd.declare(seat, bd_cards)
            rnd.finalize_declare()
            bd_final = (rnd.banker, rnd.trump_suit, None if rnd.declaration is None else tuple(sorted(rnd.declaration["cards"])))

            for bot in cand_shadow:
                for key in _TELEMETRY:
                    totals[key] += int((bot._fd_totals or {}).get(key, 0))

            # Pass 2: run the deal end-to-end with 4 candidate bots to measure deal-level parity.
            cand_bots = [wrap_with_fast_declare(baseline.make(screen_duel.duel.seat_seed(seed, s)), cfg) for s in range(4)]
            rnd_c, _ = _start_round_for(seed, seed0)

            def _candidate_call(seat: int, final: bool):
                bot = cand_bots[seat]
                _, admitted = bot.declare_gate(rnd_c, seat, final=final)
                cards = bot.decide_declare(rnd_c, seat, final=final)
                _check_profile_declare(bot, admitted, f"end-to-end candidate deal {seed} seat {seat}",
                                       cfg.screen_worlds)
                return cards

            while rnd_c.phase == "deal":
                seat, _, _ = rnd_c.deal_next()
                cards = _candidate_call(seat, False)
                if cards:
                    rnd_c.declare(seat, cards)
            for seat in range(4):
                cards = _candidate_call(seat, True)
                if cards:
                    rnd_c.declare(seat, cards)
            rnd_c.finalize_declare()
            cand_final = (rnd_c.banker, rnd_c.trump_suit, None if rnd_c.declaration is None else tuple(sorted(rnd_c.declaration["cards"])))
            deal_banker_agreed += int(bd_final[0] == cand_final[0])
            deal_decl_agreed += int(bd_final == cand_final)
            for bot in cand_bots:
                telemetry = bot._fd_totals or {}
                if telemetry.get("fallbacks") or telemetry.get("unified_errors"):
                    raise ValueError(f"end-to-end candidate deal {seed}: declaration scorer fault")

    if totals["fallbacks"] or totals["unified_errors"]:
        raise ValueError(f"profile encountered faults: fallbacks={totals['fallbacks']}, unified_errors={totals['unified_errors']}")
    if not evaluated_calls:
        raise ValueError("profile observed no matched declaration evaluations")

    bd_total_ms = float(sum(bd_ms))
    cand_total_ms = float(sum(cand_ms))
    leaves_total = totals["leaves_scored"] + totals["leaves_saved"]
    worlds_total = totals["worlds_scored"] + totals["worlds_saved"]
    return {
        "arm": arm,
        "deals": count,
        "seed0": seed0,
        "matched_calls": matched_calls,
        "matched_agreement_rate": (matched_agreed / matched_calls) if matched_calls else 1.0,
        "evaluated_calls": evaluated_calls,
        "evaluated_agreement_rate": (evaluated_agreed / evaluated_calls) if evaluated_calls else 1.0,
        "skipped_calls": skipped_calls,
        "skipped_agreement_rate": (skipped_agreed / skipped_calls) if skipped_calls else 1.0,
        "deal_banker_agreement_rate": deal_banker_agreed / count if count else 1.0,
        "deal_final_declaration_agreement_rate": deal_decl_agreed / count if count else 1.0,
        "bd64_ms": {
            "total": bd_total_ms,
            "p50": float(np.quantile(bd_ms, 0.5)) if bd_ms else 0.0,
            "p90": float(np.quantile(bd_ms, 0.9)) if bd_ms else 0.0,
            "p99": float(np.quantile(bd_ms, 0.99)) if bd_ms else 0.0,
        },
        "candidate_ms": {
            "total": cand_total_ms,
            "p50": float(np.quantile(cand_ms, 0.5)) if cand_ms else 0.0,
            "p90": float(np.quantile(cand_ms, 0.9)) if cand_ms else 0.0,
            "p99": float(np.quantile(cand_ms, 0.99)) if cand_ms else 0.0,
            "eval_only_p50": float(np.quantile(cand_eval_ms, 0.5)) if cand_eval_ms else 0.0,
            "eval_only_p90": float(np.quantile(cand_eval_ms, 0.9)) if cand_eval_ms else 0.0,
        },
        "total_speedup": (bd_total_ms / cand_total_ms) if cand_total_ms > 0 else float("inf"),
        "worlds_saved_rate": (totals["worlds_saved"] / worlds_total) if worlds_total else 0.0,
        "leaves_saved_rate": (totals["leaves_saved"] / leaves_total) if leaves_total else 0.0,
        "telemetry": totals,
    }


def capture(arm: str, seed0: int, start: int, count: int, baseline, policy: dict, out: Path):
    with out.open("xb") as tape:
        for seed in range(start, start + count):
            row = _row(arm, seed, seed0, baseline, policy)
            _validate(row, arm, seed, seed0, policy)
            tape.write((json.dumps(row, allow_nan=False, sort_keys=True) + "\n").encode())
            tape.flush()
            os.fsync(tape.fileno())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("mode", choices=("profile", "capture", "read"))
    parser.add_argument("--arm", choices=ARMS, required=True)
    parser.add_argument("--reservation")
    parser.add_argument("--registry", type=Path, default=seeds.DEFAULT_REGISTRY)
    parser.add_argument("--start", type=int)
    parser.add_argument("--count", type=int)
    parser.add_argument("--packages", type=Path, action="append", default=[])
    parser.add_argument("--out", type=Path)
    parser.add_argument("--tapes", type=Path, nargs="+")
    parser.add_argument("--require-compiled", action="store_true")
    parser.add_argument("--rt5-pair", type=Path, help="pinned RT5 pair JSON for profile mode")
    args = parser.parse_args(argv)

    if args.rt5_pair is not None and args.mode != "profile":
        parser.error("RT5 adaptive declare currently supports profile mode only")
    if args.mode in ("profile", "capture"):
        if args.require_compiled and not fast.activate():
            raise SystemExit("compiled engine required for timing and capture")
        if rules_profile.active() != rules_profile.DEFAULT:
            raise SystemExit("default rules profile required")
        baseline = _bd64_baseline(args.packages, args.rt5_pair)

    if args.mode == "profile":
        seed0 = 0 if args.start is None else args.start
        count = 20 if args.count is None else args.count
        report = profile_deals(args.arm, seed0, count, baseline)
        report["baseline_name"] = baseline.name
        report["unified_sha256"] = baseline.env["SHENGJI_PV_UNIFIED_SHA256"]
        print(json.dumps(report, indent=2, sort_keys=True))
        return

    if not args.reservation:
        raise SystemExit("--reservation is required for capture and read")
    seed0, clusters = matched.reservation(args.reservation, args.registry)
    policy = load_bd64_policy()
    if args.mode == "capture":
        if args.start is None or args.count is None or args.out is None:
            raise SystemExit("capture requires --start, --count, and --out")
        if args.start < seed0 or args.count < 1 or args.start + args.count > seed0 + clusters:
            raise SystemExit("capture range must lie inside the reserved window")
        capture(args.arm, seed0, args.start, args.count, baseline, policy, args.out)
        return

    if not args.tapes:
        raise SystemExit("read requires --tapes")
    slots = {}
    for tape in args.tapes:
        for line in tape.read_text().splitlines():
            row = json.loads(line)
            seed = row["seed"]
            if seed in slots:
                raise ValueError(f"duplicate seed {seed}")
            slots[seed] = row
    expected = range(seed0, seed0 + clusters)
    if set(slots) != set(expected):
        raise ValueError("tapes do not cover the exact reserved seed window")
    summary = summarize([slots[s] for s in expected], args.arm, seed0, clusters, policy)
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
