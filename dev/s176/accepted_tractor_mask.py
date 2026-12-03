"""Research proposal using known copies to condition accepted tractor throws."""

from dev.s176.single_witness import SingleWitnessProposal
from shengji.ai.belief_constraints import compile_accepted_throws
from shengji.ai.history_legality import throw_events
from shengji.rl.encode import CARD_INDEX


def _forbidden_last_copy(run, receiver, known, free):
    """Identify the only literal that still needs a free card in this receiver."""
    row = None
    for literal in run:
        candidate = CARD_INDEX[literal.code]
        needed = literal.minimum - known[candidate, receiver]
        if needed <= 0:
            continue
        if row is not None or needed != 1 or free[candidate] != 1:
            return None
        row = candidate
    return row


def condition_accepted_tractor_mask(rnd, seat, inp, mask):
    """Exclude a receiver if one free copy would complete its beating tractor."""
    constraints = compile_accepted_throws(throw_events(rnd), rnd.ordering)
    for run in constraints.forbidden_tractors:
        # A compiled run is a same-hand conjunction. Empty runs and the
        # observer's own hand have no receiver edge to condition.
        if not run or run[0].holder == seat:
            continue
        receiver = (run[0].holder - seat) % 4 - 1
        row = _forbidden_last_copy(run, receiver, inp["K"], inp["n_c"])
        if row is not None:
            mask[row, receiver] = False


class AcceptedTractorProposal(SingleWitnessProposal):
    """Condition the research draw on resolved accepted-tractor clauses."""

    def _draw_inputs(self, inp, mask):
        # Apply negative clauses before the singleton and pair witnesses
        # consult the set of feasible receivers.
        if self._unconditioned_mask is None:
            self._unconditioned_mask = mask.copy()
        conditioned = mask.copy()
        condition_accepted_tractor_mask(self.rnd, self.seat, inp, conditioned)
        return super()._draw_inputs(inp, conditioned)
