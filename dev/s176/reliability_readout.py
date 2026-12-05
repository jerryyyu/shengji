"""Validate a paired legal-world census before reporting solver exposure."""

from collections import Counter

import s167_arms
import s167_readout
from duel import round_plan
from shengji import releases

from .reliability_census import RECIPE, SLOT_SCHEMA, summarize_recovery

paired = s167_readout.r170
validity = paired.va
MIN_RELIABILITY_DEALS = 2_000


def summarize_slots(slots, *, seed0, deals, kind):
    """Consume verified slots. The supervisor and reader own sealing and admission."""
    if type(deals) is not int or deals < 1 or set(slots) != set(range(seed0, seed0 + deals)):
        raise ValueError("recovery slots do not match the complete reservation")
    names = {
        "ex": f"{s167_arms.EXPLOITER_NAME}-{RECIPE}",
        "def": releases.load(s167_arms.RELEASE)["bot_name"],
    }
    census = Counter()
    phase_faults = {side: Counter() for side in paired.SIDES}
    room_reasons = []
    for seed, slot in slots.items():
        if slot.get("schema") != SLOT_SCHEMA or slot.get("status") != "complete":
            raise ValueError(f"seed {seed}: missing complete recovery evidence")
        mirrors = slot["mirrors"]
        census.update(summarize_recovery(mirrors, recovery_name=names["ex"], defender_name=names["def"]))
        for room in mirrors:
            where = f"seed {seed} mirror {room['mirror']}"
            planned = (room.get("round_kind"), room.get("trump_rank"), room.get("planned_banker"))
            if planned != round_plan(seed - seed0) or (planned[2] is not None and room.get("banker") != planned[2]):
                raise ValueError(f"{where}: round differs from the reserved plan")
            reasons = s167_readout._round_reasons(where, room, room.get("plays"))
            if reasons:
                raise ValueError(reasons[0])
            for play in room["plays"]:
                if play[7] is not None:
                    phase_faults[play[0]]["play_belief_error"] += 1
            bury = room["bury"]
            count = bury.get("belief_fallbacks")
            if type(count) is not int or count < 0 or bury.get("side") not in paired.SIDES:
                raise ValueError(f"{where}: missing bury belief evidence")
            phase_faults[bury["side"]]["bury_belief"] += count > 0 or bury.get("belief_error") is not None
    check, _ = paired.validate_mirrors(
        slots, arm="F", kind=kind, seed0=seed0, deals=deals, names=names,
        sites=(), suffix=None, play_cap=None,
    )
    if census["belief_faults"]:
        room_reasons.append("recovery draws recorded belief faults")
    for side, counts in phase_faults.items():
        if any(counts.values()):
            room_reasons.append(f"{side}: play or bury belief faults")
    verdict = validity.invalid_verdict("DEV") if room_reasons else check["verdict"]
    return {
        "verdict": verdict,
        "reasons": check["reasons"] + room_reasons,
        "paired_validity": check,
        "belief_faults_by_side": {side: dict(counts) for side, counts in phase_faults.items()},
        "solver_census": dict(census),
        "solver_draw_rate": census["solver_draws"] / census["draws"],
        "clears_recovery_bar": (verdict == "VALID" and deals >= MIN_RELIABILITY_DEALS
                                and census["solver_draws"] * 1_000 < census["draws"]),
    }
