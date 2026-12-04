"""Capture legal-world recovery evidence while playing the paired faithful-draw control."""

from collections import Counter

from .legal_fallback import RECIPE, bind_legal_fallback


REJECTIONS = {
    "follow": "history_rejections",
    "accepted_throw": "history_throw_rejections",
    "refused_throw": "refusal_rejections",
    "copy_cap": "history_cap_rejected",
}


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
        if not faults:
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
        self.totals = Counter(dict.fromkeys(
            ("draws", "delivered_worlds", "belief_faults", "solver_draws",
             "independent_worlds", "repeated_worlds", *REJECTIONS), 0))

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
