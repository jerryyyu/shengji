"""Regenerate a versioned short-pair belief receipt on its public history."""

from dev.s176.legal_fallback import solve_world
from dev.s176.short_pair_caps import ShortPairProposal
from server.scripts.belief_debug import BeliefDebugError, regenerate


def regenerate_short_pair(model, rnd, seat, fields, worlds):
    recover = solve_world if "history_solver_worlds" in fields else None
    result = regenerate(model, rnd, seat, fields, worlds, proposal_type=ShortPairProposal,
                        recover=recover)
    _, _, stats, _ = result
    for field in ("history_solver_worlds", "history_proposal_worlds"):
        if field in fields and fields[field] != stats.get(field):
            raise BeliefDebugError(f"regenerated short-pair receipt differs on {field}")
    return result
