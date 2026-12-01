"""Research proposal conditioning on a public, forced pair with a unique witness."""
from shengji.ai.belief_numpy import BeliefProposal
from shengji.ai.refusal import plays_since
from shengji.rl.encode import CARD_INDEX


def unique_pair_pin(rnd, seat, refusal, inp, mask):
    """Return a required (card row, receiver) only if it needs every free copy."""
    if len(refusal.forced) != 2 or refusal.forced[0] != refusal.forced[1]:
        return None
    forced = refusal.forced[0]
    order = rnd.ordering
    suit, floor = order.eff_suit(forced), order.level(forced)
    since = plays_since(rnd, refusal.trick_index)
    witness = None
    for code, row in CARD_INDEX.items():
        if order.eff_suit(code) != suit or order.level(code) <= floor:
            continue
        free = inp["n_c"][row]
        for other in range(4):
            if other == refusal.seat:
                continue
            seen = since[other][code]
            if other == seat:
                if seen + rnd.hands[seat].count(code) >= 2:
                    return None
                continue
            receiver = (other - seat) % 4 - 1
            need = 2 - seen - inp["K"][row, receiver]
            if need <= 0:
                return None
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
