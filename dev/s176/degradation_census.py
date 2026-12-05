"""S182 research counters at the play belief draw boundary for both arms."""

from collections import Counter


FIELDS = ("draws", "faults", "level1", "level2", "degraded",
          "delivered", "independent", "padding", "fault_worlds")

FAULT_CAUSES = frozenset((
    "draw_exception", "world_count", "invalid_telemetry", "sampler_fallback",
    "unchecked_history", "plain_history_fill", "mixed_history_fallback",
    "unexpected_checked_evidence", "unverified_checked_prefix",
))
HISTORY_COUNTS = ("history_unchecked_worlds", "history_fill_worlds", "history_fallback_worlds")


class _DrawFault(ValueError):
    pass


def new_counts():
    return Counter(dict.fromkeys(FIELDS, 0))


def _ballot(stats, world_count, expected, checked_padding):
    """Return authenticated proposal/padding counts for the exercised draw profile."""
    if world_count != expected:
        raise _DrawFault("world_count")
    belief_fallback = stats.get("belief_fallback")
    history_counts = tuple(stats.get(key) for key in HISTORY_COUNTS)
    if (type(belief_fallback) is not int or belief_fallback < 0
            or any(type(value) is not int or value < 0 for value in history_counts)):
        raise _DrawFault("invalid_telemetry")
    if belief_fallback or stats.get("belief_error") is not None or "belief_degraded_model" in stats:
        raise _DrawFault("sampler_fallback")
    unchecked, fill, fallback = history_counts
    if fallback != unchecked + fill:
        raise _DrawFault("invalid_telemetry")
    if unchecked and fill:
        raise _DrawFault("mixed_history_fallback")
    if unchecked:
        raise _DrawFault("unchecked_history")
    if fill:
        raise _DrawFault("plain_history_fill")
    # These two profiles have no producer for a verified exact-uniform prior.
    # The generic model-error redraw above must never be counted as level 1.
    if not checked_padding:
        if any(key in stats for key in ("history_valid_worlds", "history_resampled_worlds",
                                       "history_solver_worlds", "history_proposal_worlds")):
            raise _DrawFault("unexpected_checked_evidence")
        return world_count, 0
    valid = stats.get("history_valid_worlds")
    padding = stats.get("history_resampled_worlds")
    solver = stats.get("history_solver_worlds", 0)
    proposed = stats.get("history_proposal_worlds", valid if not solver else None)
    if (any(type(value) is not int or value < 0 for value in (valid, padding, solver, proposed))
            or valid + padding != world_count or proposed + solver != valid
            or solver or not proposed):
        raise _DrawFault("unverified_checked_prefix")
    return proposed, padding


def observe_play_draws(bot, totals, fault_causes=None):
    """Count attempts at the actual sampler call, including errors and padded ballots."""
    if not (bot.belief_worlds and bot.world_history_legal and type(bot.worlds) is int and bot.worlds > 0):
        raise ValueError("S182 requires the history-checked belief draw")
    draw = bot._belief_worlds
    checked_padding = bot.history_valid_fill
    expected = bot.worlds

    def fault(cause, delivered=0):
        totals["faults"] += 1
        totals["fault_worlds"] += delivered
        if fault_causes is not None:
            fault_causes[cause] += 1

    def observe(*args, **kwargs):
        totals["draws"] += 1
        try:
            worlds, attempts, stats = draw(*args, **kwargs)
        except Exception:
            fault("draw_exception")
            raise
        delivered = len(worlds)
        totals["delivered"] += delivered
        try:
            independent, padding = _ballot(stats, delivered, expected, checked_padding)
        except _DrawFault as exc:
            fault(str(exc), delivered)
        else:
            totals["independent"] += independent
            totals["padding"] += padding
            totals["level2"] += int(padding > 0)
            totals["degraded"] += int(padding > 0)
        return worlds, attempts, stats

    bot._belief_worlds = observe


class CensusSide:
    def __init__(self, side):
        self.side = side
        self.env = side.env
        self.name = side.name
        self.totals = new_counts()
        self.fault_causes = Counter()

    def make(self, seed):
        bot = self.side.make(seed)
        observe_play_draws(bot, self.totals, self.fault_causes)
        return bot


def capture_mirror(play, seed, seed0, mirror, defender, candidate):
    control, treatment = CensusSide(defender), CensusSide(candidate)
    room = play(seed, seed0, mirror, control, treatment)
    if (room.get("mirror") != mirror or room.get("ex_team") != mirror
            or room.get("names") != {"def": control.name, "ex": treatment.name}):
        raise ValueError("mirror or belief arm identities differ from the paired fixture")
    return dict(room, belief_draws={"def": dict(control.totals), "ex": dict(treatment.totals)},
                belief_draw_fault_causes={"def": dict(control.fault_causes), "ex": dict(treatment.fault_causes)})


def summarize_mirrors(mirrors):
    """Reconcile both arms' evidence and apply the strict per-arm draw ceiling."""
    per_side = {side: new_counts() for side in ("def", "ex")}
    causes_by_side = {side: Counter() for side in per_side}
    with_causes = None
    for room in mirrors:
        has_causes = "belief_draw_fault_causes" in room
        if with_causes is None:
            with_causes = has_causes
        if has_causes != with_causes:
            raise ValueError("mixed belief draw fault-cause evidence")
        causes = room.get("belief_draw_fault_causes")
        if with_causes and (not isinstance(causes, dict) or causes.keys() != per_side.keys()):
            raise ValueError("missing paired belief draw fault causes")
        evidence = room.get("belief_draws")
        if not isinstance(evidence, dict) or evidence.keys() != per_side.keys():
            raise ValueError("missing paired belief draw accounting")
        for side, counts in evidence.items():
            if (not isinstance(counts, dict) or counts.keys() != per_side[side].keys()
                    or any(type(value) is not int or value < 0 for value in counts.values())
                    or not counts["draws"] or counts["level1"] != 0
                    or counts["level2"] != counts["degraded"]
                    or counts["faults"] + counts["degraded"] > counts["draws"]
                    or counts["delivered"] != counts["independent"] + counts["padding"] + counts["fault_worlds"]
                    or counts["independent"] < counts["draws"] - counts["faults"]
                    or counts["padding"] < counts["level2"]
                    or (not counts["level2"] and counts["padding"])
                    or (not counts["faults"] and counts["fault_worlds"])):
                raise ValueError("belief draw accounting does not reconcile")
            if with_causes:
                faults = causes[side]
                if (not isinstance(faults, dict) or not faults.keys() <= FAULT_CAUSES
                        or any(type(value) is not int or value <= 0 for value in faults.values())
                        or sum(faults.values()) != counts["faults"]):
                    raise ValueError("belief draw fault causes do not reconcile")
                causes_by_side[side].update(faults)
            per_side[side].update(counts)
    report = {}
    for side, counts in per_side.items():
        draws = counts["draws"]
        if not draws:
            raise ValueError("the cohort contains no measured draws for both arms")
        report[side] = dict(counts=counts, level1_rate=0.0, level2_rate=counts["level2"] / draws,
                            combined_rate=counts["degraded"] / draws, zero_faults=counts["faults"] == 0,
                            below_ceiling=counts["degraded"] * 1000 < draws)
        if with_causes:
            report[side]["fault_causes"] = dict(causes_by_side[side])
    return report
