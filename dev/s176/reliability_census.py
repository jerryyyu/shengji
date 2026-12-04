"""Capture legal-world recovery evidence while playing the paired faithful-draw control."""

from collections import Counter
import json
from pathlib import Path

from .legal_fallback import RECIPE, bind_legal_fallback


SLOT_SCHEMA = "s176-recovery-seed-v1"

REJECTIONS = {
    "follow": "history_rejections",
    "accepted_throw": "history_throw_rejections",
    "refused_throw": "refusal_rejections",
    "copy_cap": "history_cap_rejected",
}


CENSUS_COUNTS = (
    "draws", "delivered_worlds", "belief_faults", "fault_worlds", "solver_draws",
    "independent_worlds", "repeated_worlds", *REJECTIONS,
)


def summarize_recovery(mirrors, *, recovery_name, defender_name):
    """Reconcile the draw accounting from both completed seat mirrors."""
    if len(mirrors) != 2:
        raise ValueError("expected two recovery mirrors")
    total = Counter(dict.fromkeys(CENSUS_COUNTS, 0))
    for mirror, room in enumerate(mirrors):
        if (room.get("mirror") != mirror or room.get("ex_team") != mirror
                or room.get("names") != {"ex": recovery_name, "def": defender_name}):
            raise ValueError("recovery mirror differs from the expected seats or policy identities")
        counts = room.get("solver_census")
        if (not isinstance(counts, dict) or counts.keys() != total.keys()
                or any(type(value) is not int or value < 0 for value in counts.values())):
            raise ValueError("invalid recovery counters")
        draws, faults, solved = (counts[k] for k in ("draws", "belief_faults", "solver_draws"))
        independent, repeated, delivered, fault_worlds = (
            counts[k] for k in ("independent_worlds", "repeated_worlds", "delivered_worlds", "fault_worlds")
        )
        if (not draws or faults + solved > draws or independent < draws - faults
                or delivered != independent + repeated + fault_worlds or (not faults and fault_worlds)):
            raise ValueError("recovery counters do not reconcile with the delivered worlds")
        total.update(counts)
    return dict(total)


def observe_recovery(bot, totals):
    bind_legal_fallback(bot)
    draw = bot._belief_worlds

    def observe(*args, **kwargs):
        worlds, attempts, stats = draw(*args, **kwargs)
        totals["draws"] += 1
        totals["delivered_worlds"] += len(worlds)
        faults = stats["belief_fallback"]
        if type(faults) is not int or faults not in (0, 1):
            raise ValueError("invalid belief fallback evidence")
        totals["belief_faults"] += faults
        solved = stats["history_solver_worlds"]
        if type(solved) is not int or solved not in (0, 1) or (faults and solved):
            raise ValueError("invalid legal-world recovery evidence")
        if faults:
            totals["fault_worlds"] += len(worlds)
        else:
            proposed = stats["history_proposal_worlds"]
            repeated = stats["history_resampled_worlds"]
            if (any(type(value) is not int or value < 0 for value in (proposed, repeated))
                    or not 0 < solved + proposed == stats["history_valid_worlds"]
                    or solved + proposed + repeated != len(worlds)
                    or stats["history_fill_worlds"] or stats["history_unchecked_worlds"]):
                raise ValueError("legal-world recovery did not account for the delivered ballot")
            totals["solver_draws"] += solved
            totals["independent_worlds"] += solved + proposed
            totals["repeated_worlds"] += repeated
        for name, field in REJECTIONS.items():
            value = stats.get(field, 0)
            if type(value) is not int or value < 0:
                raise ValueError(f"invalid {name} rejection count")
            totals[name] += value
        return worlds, attempts, stats

    bot._belief_worlds = observe


class RecoverySide:
    def __init__(self, side):
        self.side = side
        self.env = side.env
        self.name = f"{side.name}-{RECIPE}"
        self.totals = Counter(dict.fromkeys(CENSUS_COUNTS, 0))

    def make(self, seed):
        bot = self.side.make(seed)
        observe_recovery(bot, self.totals)
        return bot


def capture_deal(seed, seed0, defender, faithful):
    from s167_duel import play_mirror

    mirrors = []
    for mirror in (0, 1):
        recovery = RecoverySide(faithful)
        room = play_mirror(seed, seed0, mirror, defender, recovery)
        if not recovery.totals["draws"] or room["names"]["ex"] != recovery.name:
            raise ValueError("paired room did not exercise the research recovery arm")
        mirrors.append(dict(room, solver_census=dict(recovery.totals)))
    return mirrors


def capture_slot(seed, seed0, kind, defender, faithful):
    """Capture both mirrors under one complete reserved seed identity."""
    return dict(schema=SLOT_SCHEMA, seed=seed, arm="F", kind=kind, status="complete",
                names=dict(ex=f"{faithful.name}-{RECIPE}", defender=defender.name),
                mirrors=capture_deal(seed, seed0, defender, faithful))


def write_seed(seed, slots, ctx):
    """Publish one paired result using the reservation supplied by the supervisor."""
    from s167_worker import sides
    from worker import publish

    seed0, deals, kind = ctx["seed0"], ctx["deals"], ctx["kind"]
    if type(seed) is not int or not seed0 <= seed < seed0 + deals:
        raise ValueError(f"seed {seed!r} outside the recovery reservation")
    directory = Path(slots) / str(seed)
    directory.mkdir()
    try:
        defender, faithful = sides("F", ctx["directories"])
        payload = json.dumps(capture_slot(seed, seed0, kind, defender, faithful), allow_nan=False)
    except Exception as exc:
        fault = dict(schema=SLOT_SCHEMA, seed=seed, arm="F", kind=kind, status="fault",
                     error=type(exc).__name__, detail=str(exc)[:500])
        publish(directory, json.dumps(fault))
        raise
    return seed, publish(directory, payload)
