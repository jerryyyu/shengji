from itertools import product
from types import SimpleNamespace

import numpy as np

from dev.s176.case_mass import BoundedDeals
from dev.s176.refusal_cases import refusal_cases
from shengji.ai.history_legality import first_throw_violation, throw_events
from shengji.ai.refusal import Refusal, refusal_consistent
from shengji.engine.cards import Ordering
from shengji.engine.legal import validate_lead
from shengji.engine.round import Trick, TrickPlay
from shengji.rl.encode import CARD_INDEX


def test_overlapping_witnesses_and_repeated_notices_partition_engine_results():
    order = Ordering("S", "2")
    attempt = ["D7", "DA", "DA"]
    acting_seat = 1
    own_hand = ["C4"]
    hidden = ("D8", "D9", "H4", "H5")
    true_hands = [["DA", "DA", "H4"], own_hand, ["D8"], ["D9"]]
    forced, notice = validate_lead(attempt, ["D7", *true_hands[0]], true_hands[1:], order)
    assert forced == ["D7"] and notice
    refused = Refusal(0, tuple(attempt), tuple(forced), 0)

    rnd = SimpleNamespace(ordering=order, hands=true_hands,
                          history=[], trick=Trick(0, [TrickPlay(0, forced)]))
    free_counts = np.zeros(54, dtype=np.int64)
    mask = np.zeros((54, 4), dtype=bool)
    known = np.zeros_like(mask, dtype=np.int64)
    known[CARD_INDEX["DA"], 2] = 2
    for code in hidden:
        free_counts[CARD_INDEX[code]] = 1
        mask[CARD_INDEX[code]] = True
    sizes = np.ones(4, dtype=np.int64)
    inp = dict(n_c=free_counts, K=known, sizes=sizes)
    cases = list(refusal_cases(rnd, acting_seat, [refused, refused], inp, mask))
    assert len(cases) == 4

    memberships = 0
    for receivers in product(range(4), repeat=len(hidden)):
        if len(set(receivers)) != 4:
            continue
        held = np.zeros_like(known)
        hands = [["DA", "DA"], own_hand, [], []]
        for code, receiver in zip(hidden, receivers, strict=True):
            held[CARD_INDEX[code], receiver] = 1
            if receiver != 3:
                hands[(acting_seat + receiver + 1) % 4].append(code)
        matches = sum(bool((lo <= held).all() and (held <= hi).all()) for lo, hi in cases)
        assert matches == int(refusal_consistent(rnd, hands, refused))
        memberships += matches
    assert memberships > 0
    assert sum(BoundedDeals(free_counts, sizes, lo, hi).mass for lo, hi in cases) == memberships

    # When the observing player's own hand witnesses the same refusal,
    # ownership is already known and there is no hidden-case split.
    cases = list(refusal_cases(rnd, 2, [refused, refused], inp, mask))
    assert not cases  # The known DA copies point to the previous observer's seat.
    shifted_known = np.zeros_like(known)
    shifted_known[CARD_INDEX["DA"], 1] = 2
    cases = list(refusal_cases(rnd, 2, [refused, refused], {**inp, "K": shifted_known}, mask))
    assert len(cases) == 1


def test_accepted_pair_limit_is_in_the_count_bounds():
    order = Ordering("S", "2")
    lead = ["D3", "D3", "DA"]
    hands = [[], ["D7", "C4"], ["H4", "H5"], ["D7", "C5"]]
    forced, notice = validate_lead(lead, lead, hands[1:], order)
    assert forced == lead and notice is None
    rnd = SimpleNamespace(ordering=order, hands=hands, history=[],
                          trick=Trick(0, [TrickPlay(0, lead)]))
    row = CARD_INDEX["D7"]
    counts = np.zeros(54, dtype=np.int64)
    counts[row] = 2
    mask = np.zeros((54, 4), dtype=bool)
    mask[row] = True
    inp = dict(n_c=counts, K=np.zeros_like(mask, dtype=np.int64), sizes=np.array([0, 0, 2, 0]))
    assert first_throw_violation(throw_events(rnd), hands, order) is None
    assert list(refusal_cases(rnd, 2, [], inp, mask)) == []
    inp["sizes"] = np.array([1, 0, 1, 0])
    [(lower, upper)] = list(refusal_cases(rnd, 2, [], inp, mask))
    assert upper[row].tolist() == [1, 0, 1, 0]
    assert BoundedDeals(counts, inp["sizes"], lower, upper).mass == 2
