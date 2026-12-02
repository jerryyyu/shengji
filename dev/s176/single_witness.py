"""Research proposal conditioning on compiled single and pair throw refusals."""

from dev.s176.pair_witness import PairWitnessProposal
from shengji.ai.belief_constraints import SingleRefusalConstraints, compile_refusal
from shengji.rl.encode import CARD_INDEX


def _single_witness_receivers(rnd, seat, constraint, inp, mask):
    row = None
    possible = set()
    for literal in constraint.witness:
        if literal.holder == seat:
            if rnd.hands[seat].count(literal.code) >= literal.minimum:
                return None
            continue
        candidate_row = CARD_INDEX[literal.code]
        receiver = (literal.holder - seat) % 4 - 1
        if inp["K"][candidate_row, receiver] >= literal.minimum:
            return None
        if not (inp["n_c"][candidate_row] and inp["sizes"][receiver] and mask[candidate_row, receiver]):
            continue
        if inp["n_c"][candidate_row] != 1 or (row is not None and row != candidate_row):
            return None
        row = candidate_row
        possible.add(receiver)
    return (row, possible) if possible else None


def condition_single_witnesses(rnd, seat, refusals, inp, mask):
    """Restrict the last free copy of a unique witness code to its possible holders."""
    for refusal in refusals:
        if len(refusal.forced) != 1:
            continue
        constraint = compile_refusal(rnd, refusal)
        if not isinstance(constraint, SingleRefusalConstraints):
            continue
        witnessed = _single_witness_receivers(rnd, seat, constraint, inp, mask)
        if witnessed is not None:
            row, receivers = witnessed
            for receiver in range(mask.shape[1]):
                if receiver not in receivers:
                    mask[row, receiver] = False


class SingleWitnessProposal(PairWitnessProposal):
    """Also condition mixed throws when a forced singleton identifies a free copy."""

    def _draw_inputs(self, inp, mask):
        if self._unconditioned_mask is None:
            self._unconditioned_mask = mask.copy()
        inp, mask = super()._draw_inputs(inp, mask)
        condition_single_witnesses(self.rnd, self.seat, self.refusals, inp, mask)
        return inp, mask
