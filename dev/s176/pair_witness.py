"""Research proposal conditioning on a public, forced pair with a unique witness."""
from shengji.ai.belief_numpy import BeliefProposal
from shengji.ai.belief_constraints import PairRefusalConstraints, compile_refusal
from shengji.rl.encode import CARD_INDEX


def unique_pair_pin(rnd, seat, refusal, inp, mask):
    """Return a required (card row, receiver) only if it needs every free copy."""
    if len(refusal.forced) != 2:
        return None
    constraint = compile_refusal(rnd, refusal)
    if not isinstance(constraint, PairRefusalConstraints):
        return None

    witness = None
    for literal in constraint.witness:
        if literal.holder == seat:
            if rnd.hands[seat].count(literal.code) >= literal.minimum:
                return None
            continue
        row = CARD_INDEX[literal.code]
        receiver = (literal.holder - seat) % 4 - 1
        need = literal.minimum - inp["K"][row, receiver]
        if need <= 0:
            return None
        free = inp["n_c"][row]
        if not mask[row, receiver] or need > min(free, inp["sizes"][receiver]):
            continue
        if witness is not None or need != free:
            return None
        witness = row, receiver
    return witness


def condition_pair_witnesses(rnd, seat, refusals, inp, mask):
    """Apply unique pair pins in ledger order, returning the number of pins."""
    pins = 0
    for refusal in refusals:
        pin = unique_pair_pin(rnd, seat, refusal, inp, mask)
        if pin is not None:
            row, receiver = pin
            mask[row] = False
            mask[row, receiver] = True
            pins += 1
    return pins


class PairWitnessProposal(BeliefProposal):
    """Apply refusal evidence after model inference and before the ordinary draw."""

    def __init__(self, model, rnd, seat, refusals=(), **kwargs):
        self.refusals = tuple(refusals)
        super().__init__(model, rnd, seat, self.refusals, **kwargs)

    def _draw_inputs(self, inp, mask):
        mask = mask.copy()
        condition_pair_witnesses(self.rnd, self.seat, self.refusals, inp, mask)
        return inp, mask
