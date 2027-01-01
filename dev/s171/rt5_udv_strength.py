"""Compare RT5 declaration paths in seat-swapped rooms."""

import asyncio
from collections import Counter
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from time import perf_counter
from typing import Any, NamedTuple
from unittest.mock import patch

import numpy as np

import fly_declare_timing as room
import rt5_udv_room as timing
import rt5_udv_student_room as student
from shengji.train.pv_search_policy import FALLBACK_SCHEMA, RECORD_SCHEMA, PVSearchBuryBot
from shengji.train.seed_clearance import key_for_seed

def build_sides(directories, pair, *, include_full_w64=False):
    incumbent, release = timing.rt5_envs(directories, pair)
    challenger = timing.served_config.apply_overrides(release, ("udv",))
    challenger["SHENGJI_BOT"] = timing.served_config.registry_name(challenger)
    sides = {name: room.dev.duel.Side(env) for name, env in
             (("incumbent", incumbent), ("sync", release), ("async", challenger))}
    if include_full_w64:
        sides["sync_full_w64"] = sides["async"]
    return sides


def _direct_env(baseline: dict[str, str]) -> dict[str, str]:
    """Take one resolved served environment for both seats, changing only declaration."""
    challenger = timing.served_config.apply_overrides(baseline, ("udv",))
    # The producer and reader resolve the same named override. Compare to the
    # intended single change independently before deriving the registry name.
    if challenger != {**baseline, "SHENGJI_PV_UNIFIED_DECLARE_VALUE": "1"}:
        raise ValueError("direct duel differs outside declaration")
    challenger["SHENGJI_BOT"] = timing.served_config.registry_name(challenger)
    if (baseline.get("SHENGJI_PV_UNIFIED_DECLARE_VALUE", "0") != "0"
            or baseline.get("SHENGJI_PV_UNIFIED_BURY_VALUE") != "1"):
        raise ValueError("direct baseline requires unified bury and incumbent declaration")
    return challenger


class _DirectSide(room.dev.duel.Side):
    def make(self, seed: int) -> PVSearchBuryBot:
        bot = super().make(seed)
        # Serving budgets can change the action without changing the policy name.
        if bot.serving_budget_seconds != 3 or bot.bury_serving_budget_seconds != 3:
            raise ValueError("direct seat budget differs from three seconds")
        return bot


def direct_sides(baseline: dict[str, str]) -> dict[str, room.dev.duel.Side | timing.PreparedPoolSide]:
    challenger = _direct_env(baseline)
    return {"incumbent": _DirectSide(baseline), "async": timing.PreparedPoolSide(_DirectSide(challenger))}


def _validate_direct_clock(attempt: dict[str, object]) -> None:
    valid = room.dev.readout._timing
    elapsed, queued = attempt.get("elapsed_seconds"), attempt.get("queue_seconds")
    if not valid(elapsed) or not valid(queued) or queued > elapsed:
        raise ValueError("invalid direct declaration timing")
    if "commit_seconds" in attempt:
        commit = attempt["commit_seconds"]
        if not valid(commit) or commit < elapsed:
            raise ValueError("invalid direct declaration commit time")
    elif attempt["final"]:
        raise ValueError("uncommitted final declaration")


def _check_direct_play(decision: dict[str, Any], models: dict[str, str]) -> None:
    if decision.get("model_ids") != models:
        raise ValueError("direct room play model mismatch")
    # The tape drops the schema and completion flag, so validate both before projecting the decision.
    schema, complete = decision.get("schema"), decision.get("work_complete")
    if schema == FALLBACK_SCHEMA and complete is False:
        return
    worlds = decision.get("worlds")
    if schema != RECORD_SCHEMA or complete is not True or type(worlds) is not int or worlds != 64:
        raise ValueError("invalid direct room play receipt")


def _check_direct_bury(record: dict[str, Any], models: dict[str, str]) -> None:
    # Projection keeps only the value ID. Both arms must also use the same belief sampler and no prior.
    expected = {"value": models["value"], "belief": models["belief"], "prior": None}
    if not isinstance(record, dict) or record.get("model_ids") != expected or record.get("arm") != "hybrid":
        raise ValueError("direct room bury model or arm mismatch")
    if record.get("fallback_reason") is not None:
        return  # Preserve partial work for the reader's fallback refusal.
    wide, counts = record.get("wide_value"), record.get("world_counts")
    if not isinstance(wide, dict) or not isinstance(counts, dict):
        raise ValueError("missing direct room bury work")
    worlds = (wide.get("worlds"), record.get("model_worlds"), counts.get("model"))
    if wide.get("k") != 64 or worlds != (32, 32, 32):
        raise ValueError("direct room bury work mismatch")


class RoundEvidence:
    def __init__(self, *, smoke: bool = False, play_models: dict[str, str] | None = None) -> None:
        self.play_models = play_models
        self.smoke = smoke
        self.bury = None
        self.plays = []
        self.outcome = None

    def event(self, kind, fields, bot):
        if kind == "bury":
            if self.bury is not None or self.plays:
                raise ValueError("unexpected bury in strength room")
            if self.play_models is not None:
                _check_direct_bury(bot.last_bury_record, self.play_models)
            self.bury = dict(seat=fields["seat"], cards=fields["cards"],
                             receipt=room.dev.duel._receipt("bury", bot.last_bury_record))
        elif kind == "play":
            decision = fields.get("decision")
            if self.bury is None or self.outcome is not None or not isinstance(decision, dict):
                raise ValueError("unexpected or unaccounted play in strength room")
            # Both seats must use the same play stack even when declaration differs.
            if self.play_models is not None:
                _check_direct_play(decision, self.play_models)
            play = dict(
                seat=fields["seat"], cards=fields["cards"], worlds=decision.get("worlds"),
                fallback=decision.get("schema") in room.dev.duel.FALLBACK_SCHEMAS
                or not decision.get("work_complete", True),
                belief_fallback=decision.get("belief_fallback_any", decision.get("belief_fallback")),
            )
            if self.smoke:
                play["elapsed_s"] = decision.get("elapsed_seconds" if play["fallback"] else "seconds")
            self.plays.append(play)
        elif kind == "round_end":
            if self.bury is None or not self.plays or self.outcome is not None:
                raise ValueError("unexpected round end in strength room")
            self.outcome = {key: fields[key] for key in ("winner_team", "level_change", "attacker_points",
                                                        "kitty_points")}

    def finish(self):
        cards = [0] * 4
        for play in self.plays:
            cards[play["seat"]] += len(play["cards"])
        if self.outcome is None or cards != [room.HAND_SIZE] * 4:
            raise ValueError("strength room did not account for all played cards")
        return dict(outcome=self.outcome, bury=self.bury, plays=self.plays)


def _play_models(sides: dict[str, Any], modes: tuple[str, ...]) -> dict[str, str] | None:
    if modes != ("async",):
        return None
    env = sides["incumbent"].env
    unified = env["SHENGJI_PV_UNIFIED_SHA256"][:8]
    return {"value": unified, "prior": unified, "belief": env["SHENGJI_PV_BELIEF_SHA256"][:8]}


async def collect(
    sides: dict[str, Any], seed0: int, count: int, scratch: Path, hold: Path, *, start: int = 0, smoke: bool = False,
) -> AsyncIterator[dict[str, Any]]:
    """Keep the common opponent, seats and deals paired across candidates."""
    srv = room.srv
    if not hasattr(srv, "ASYNC_DEAL_DECLARES"):
        raise ValueError("async strength requires the async declare runtime")
    if seed0 < 0 or start < 0 or count <= 0:
        raise ValueError("expected a nonempty strength span")
    modes = tuple(mode for mode in sides if mode != "incumbent")
    if smoke and modes != ("async",):
        raise ValueError("smoke requires the direct comparison")
    for index in range(start, start + count):
        order = modes if index % 2 == 0 else modes[::-1]
        for mode in order:
            with patch.object(srv, "ASYNC_DEAL_DECLARES", mode == "async"):
                for mirror in (0, 1):
                    if hold.exists() or hold.is_symlink():
                        raise ValueError("HOLD before next strength room")
                    evidence = RoundEvidence(smoke=smoke, play_models=_play_models(sides, modes))
                    seed = seed0 + index
                    async_tasks = {"def": 0, "ex": 0}
                    defender_waits = []
                    schedule = srv._schedule_async_mid_deal_declare
                    spawn = srv._spawn_async_mid_deal_task

                    async def schedule_candidate(active_room, rnd, seat, in_flight, dirty, cancelling):
                        if seat % 2 == mirror:
                            return await schedule(active_room, rnd, seat, in_flight, dirty, cancelling)
                        # Finish older candidate work before an admitted defender search takes
                        # its snapshot. Otherwise a candidate commit can invalidate the
                        # synchronous defender while it is queued on the same permit.
                        if in_flight and active_room.bot.declare_gate(rnd, seat, False)[1]:
                            pending = any(not task.done() for task in in_flight.values())
                            draining_at = perf_counter() if pending else None
                            await srv._drain_async_declares(in_flight, dirty, cancelling, cancel=False)
                            if draining_at is not None:
                                defender_waits.append(perf_counter() - draining_at)
                        return await srv._bot_declares(active_room, [seat])

                    def record_spawn(active_room, rnd, game, owner, bot, seat, *args):
                        side = "ex" if seat % 2 == mirror else "def"
                        async_tasks[side] += 1
                        return spawn(active_room, rnd, game, owner, bot, seat, *args)

                    started = perf_counter() if smoke else None
                    with (patch.object(srv, "_schedule_async_mid_deal_declare", schedule_candidate),
                          patch.object(srv, "_spawn_async_mid_deal_task", record_spawn)):
                        row = await asyncio.wait_for(room.timed_mirror(
                            seed, mirror, sides["incumbent"], sides[mode], scratch,
                            seed0=seed0, trace_admissions=True, continuation=evidence.event,
                            receipt_for=student.receipt if mode == student.STUDENT_ARM else room.dev.duel._receipt),
                            timeout=180)
                    row["async_declare_tasks"] = async_tasks
                    row["defender_drain_seconds"] = defender_waits
                    record = dict(seed=seed, mode=mode, row=row, deal_delay_seconds=srv.DEAL_DELAY,
                                  **evidence.finish())
                    _finish_timing(record, started)
                    yield record


def _finish_timing(record: dict[str, Any], started: float | None) -> None:
    if started is not None:
        record["room_wall_s"] = perf_counter() - started


def _play_elapsed(play: dict[str, Any], duration: float) -> float:
    elapsed = play.get("elapsed_s")
    if not room.dev.readout._timing(elapsed) or elapsed > duration:
        raise ValueError("missing or invalid smoke play time")
    return elapsed


def _smoke_report(
    work: dict[str, Counter[str]], play_seconds: dict[str, list[float]], room_seconds: list[float],
) -> dict[str, object]:
    """Report measured search headroom and room throughput."""
    result = {}
    for side, counts in work.items():
        played = counts["played_turns"]
        unknown = counts["belief_unobserved"]
        observed = played - unknown
        times = play_seconds[side]
        if not played or len(times) != played:
            raise ValueError("smoke is missing played-turn timing")
        p999 = float(np.percentile(times, 99.9, method="linear"))
        maximum = max(times)
        result[side] = {
            "played_turns": played,
            "play_fallbacks": counts["play_fallbacks"],
            "play_fallback_rate": counts["play_fallbacks"] / played,
            "bury_belief_observed": counts["bury_belief_observed"],
            "bury_belief_unobserved": counts["bury_belief_unobserved"],
            "bury_belief_fallbacks": counts["bury_belief_fallbacks"],
            "belief_observed": observed,
            "belief_unobserved": unknown,
            "belief_fallbacks": counts["belief_fallbacks"],
            "belief_fallback_rate": counts["belief_fallbacks"] / observed if observed else None,
            "play_elapsed_s": {"p999": p999, "max": maximum},
            "play_budget_share": {"p999": p999 / 3, "max": maximum / 3},
        }
    return {"rooms": len(room_seconds), "room_wall_s": room_seconds,
            "rooms_per_worker_minute": 60 * len(room_seconds) / sum(room_seconds), "work": result}


def summarize_smoke(records: Iterable[dict[str, Any]], sides: dict[str, Any], span: tuple[int, int]) -> dict[str, Any]:
    return _summarize(records, sides, span, smoke=True, max_play_fault_share=None)


def summarize(records, sides, seed0, count, *, max_play_fault_share: float | None = None):
    return _summarize(records, sides, (seed0, count), smoke=False, max_play_fault_share=max_play_fault_share)


class _PairEvidence(NamedTuple):
    """Only these fields are needed after the per-room work and score checks."""

    deal_key: str
    winner_team: int
    level_change: int
    visible_declares: list[dict[str, Any]] | None


def _invalid_play_work(counts: Counter[str], ceiling: float) -> bool:
    # A timed-out search can omit the belief result. Preserve the fault
    # counts but never score a comparison with unknown belief coverage.
    return bool(counts["belief_unobserved"]) or any(
        counts[key] > ceiling * counts["played_turns"] for key in ("play_fallbacks", "belief_fallbacks")
    )


def _summarize(records, sides, span: tuple[int, int], *, smoke: bool, max_play_fault_share: float | None):
    """Score paired declaration policies against a common opponent."""
    seed0, count = span
    readout = room.dev.readout
    expected = {(seed, mirror) for seed in range(seed0, seed0 + count) for mirror in (0, 1)}
    modes = tuple(mode for mode in sides if mode != "incumbent")
    rows = {mode: {} for mode in modes}
    faults = {mode: {side: Counter() for side in readout.SIDES} for mode in modes}
    compute_samples = {mode: {side: [] for side in readout.SIDES} for mode in modes}
    deal_gaps = {mode: [] for mode in modes}
    defender_waits = []
    rooms_with_defender_wait = 0
    distilled = student.STUDENT_ARM in modes
    direct = modes == ("async",)
    if smoke and (not direct or max_play_fault_share is not None):
        raise ValueError("smoke requires the direct comparison without a strength bar")
    smoke_room_seconds = []
    smoke_play_seconds = {side: [] for side in readout.SIDES}
    candidate_mode = student.STUDENT_ARM if distilled else "async"
    candidate_side = sides["full_w64" if distilled else "async"]
    if direct:
        if not isinstance(candidate_side, timing.PreparedPoolSide) or (not smoke and max_play_fault_share != 0.0001):
            raise ValueError("direct duel requires pooled candidate and symmetric 0.01% fault ceiling")
        candidate_side = candidate_side.full
        if candidate_side.env != _direct_env(sides["incumbent"].env):
            raise ValueError("direct duel differs outside declaration")
    model = candidate_side.env["SHENGJI_PV_UNIFIED_SHA256"][:8]

    for record in records:
        mode, row = record["mode"], record["row"]
        student_room = mode == student.STUDENT_ARM
        seed, mirror = record["seed"], row["mirror"]
        key = seed, mirror
        names = {"def": sides["incumbent"].name, "ex": sides[mode].name}
        if (key not in expected or key in rows[mode] or row["ex_team"] != mirror
                or row["names"] != names or row["declare_worlds"] != {"def": 64, "ex": 0 if student_room else 64}
                or (row["round_kind"], row["trump_rank"], row["planned_banker"])
                != room.dev.duel.round_plan(seed - seed0)):
            raise ValueError("strength room differs from its reserved comparison")
        if smoke:
            duration = record.get("room_wall_s")
            if not readout._timing(duration) or duration <= 0:
                raise ValueError("missing or invalid smoke room wall time")
            smoke_room_seconds.append(duration)
        gaps = row["card_gaps"]
        close = row["first_card_to_declare_close"]
        drained = row.get("defender_drain_seconds")
        if (not isinstance(drained, list) or (mode != "async" and drained)
                or len(gaps) != 4 * room.HAND_SIZE - 1
                or any(not readout._timing(value) for value in (*drained, *gaps, close))
                or sum(drained) > close):
            raise ValueError("invalid mixed-room declaration cadence")
        deal_gaps[mode].extend(gaps)
        rooms_with_defender_wait += bool(drained)
        defender_waits.extend(drained)
        if distilled and row.get("committed_declare_count") != len(row["declare_admissions"]):
            raise ValueError("scored room has incomplete declaration commits")
        if direct and (type(row.get("committed_declare_count")) is not int
                       or row["committed_declare_count"] != sum("commit_seconds" in a for a in row["declare_admissions"])):
            raise ValueError("direct duel declaration commit count mismatch")
        mid_deal_admissions = 0
        for attempt in row["declare_admissions"]:
            seat = attempt["seat"]
            if not readout._seat(seat) or attempt["status"] != "completed":
                raise ValueError("incomplete declare admission in strength room")
            side = "ex" if seat % 2 == mirror else "def"
            if direct and attempt.get("world_pool_reused") is not (side == "ex"):
                raise ValueError("direct duel world pool binding mismatch")
            student_attempt = student_room and side == "ex"
            worlds = 0 if student_attempt else 64
            if any(type(attempt.get(key)) is not int or attempt[key] != worlds
                   for key in ("worlds", "worlds_completed")):
                raise ValueError("incomplete declare admission in strength room")
            if student_attempt:
                if not student.valid_student_receipt(attempt["receipt"], sides):
                    raise ValueError("invalid distilled declaration receipt in strength room")
            else:
                errors = readout._site_reasons(mode, "declare", attempt["receipt"], mode not in {"sync", "r56"} and side == "ex",
                                               unified_model=model)
                if errors:
                    raise ValueError(errors[0])
            work = faults[mode][side]
            work["declare_admissions"] += 1
            snapshot = attempt.get("snapshot_hand_cards")
            committed = attempt.get("commit_hand_cards")
            if (type(attempt.get("final")) is not bool or type(snapshot) is not int
                    or not 0 <= snapshot <= room.HAND_SIZE):
                raise ValueError("invalid declaration snapshot hand size")
            if side == "ex" and not attempt["final"]:
                mid_deal_admissions += 1
            if direct:
                _validate_direct_clock(attempt)
            if not attempt["final"]:
                elapsed = attempt.get("elapsed_seconds")
                queued = attempt.get("queue_seconds")
                if not readout._timing(elapsed) or not readout._timing(queued) or queued > elapsed:
                    raise ValueError("invalid mid-deal admission timing")
                compute_samples[mode][side].append(elapsed - queued)
            if "commit_seconds" not in attempt:
                if committed is not None or mode != "async" or side != "ex":
                    raise ValueError("invalid superseded declaration outside the async candidate")
                work["superseded_admissions"] += 1
            else:
                if type(committed) is not int or not snapshot <= committed <= room.HAND_SIZE:
                    raise ValueError("invalid declaration commit hand size")
                if not attempt["final"]:
                    if committed != snapshot and (mode != "async" or side != "ex"):
                        raise ValueError("older hand commit outside the async candidate")
                    work["mid_deal_commits"] += 1
                    work["older_hand_commits"] += int(committed > snapshot)
        tasks = row.get("async_declare_tasks")
        expected_tasks = mid_deal_admissions if mode == "async" else 0
        if (not isinstance(tasks, dict) or tasks.keys() != {"def", "ex"}
                or any(type(count) is not int for count in tasks.values())
                or tasks != {"def": 0, "ex": expected_tasks}):
            raise ValueError("room tasks differ from the reserved async candidate admissions")
        faults[mode]["ex"]["async_declare_tasks"] += expected_tasks
        banker = row["banker"]
        bury = record["bury"]
        if not readout._seat(banker) or banker != bury["seat"]:
            raise ValueError("strength room did not bury with its banker")
        errors = readout._site_reasons(mode, "bury", bury["receipt"], direct or banker % 2 == mirror,
                                       unified_model=model)
        if errors:
            raise ValueError(errors[0])
        if direct:
            # A recovered sampler can still produce a complete ballot. Count it once per banker decision.
            team = faults[mode]["ex" if banker % 2 == mirror else "def"]
            recovered = bury["receipt"].get("work", {}).get("belief_fallbacks")
            if type(recovered) is int and recovered in (0, 1):
                team["bury_belief_observed"] += 1
                team["bury_belief_fallbacks"] += recovered
            else:
                team["bury_belief_unobserved"] += 1
        counts = [0] * 4
        for play in record["plays"]:
            seat = play["seat"]
            belief = play["belief_fallback"]
            belief_unobserved = direct and play["fallback"] is True and belief is None
            if (not readout._seat(seat) or type(play["fallback"]) is not bool
                    or (not belief_unobserved and (type(belief) not in (int, bool) or belief not in (0, 1)))
                    or (not play["fallback"] and play["worlds"] != 64)):
                raise ValueError("unaccounted play work in strength room")
            counts[seat] += len(play["cards"])
            side = "ex" if seat % 2 == mirror else "def"
            faults[mode][side]["played_turns"] += 1
            faults[mode][side]["play_fallbacks"] += play["fallback"]
            if smoke:
                smoke_play_seconds[side].append(_play_elapsed(play, smoke_room_seconds[-1]))
            if direct:
                faults[mode][side]["belief_unobserved"] += belief_unobserved
            faults[mode][side]["belief_fallbacks"] += 0 if belief_unobserved else belief
        outcome = record["outcome"]
        points = outcome["attacker_points"]
        if (counts != [room.HAND_SIZE] * 4 or type(points) is not int or points < 0 or points % 5
                or (outcome["winner_team"], outcome["level_change"])
                != readout.va.engine_level_outcome(points, banker)):
            raise ValueError("strength room outcome differs from engine scoring")

        rows[mode][key] = _PairEvidence(
            row["deal_key"], outcome["winner_team"], outcome["level_change"],
            None if direct else row["visible_declares"],
        )

    if not expected or any(set(mode_rows) != expected for mode_rows in rows.values()):
        raise ValueError("incomplete paired strength comparison")
    if distilled:
        if any(not faults[mode]["ex"]["declare_admissions"] for mode in modes):
            raise ValueError("no candidate declaration admission was observed in one strength arm")
    elif not faults["async"]["ex"]["async_declare_tasks"]:
        raise ValueError("no async candidate declaration task was observed")
    for seed in range(seed0, seed0 + count):
        keys = {rows[mode][seed, mirror].deal_key for mode in modes for mirror in (0, 1)}
        if keys != {key_for_seed(seed)}:
            raise ValueError("strength rooms did not use the reserved deck")

    if smoke:
        return _smoke_report(faults["async"], smoke_play_seconds, smoke_room_seconds)

    if max_play_fault_share is not None and any(
            _invalid_play_work(counts, max_play_fault_share)
            for sides in faults.values() for counts in sides.values()):
        return dict(verdict="DEV_INVALID", work=faults)

    def levels(mode, seed, mirror):
        evidence = rows[mode][seed, mirror]
        return evidence.level_change * (1 if evidence.winner_team == mirror else -1)

    def compare(control):
        estimates = [sum(levels(candidate_mode, seed, mirror) - levels(control, seed, mirror)
                         for mirror in (0, 1)) / 2 for seed in range(seed0, seed0 + count)]
        changed = sum(rows[candidate_mode][key].visible_declares !=
                      rows[control][key].visible_declares for key in expected)
        return dict(paired_delta=readout.boot(estimates, ci80=True),
                    changed_declares=dict(rooms=changed, total=len(expected), rate=changed / len(expected)))

    if direct:
        # Each mirror already scores the candidate against its opponent.
        paired = [(levels("async", seed, 0) + levels("async", seed, 1)) / 2
                  for seed in range(seed0, seed0 + count)]
        comparisons = {"direct_levels": readout.boot(paired, lb95_one_sided=True)}
    else:
        comparisons = compare("full_w64" if distilled else "sync")
    if "sync_full_w64" in modes:
        comparisons["vs_full_w64"] = compare("sync_full_w64")
    if distilled and "r56" in modes:
        comparisons["vs_r56"] = compare("r56")
    candidate = faults[candidate_mode]["ex"]
    stale = candidate["superseded_admissions"]
    admitted = candidate["declare_admissions"]
    older = candidate["older_hand_commits"]
    commits = candidate["mid_deal_commits"]
    cadence = dict(
        admitted_compute={mode: {side: readout.latency(times) for side, times in by_side.items()}
                          for mode, by_side in compute_samples.items()},
        card_gaps={mode: readout.latency(gaps) for mode, gaps in deal_gaps.items()},
        defender_wait=dict(rooms=rooms_with_defender_wait, total_async_rooms=0 if distilled else len(expected),
                           seconds=sum(defender_waits), duration=readout.latency(defender_waits)),
    )
    return dict(**comparisons, work=faults, cadence=cadence,
                older_hand_declares=dict(commits=older, total=commits,
                                         rate=older / commits if commits else None),
                superseded_declares=dict(attempts=stale, total=admitted,
                                         rate=stale / admitted if admitted else None))
