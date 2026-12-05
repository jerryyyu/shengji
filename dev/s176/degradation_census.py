"""S182 research counters at the play belief draw boundary for both arms."""

from collections import Counter


FIELDS = ("draws", "faults", "level1", "level2", "degraded",
          "delivered", "independent", "padding", "fault_worlds")


def new_counts():
    return Counter(dict.fromkeys(FIELDS, 0))


def _ballot(stats, world_count, expected, checked_padding):
    """Return authenticated proposal/padding counts for the exercised draw profile."""
    if (world_count != expected or type(stats.get("belief_fallback")) is not int
            or stats["belief_fallback"] != 0 or stats.get("belief_error") is not None
            or any(type(stats.get(key)) is not int or stats[key] != 0 for key in
                   ("history_unchecked_worlds", "history_fill_worlds", "history_fallback_worlds"))
            or "belief_degraded_model" in stats):
        raise ValueError("unverified belief draw")
    # These two profiles have no producer for a verified exact-uniform prior.
    # The generic model-error redraw above must never be counted as level 1.
    if not checked_padding:
        if any(key in stats for key in ("history_valid_worlds", "history_resampled_worlds",
                                       "history_solver_worlds", "history_proposal_worlds")):
            raise ValueError("legacy draw contains unexpected valid-fill evidence")
        return world_count, 0
    valid = stats.get("history_valid_worlds")
    padding = stats.get("history_resampled_worlds")
    solver = stats.get("history_solver_worlds", 0)
    proposed = stats.get("history_proposal_worlds", valid if not solver else None)
    if (any(type(value) is not int or value < 0 for value in (valid, padding, solver, proposed))
            or valid + padding != world_count or proposed + solver != valid
            or solver or not proposed):
        raise ValueError("draw lacks a reconciled independently sampled prefix")
    return proposed, padding


def observe_play_draws(bot, totals):
    """Count attempts at the actual sampler call, including errors and padded ballots."""
    if not (bot.belief_worlds and bot.world_history_legal and type(bot.worlds) is int and bot.worlds > 0):
        raise ValueError("S182 requires the history-checked belief draw")
    draw = bot._belief_worlds
    checked_padding = bot.history_valid_fill
    expected = bot.worlds

    def observe(*args, **kwargs):
        totals["draws"] += 1
        try:
            worlds, attempts, stats = draw(*args, **kwargs)
        except Exception:
            totals["faults"] += 1
            raise
        delivered = len(worlds)
        totals["delivered"] += delivered
        try:
            independent, padding = _ballot(stats, delivered, expected, checked_padding)
        except ValueError:
            totals["faults"] += 1
            totals["fault_worlds"] += delivered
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

    def make(self, seed):
        bot = self.side.make(seed)
        observe_play_draws(bot, self.totals)
        return bot


def capture_mirror(play, seed, seed0, mirror, defender, candidate):
    control, treatment = CensusSide(defender), CensusSide(candidate)
    room = play(seed, seed0, mirror, control, treatment)
    if (room.get("mirror") != mirror or room.get("ex_team") != mirror
            or room.get("names") != {"def": control.name, "ex": treatment.name}):
        raise ValueError("mirror or belief arm identities differ from the paired fixture")
    return dict(room, belief_draws={"def": dict(control.totals), "ex": dict(treatment.totals)})


def summarize_mirrors(mirrors):
    """Reconcile both arms' evidence and apply the strict per-arm draw ceiling."""
    per_side = {side: new_counts() for side in ("def", "ex")}
    for room in mirrors:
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
            per_side[side].update(counts)
    report = {}
    for side, counts in per_side.items():
        draws = counts["draws"]
        if not draws:
            raise ValueError("the cohort contains no measured draws for both arms")
        report[side] = dict(counts=counts, level1_rate=0.0, level2_rate=counts["level2"] / draws,
                            combined_rate=counts["degraded"] / draws, zero_faults=counts["faults"] == 0,
                            below_ceiling=counts["degraded"] * 1000 < draws)
    return report
