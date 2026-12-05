"""Public actor inputs and candidate layout shared by declaration heads."""

from types import SimpleNamespace

import numpy as np

from ..ai.belief_numpy import decision_inputs
from ..engine.cards import Ordering, SUITS, card_suit, is_joker
from ..rl.encode import CARD_INDEX
from .value_declare import PASS


class _PublicRound(SimpleNamespace):
    def is_attacker(self, seat):
        return self.banker is not None and seat % 2 != self.banker % 2


def _trunk_input(view):
    seat = view["seat"]
    show = view["declaration"]
    card = show["cards"][0] if show else None
    suit = card_suit(card) if card else None
    hands = [(None,) * count for count in view["hand_sizes"]]
    hands[seat] = view["hand"]
    rnd = _PublicRound(hands=hands, banker=view["banker"], declaration=show,
                       trump_rank=view["trump_rank"], trump_suit=suit,
                       trump_is_nt=bool(card and is_joker(card)),
                       ordering=Ordering(suit, view["trump_rank"]), buried=(),
                       trick=None, history=(), attacker_points=0)
    return decision_inputs(rnd, seat)


def ballot_layout(view, candidates):
    seat = view["seat"]
    held = [CARD_INDEX[card] for card in view["hand"]]
    flags = [view["final"], *((seat + i) % 4 in view["passed"] for i in range(4))]
    options = []
    metadata = np.zeros((len(candidates), 12), dtype=np.float32)
    for index, candidate in enumerate(candidates):
        cards = candidate["cards"]
        indices = [] if cards == PASS else [CARD_INDEX[card] for card in cards.split()]
        options.append(indices)
        metadata[index, :2] = (len(indices), not indices)
        metadata[index, 2 + (candidate["banker"] - seat) % 4] = 1
        metadata[index, 6 + (*SUITS, "NT", "flip").index(candidate["trump"])] = 1
    return held, flags, options, metadata
