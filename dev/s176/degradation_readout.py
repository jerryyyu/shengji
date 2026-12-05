"""Complete-room validity and symmetric draw degradation for S182."""

from collections import Counter
from functools import partial
import json
from pathlib import Path

from duel import round_plan
from s167_duel import play_mirror
from s167_readout import _round_reasons, r170
from shengji.train.pv_search_policy import DRAW_STAGES

from .degradation_census import capture_mirror, summarize_mirrors

SCHEMA = "s182-degradation-seed-v1"
ARM = "s182"
MIN_DEALS = 2_000


def capture_slot(seed, seed0, kind, defender, candidate):
    play = partial(play_mirror, record_draws=True)
    return dict(schema=SCHEMA, arm=ARM, status="complete", kind=kind, seed=seed,
                names={"ex": candidate.name, "defender": defender.name},
                mirrors=[capture_mirror(play, seed, seed0, mirror, defender, candidate)
                         for mirror in (0, 1)])


def _phase_faults(where, room, phase, reasons):
    plays = room["plays"]
    tallies = room.get("draw_tallies")
    if not isinstance(tallies, list) or len(tallies) != len(plays):
        raise ValueError(f"{where}: missing independent play draw tallies")
    totals = Counter()
    for play, tally in zip(plays, tallies, strict=True):
        side = play[0]
        faulty = play[1] != "search" or play[3] != 0 or play[7] is not None
        phase[side]["play"] += faulty
        if (not isinstance(tally, dict) or tally.keys() != set(DRAW_STAGES)
                or any(type(count) is not int or count < 0 for count in tally.values())
                or tally["base"] != play[12]):
            if not faulty:
                raise ValueError(f"{where}: invalid independent play draw tally")
            continue
        totals[side] += sum(tally.values())
    for side in r170.SIDES:
        if not phase[side]["play"] and totals[side] != room["belief_draws"][side]["draws"]:
            reasons.append(f"{where}: {side} recorded draws differ from sampler invocations")

    bury = room.get("bury")
    if not isinstance(bury, dict) or bury.get("side") not in r170.SIDES:
        raise ValueError(f"{where}: missing bury evidence")
    fallback = bury.get("belief_fallbacks")
    if (type(fallback) is not int or fallback < 0
            or "belief_error" not in bury or "fallback_reason" not in bury):
        raise ValueError(f"{where}: missing bury fault counters")
    phase[bury["side"]]["bury"] += (fallback > 0 or bury["belief_error"] is not None
                                    or bury["fallback_reason"] is not None)
    for decision in room["declares"]:
        side = decision["side"]
        if side not in r170.SIDES or "fallback_reason" not in decision:
            raise ValueError(f"{where}: missing declare fault counters")
        phase[side]["declare"] += decision["evaluated"] is not True or decision["fallback_reason"] is not None


def summarize_slots(slots, *, seed0, deals, kind, names):
    """Read the complete matched claim before exposing any reliability verdict."""
    if (type(deals) is not int or deals < 1 or set(slots) != set(range(seed0, seed0 + deals))
            or names.keys() != set(r170.SIDES)):
        raise ValueError("degradation slots do not match the complete reservation")
    mirrors = []
    phase = {side: Counter(dict(play=0, bury=0, declare=0)) for side in r170.SIDES}
    reasons = []
    for seed, slot in slots.items():
        if slot.get("schema") != SCHEMA or slot.get("status") != "complete":
            raise ValueError(f"seed {seed}: no complete degradation slot")
        for room in slot["mirrors"]:
            where = f"seed {seed} mirror {room['mirror']}"
            planned = (room.get("round_kind"), room.get("trump_rank"), room.get("planned_banker"))
            if planned != round_plan(seed - seed0) or (planned[2] is not None and room.get("banker") != planned[2]):
                raise ValueError(f"{where}: round differs from the reserved plan")
            problems = _round_reasons(where, room, room.get("plays"))
            if problems:
                raise ValueError(problems[0])
            room_phase = {side: Counter() for side in r170.SIDES}
            _phase_faults(where, room, room_phase, reasons)
            for side in phase:
                phase[side].update(room_phase[side])
            mirrors.append(room)
    census = summarize_mirrors(mirrors)
    core, _ = r170.validate_mirrors(slots, arm=ARM, kind=kind, seed0=seed0, deals=deals,
                                    names=names, sites=(), suffix=None, play_cap=None)
    passing = True
    for side, evidence in census.items():
        if not evidence["zero_faults"] or any(phase[side].values()):
            reasons.append(f"{side}: belief draw or room phase fault")
        passing &= evidence["below_ceiling"]
    valid = core["verdict"] == "VALID" and not reasons
    return dict(verdict="VALID" if valid else "DEV_INVALID",
                reasons=core["reasons"] + reasons, deals=deals,
                draw_degradation=census, phase_faults_by_side=phase,
                clears_degradation_bar=valid and deals >= MIN_DEALS and passing)


def write_seed(seed, slots, ctx):
    """Publish a slot from the reserved matched control and candidate."""
    from s167_worker import sides
    from worker import publish

    seed0, deals, kind = ctx["seed0"], ctx["deals"], ctx["kind"]
    if type(seed) is not int or not seed0 <= seed < seed0 + deals:
        raise ValueError(f"seed {seed!r} outside the degradation reservation")
    directory = Path(slots) / str(seed)
    directory.mkdir()
    try:
        defender, candidate = sides("F", ctx["directories"])
        if {"def": defender.name, "ex": candidate.name} != ctx["names"]:
            raise ValueError("degradation producer policies differ from the dispatch")
        result = capture_slot(seed, seed0, kind, defender, candidate)
        payload = json.dumps(result, allow_nan=False)
    except Exception as exc:
        failure = dict(schema=SCHEMA, seed=seed, arm=ARM, kind=kind, status="fault",
                       error=type(exc).__name__, detail=str(exc)[:500])
        publish(directory, json.dumps(failure))
        raise
    return seed, publish(directory, payload)
