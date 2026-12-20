"""Paced three-arm RT5 UDV declaration evidence through the actual room path."""

import argparse
import asyncio
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from time import time_ns
from unittest.mock import patch

import fly_declare_timing as timing
from bd64_timing import rt5_envs
from dev.bd_declare_speed.bot import wrap_with_fast_declare
from dev.bd_declare_speed.rt5_pair import validate_pair
from dev.bd_declare_speed.screen import arm_config
from shengji import seeds
from shengji.ai.unified_numpy import _gelu_float32
from shengji.engine import fast, rules_profile
from shengji.engine.cards import SUITS, make_deck
from shengji.eval import served_config
from shengji.train.seed_clearance import key_for_seed

ARMS = ("incumbent", "full_w64", "optimized_one")
OPTIMIZED_ASYNC_ARM = "async_pool_w64"
ASYNC_ARMS = ("incumbent", "async_r55", "sync_full_w64", "async_full_w64", OPTIMIZED_ASYNC_ARM)
ASYNC_ENABLED = ("async_r55", "async_full_w64", OPTIMIZED_ASYNC_ARM)
W64_UDV_ARMS = ("sync_full_w64", "async_full_w64", OPTIMIZED_ASYNC_ARM)
ASYNC_COMPARISONS = (
    ("async_r55_vs_incumbent", "incumbent", "async_r55"),
    ("async_udv_vs_full_w64", "sync_full_w64", "async_full_w64"),
    ("async_udv_vs_incumbent", "incumbent", "async_full_w64"),
    ("optimized_vs_async_full_w64", "async_full_w64", OPTIMIZED_ASYNC_ARM),
    ("optimized_vs_incumbent", "incumbent", OPTIMIZED_ASYNC_ARM),
)
DECK_CARDS = frozenset(make_deck())
ADAPTIVE_SUFFIX = "-adaptive-w16-w64"
TARGET_SECONDS = 0.150
MIN_ASYNC_ADMISSIONS = 1000
CARD_GAP_SECONDS = 0.800


class AdaptiveSide:
    def __init__(self, full):
        self.full = full
        self.name = full.name + ADAPTIVE_SUFFIX

    def make(self, seed):
        bot = wrap_with_fast_declare(self.full.make(seed), arm_config("early_stop_w16"))
        bot.policy_name = self.name
        return bot


class PreparedPoolSide:
    def __init__(self, full):
        self.full = full
        self.name = full.name + "-declare-pool"

    def make(self, seed):
        bot = self.full.make(seed)
        bot.unified_declare_reuse_world_pool = True
        bot.policy_name = self.name
        return bot


def build_sides(directories, pair):
    incumbent_env, rt5_env = rt5_envs(directories, pair)
    full_env = served_config.apply_overrides(rt5_env, ("udv",))
    full_env["SHENGJI_BOT"] = served_config.registry_name(full_env)
    incumbent = timing.dev.duel.Side(incumbent_env)
    full = timing.dev.duel.Side(full_env)
    return dict(incumbent=incumbent, full_w64=full, optimized_one=AdaptiveSide(full),
                async_pool_w64=PreparedPoolSide(full))


def async_candidate(sides, arm):
    if arm == OPTIMIZED_ASYNC_ARM:
        return sides[arm]
    return sides["full_w64"] if arm in W64_UDV_ARMS else sides["incumbent"]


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
    if not set(ARMS) <= sides.keys() or count < 1 or start < 0:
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


def summarize(records, sides, seed0, count, *, start=0, comparison_arm="optimized_one",
              student_receipt=None):
    """Refuse incomplete or faulted rooms before scoring timing or agreement."""
    readout = timing.dev.readout
    arms = ("incumbent", "full_w64", comparison_arm)
    lanes = {arm: {} for arm in arms}
    optimized_work = {phase: {"w16": 0, "w64": 0} for phase in ("admitted", "final_admitted")}
    timings = {arm: dict(admitted=[], final_admitted=[], card_gap=[], longest_gap=[],
                         declare_total=[], deal_total=[]) for arm in arms}
    incumbent = sides["incumbent"].name
    model = sides["full_w64"].env["SHENGJI_PV_UNIFIED_SHA256"][:8]
    for record in records:
        seed, arm, row = record["seed"], record["arm"], record["row"]
        mirror = row["mirror"]
        student = arm == comparison_arm and student_receipt is not None
        if (not seed0 + start <= seed < seed0 + start + count
                or type(mirror) is not int or mirror not in (0, 1) or row["ex_team"] != mirror
                or row["names"] != {"def": incumbent, "ex": sides[arm].name}
                or row["declare_worlds"] != {"def": 64, "ex": 0 if student else 64}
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
            student_entry = student and side == "ex"
            worlds = 0 if student_entry else 64
            complete_counts = ((16, 64) if arm == "optimized_one" and side == "ex"
                               and not student_entry else (worlds,))
            if (entry["side"] != side or entry["evaluated"] is not True or entry["fallback_reason"] is not None
                    or type(entry["worlds"]) is not int or entry["worlds"] != worlds
                    or type(completed) is not int
                    or completed not in complete_counts):
                raise ValueError(f"{arm}: incomplete or faulted declaration")
            leaf_fallbacks = entry.get("leaf_first_trick_fallbacks")
            if not student_entry and (type(leaf_fallbacks) is not int or leaf_fallbacks != 0):
                raise ValueError(f"{arm}: missing or faulted first-trick evaluation")
            if student_entry:
                if not student_receipt(entry["receipt"]):
                    raise ValueError(f"{arm}: invalid distilled declaration receipt")
            else:
                errors = readout._site_reasons(arm, "declare", entry["receipt"],
                                               side == "ex" and arm != "incumbent", unified_model=model)
                if errors:
                    raise ValueError(errors[0])
            admitted.append((side, entry["final"], completed))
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
        for (side, final, completed), seconds in zip(admitted, wall, strict=True):
            if side != "ex":
                continue
            phase = "final_admitted" if final else "admitted"
            timings[arm][phase].append(seconds)
            if arm == "optimized_one" and not student:
                optimized_work[phase][f"w{completed}"] += 1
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
        keys = {lanes[arm][seed, mirror]["deal_key"] for arm in arms for mirror in (0, 1)}
        if keys != {key_for_seed(seed)}:
            raise ValueError("timing arms and mirrors do not share the reserved deck")
    timing_report = {arm: {metric: readout.latency(values) for metric, values in samples.items()}
                     for arm, samples in timings.items()}
    def compare(other_arm):
        comparison = dict(matched=0, changed=0, unmatched=0)
        for key in sorted(expected):
            candidate, control = (lanes[arm][key] for arm in (comparison_arm, other_arm))
            for one, other_choice, call, other in zip(candidate["declare_comparison"], control["declare_comparison"],
                                                     candidate["declare_calls"], control["declare_calls"], strict=True):
                if not (call[3] or other[3]) or call[1] % 2 != key[1]:
                    continue
                if call[1:3] != other[1:3] or not one[1] or one[1] != other_choice[1]:
                    comparison["unmatched"] += 1
                else:
                    comparison["matched"] += 1
                    comparison["changed"] += int(one[2] != other_choice[2])
        return comparison

    comparison = compare("full_w64")
    if not comparison["matched"]:
        raise ValueError("no matched full-W64 declaration opportunities")
    candidate = timing_report[comparison_arm]
    r55 = timing_report["incumbent"]
    pace_deltas = {metric: candidate[metric]["p99"] - r55[metric]["p99"]
                   for metric in ("card_gap", "longest_gap", "deal_total")}
    enough = candidate["admitted"]["n"] >= 1000
    report = dict(timing=timing_report, agreement_vs_full_w64=comparison,
                faults=dict(incomplete=0, fallbacks=0, abandons=0),
                sufficient_sample=enough, p99_delta_vs_r55_seconds=pace_deltas,
                clears_150ms=enough and candidate["admitted"]["p99"] <= TARGET_SECONDS,
                keeps_r55_deal_pace=enough and all(delta <= 0 for delta in pace_deltas.values())
                and candidate["longest_gap"]["p99"] <= CARD_GAP_SECONDS)
    report["agreement_vs_incumbent"] = compare("incumbent")
    if comparison_arm == "optimized_one" and student_receipt is None:
        report["optimized_world_counts"] = optimized_work
    return report


async def collect_async(sides, seed0, count, scratch, hold, *, start=0):
    if not hasattr(timing.srv, "ASYNC_DEAL_DECLARES"):
        raise ValueError("async pacing collector requires the merged async declare runtime")
    if count < 1 or start < 0:
        raise ValueError("expected a nonempty shard")
    timed = partial(timing.timed_mirror, seed0=seed0, trace_admissions=True)
    incumbent = sides["incumbent"]
    for index in range(start, start + count):
        rotation = index % len(ASYNC_ARMS)
        for arm in ASYNC_ARMS[rotation:] + ASYNC_ARMS[:rotation]:
            candidate = async_candidate(sides, arm)
            enabled = arm in ASYNC_ENABLED
            with patch.object(timing.srv, "ASYNC_DEAL_DECLARES", enabled):
                for mirror in (0, 1):
                    if hold.exists() or hold.is_symlink():
                        raise ValueError("HOLD before next timed room")
                    row = await asyncio.wait_for(
                        timed(seed0 + index, mirror, incumbent, candidate, scratch), timeout=45)
                    yield dict(seed=seed0 + index, arm=arm, async_declare=enabled, row=row)


def _matched_decisions(controls, candidates, room_keys):
    totals = dict(matched=0, changed=0, control_only=0, candidate_only=0)
    for room_key in room_keys:
        control, candidate = controls[room_key], candidates[room_key]
        shared = control.keys() & candidate.keys()
        totals["matched"] += len(shared)
        totals["changed"] += sum(control[key] != candidate[key] for key in shared)
        totals["control_only"] += len(control.keys() - shared)
        totals["candidate_only"] += len(candidate.keys() - shared)
    return totals


def async_arms(*, legacy_commit_clock=False):
    return ASYNC_ARMS[:-1] if legacy_commit_clock else ASYNC_ARMS


def summarize_async(records, sides, seed0, count, *, start=0, legacy_commit_clock=False):
    readout = timing.dev.readout
    arms = async_arms(legacy_commit_clock=legacy_commit_clock)
    rooms = {arm: {} for arm in arms}
    decisions = {arm: {} for arm in arms}
    samples = {arm: dict(admitted=[], queued_to_completed=[], queued_to_commit=[], all_queued_to_completed=[],
                         final_admitted=[], card_gap=[], longest_gap=[],
                         deal_total=[], declare_total=[])
               for arm in arms}
    counts = {arm: dict(completed=0, committed=0, superseded=0) for arm in arms}
    faults = {arm: dict(cancelled=0, worker_error=0, incomplete=0, fallbacks=0, abandons=0, invalid_site=0)
              for arm in arms}
    incumbent, full = sides["incumbent"], sides["full_w64"]
    model = full.env["SHENGJI_PV_UNIFIED_SHA256"][:8]
    expected = {(seed, mirror) for seed in range(seed0 + start, seed0 + start + count) for mirror in (0, 1)}
    for record in records:
        arm, row = record["arm"], record["row"]
        seed, mirror = record["seed"], row["mirror"]
        key = seed, mirror
        candidate = async_candidate(sides, arm)
        if (key not in expected or key in rooms[arm] or row["ex_team"] != mirror
                or record["async_declare"] is not (arm in ASYNC_ENABLED)
                or row["names"] != {"def": incumbent.name, "ex": candidate.name}
                or row["declare_worlds"] != {"def": 64, "ex": 64}
                or (row["round_kind"], row["trump_rank"], row["planned_banker"])
                != timing.dev.duel.round_plan(seed - seed0)):
            raise ValueError("async timing mirror differs from the reserved plan")
        sequence = row["visible_declares"]
        contract = row["declared_contract"]
        if (not isinstance(sequence, list) or any(
                not isinstance(call, dict) or set(call) != {"seat", "cards"}
                or not readout._seat(call["seat"]) or not isinstance(call["cards"], list)
                or not 1 <= len(call["cards"]) <= 2
                or any(not isinstance(card, str) or card not in DECK_CARDS for card in call["cards"])
                for call in sequence)
                or not isinstance(contract, dict) or set(contract) != {"banker", "trump_suit", "trump_is_nt"}
                or not readout._seat(contract["banker"]) or contract["banker"] != row["banker"]
                or contract["trump_suit"] not in (*SUITS, None) or type(contract["trump_is_nt"]) is not bool):
            raise ValueError("missing or malformed visible declaration outcome")
        rooms[arm][key] = row
        gaps, close = row["card_gaps"], row["first_card_to_declare_close"]
        if (len(gaps) != 99 or any(not readout._timing(value) for value in (*gaps, close))
                or sum(gaps) > close):
            raise ValueError("incomplete async deal cadence")
        values = samples[arm]
        all_declares = []
        room_commits = 0
        mid_deal_decisions = {}
        completed_measurements = set()
        for attempt in row["declare_admissions"]:
            seat, seconds = attempt["seat"], attempt["elapsed_seconds"]
            status = attempt["status"]
            committed = "commit_seconds" in attempt
            if (not readout._seat(seat) or not readout._timing(seconds)
                    or status not in ("completed", "cancelled", "error")
                    or (committed and status != "completed")):
                raise ValueError(f"{arm}: malformed declaration admission terminal")
            if status != "completed":
                faults[arm]["cancelled" if status == "cancelled" else "worker_error"] += 1
                continue
            final = attempt.get("final")
            if type(final) is not bool or not isinstance(attempt.get("receipt"), dict):
                raise ValueError(f"{arm}: missing completed declaration evidence")
            queued = attempt.get("queue_seconds")
            completed_at = attempt.get("completed_after_first_card")
            if (not readout._timing(queued) or queued > seconds or not readout._timing(completed_at)
                    or completed_at > close):
                raise ValueError(f"{arm}: declaration timing exceeds the measured deal")
            # The one worker cannot complete two evaluations for a seat at the same instant.
            measurement = (seat, completed_at)
            if measurement in completed_measurements:
                raise ValueError(f"{arm}: duplicate completed declaration measurement")
            completed_measurements.add(measurement)
            if committed and (not readout._timing(attempt["commit_seconds"])
                              or (not legacy_commit_clock and attempt["commit_seconds"] < seconds)):
                raise ValueError("declare commit preceded its admitted search")
            counts[arm]["completed"] += 1
            counts[arm]["committed" if committed else "superseded"] += 1
            room_commits += committed
            receipt = attempt["receipt"]
            incomplete = (type(attempt.get("worlds")) is not int
                          or type(attempt.get("worlds_completed")) is not int
                          or attempt["worlds"] != 64 or attempt["worlds_completed"] != 64
                          or attempt.get("evaluated") is not True)
            fallback = receipt.get("fallback") is not None
            abandoned = attempt.get("evaluated") is False
            faults[arm]["incomplete"] += incomplete
            faults[arm]["fallbacks"] += fallback
            faults[arm]["abandons"] += abandoned
            if incomplete or fallback:
                continue
            expected_reuse = arm == OPTIMIZED_ASYNC_ARM and seat % 2 == mirror
            errors = readout._site_reasons(arm, "declare", receipt, arm in W64_UDV_ARMS and seat % 2 == mirror,
                                           unified_model=model)
            if errors or (not legacy_commit_clock and attempt.get("world_pool_reused") is not expected_reuse):
                faults[arm]["invalid_site"] += 1
                continue
            # The permit interval includes real worker scheduling and excludes
            # time queued before admission. Keep the player-facing wait too.
            compute = seconds - queued
            all_declares.append(compute)
            if seat % 2 == mirror:
                values["final_admitted" if final else "admitted"].append(compute)
                # Include the queue even when a later snapshot supersedes the
                # choice, and keep final calls in the full declaration tail.
                values["all_queued_to_completed"].append(seconds)
                if not final and not legacy_commit_clock:
                    fingerprint, choice = attempt.get("decision_snapshot_sha256"), attempt.get("choice")
                    if (not isinstance(fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", fingerprint)
                            or not isinstance(choice, list) or len(choice) > 2
                            or any(not isinstance(card, str) or card not in DECK_CARDS for card in choice)
                            or choice != sorted(choice)):
                        raise ValueError("missing or malformed admitted declaration choice")
                    snapshot = (seat, fingerprint)
                    if mid_deal_decisions.setdefault(snapshot, choice) != choice:
                        raise ValueError("one declaration snapshot produced two choices in the same arm")
                if not final:
                    values["queued_to_completed"].append(seconds)
                    if committed and not legacy_commit_clock:
                        values["queued_to_commit"].append(attempt["commit_seconds"])
        if type(row.get("committed_declare_count")) is not int or row["committed_declare_count"] != room_commits:
            raise ValueError(f"{arm}: declaration commits differ from the room log")
        values["card_gap"].extend(gaps)
        values["longest_gap"].append(max(gaps))
        values["deal_total"].append(close)
        values["declare_total"].append(sum(all_declares))
        decisions[arm][key] = mid_deal_decisions
    if not expected or any(set(rows) != expected for rows in rooms.values()):
        raise ValueError("missing async timing mirror")
    for seed in range(seed0 + start, seed0 + start + count):
        keys = {rooms[arm][seed, mirror]["deal_key"] for arm in arms for mirror in (0, 1)}
        if keys != {key_for_seed(seed)}:
            raise ValueError("async timing arms and mirrors differ from the reserved deck")
    if any(any(by_type.values()) for by_type in faults.values()):
        return dict(attempts=counts, declaration_faults=faults, admission_valid=False,
                    sufficient_sample=False, clears_150ms=False, clears_queued_150ms=False, keeps_r55_deal_pace=False)
    if any(not values["admitted"] for values in samples.values()):
        raise ValueError("missing async timing admissions")
    stats = {arm: {metric: None if legacy_commit_clock and metric == "queued_to_commit"
                   else readout.latency(values) for metric, values in arm_samples.items()}
             for arm, arm_samples in samples.items()}
    deltas = {}
    for arm in arms[1:]:
        deltas[arm] = {metric: stats[arm][metric]["p99"] - stats["incumbent"][metric]["p99"]
                       for metric in ("card_gap", "longest_gap", "deal_total")}
    agreement = {}
    matched = {}
    for comparison, control, candidate in ASYNC_COMPARISONS:
        if candidate not in rooms:
            continue
        pairs = [(rooms[control][key], rooms[candidate][key]) for key in expected]
        agreement[comparison] = dict(
            paired_mirrors=len(pairs),
            declaration_sequence_changed=sum(left["visible_declares"] != right["visible_declares"]
                                             for left, right in pairs),
            banker_changed=sum(left["banker"] != right["banker"] for left, right in pairs),
            final_contract_changed=sum(left["declared_contract"] != right["declared_contract"]
                                       for left, right in pairs),
        )
        if not legacy_commit_clock:
            matched[comparison] = _matched_decisions(decisions[control], decisions[candidate], expected)
    target_arm = "async_full_w64" if legacy_commit_clock else OPTIMIZED_ASYNC_ARM
    target = stats[target_arm]["admitted"]
    enough = target["n"] >= MIN_ASYNC_ADMISSIONS
    # Do not let a fast final pass dilute the mid-deal tail. The historical
    # admitted-only verdict stays separately comparable.
    queued_ok = enough and not legacy_commit_clock and all(
        stats[target_arm][metric]["p99"] <= TARGET_SECONDS
        for metric in ("queued_to_completed", "all_queued_to_completed")
    )
    return dict(timing=stats, attempts=counts, declaration_faults=faults, admission_valid=True, async_agreement=agreement,
                matched_mid_deal_decisions=matched,
                commit_clock="legacy-unavailable" if legacy_commit_clock else "server-elapsed",
                p99_delta_vs_r55_seconds=deltas,
                clears_queued_150ms=queued_ok,
                sufficient_sample=enough, clears_150ms=enough and target["p99"] <= TARGET_SECONDS,
                keeps_r55_deal_pace=enough and all(
                    deltas[target_arm][metric] <= 0
                    for metric in ("card_gap", "longest_gap", "deal_total")))


async def capture_shard(records, tape, hold, *, app, machine, mode, seed0, start, count, seal=None,
                        student_sha256=None, joint_candidate_sha256=None):
    if (mode == "student") != (student_sha256 is not None):
        raise ValueError("student mode requires the exact pilot report seal")
    if student_sha256 is not None:
        import re
        if not re.fullmatch(r"[a-f0-9]{64}", student_sha256):
            raise ValueError("student report seal must be a SHA-256")
    started_epoch = time_ns() // 1_000_000_000
    digest = sha256()
    size = rows = 0
    with tape.open("xb") as stream:
        async for record in records:
            line = (json.dumps(record, allow_nan=False) + "\n").encode()
            stream.write(line)
            digest.update(line)
            size += len(line)
            rows += 1
    if hold.exists() or hold.is_symlink():
        raise ValueError("HOLD before timing seal")
    if seal is not None:
        finished_epoch = (time_ns() + 999_999_999) // 1_000_000_000
        arms = ASYNC_ARMS if mode == "async" else ARMS
        if rows != 2 * len(arms) * count:
            raise ValueError("timing shard did not collect all rooms")
        if finished_epoch <= started_epoch:
            raise ValueError("Fly guest clock did not advance through capture")
        receipt = dict(status="LANE DONE", app=app, machine=machine, mode=mode,
                       seed0=seed0, start=start, count=count, bytes=size, sha256=digest.hexdigest(),
                       started_epoch=started_epoch, finished_epoch=finished_epoch,
                       producer_sha256=sha256(Path(__file__).read_bytes()).hexdigest())
        if student_sha256 is not None:
            import rt5_udv_student_room as student

            receipt.update(student_sha256=student_sha256,
                           student_adapter_sha256=sha256(Path(student.__file__).read_bytes()).hexdigest())
        if joint_candidate_sha256 is not None:
            receipt["joint_candidate_sha256"] = joint_candidate_sha256
        with seal.open("x") as stream:
            print(json.dumps(receipt, allow_nan=False), file=stream)


def require_registered_span(window, seed0, start, count):
    registry = seeds.load()
    entry = seeds.find(registry, window)
    if (entry is None or entry["purpose"] != "screen" or entry["seed0"] != seed0
            or not 0 <= start < start + count <= entry["clusters"]):
        raise ValueError("Fly shard differs from its registered screen window")
    seeds.require_disjoint(registry, seed0 + start, count, exclude_name=window, what=window)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", required=True)
    parser.add_argument("--inputs", type=Path, action="append", required=True)
    parser.add_argument("--rt5-pair", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--window", required=True)
    parser.add_argument("--seed0", type=int, required=True)
    parser.add_argument("--start-index", type=int, default=0)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--shard-receipt", type=Path,
                        help="seal a Fly shard for pooled readout")
    mode_options = parser.add_mutually_exclusive_group()
    mode_options.add_argument("--async-deal", action="store_true",
                              help="compare synchronous and asynchronous deals for R55 and RT5 full W64")
    mode_options.add_argument("--student-report", nargs=2, metavar=("PATH", "SHA256"),
                              help="compare the pinned passing student with R55 and synchronized W64")
    parser.add_argument("--joint-artifacts", nargs=2, type=Path, metavar=("PACKAGE", "HEAD"),
                        help="time a qualified joint student against served R56 and synchronized W64")
    args = parser.parse_args()
    if args.joint_artifacts and not args.student_report:
        parser.error("joint artifacts require the qualified student report")
    if (sys.platform != "linux" or os.environ.get("FLY_APP_NAME") != args.app
            or not os.environ.get("FLY_MACHINE_ID") or len(os.sched_getaffinity(0)) != 1):
        parser.error("expected the assigned isolated one-CPU Fly machine")
    if (not fast.is_active() or _gelu_float32 is None or rules_profile.active() != rules_profile.DEFAULT
            or timing.srv.DEAL_DELAY != 0.2):
        parser.error("expected the compiled room runtime and its served cadence")
    if args.seed0 < 0 or args.start_index < 0 or args.count <= 0:
        parser.error("expected a nonempty nonnegative timing span")
    require_registered_span(args.window, args.seed0, args.start_index, args.count)
    pair = validate_pair(json.loads(args.rt5_pair.read_bytes()))
    hold = args.scratch / "launcher.HOLD"
    student_sha256 = None
    joint_candidate_sha256 = None
    if args.student_report:
        import rt5_udv_student_room as student

        path, student_sha256 = args.student_report
        options = {}
        if args.joint_artifacts:
            from dev.bd_declare_speed import joint_candidate

            joint_candidate_sha256 = sha256(Path(joint_candidate.__file__).read_bytes()).hexdigest()
            options.update(joint_artifacts=args.joint_artifacts, paced_joint=True)
        sides = student.build_sides(args.inputs, pair, Path(path), student_sha256, **options)
        collector, summary, mode = student.collect, student.summarize, "student"
    else:
        sides = build_sides(args.inputs, pair)
        collector, summary = (collect_async, summarize_async) if args.async_deal else (collect, summarize)
        mode = "async" if args.async_deal else "serial"
    records = collector(sides, args.seed0, args.count, args.scratch, hold, start=args.start_index)
    asyncio.run(capture_shard(records, args.out, hold, app=args.app, machine=os.environ["FLY_MACHINE_ID"],
                              mode=mode, seed0=args.seed0, start=args.start_index, count=args.count,
                              seal=args.shard_receipt, student_sha256=student_sha256,
                              joint_candidate_sha256=joint_candidate_sha256))
    if args.shard_receipt is not None:
        return
    with args.out.open() as tape:
        report = summary(map(json.loads, tape), sides, args.seed0, args.count, start=args.start_index)
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
