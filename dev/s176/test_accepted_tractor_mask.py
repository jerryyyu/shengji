from types import SimpleNamespace

import numpy as np
import pytest

from dev.s176.accepted_tractor_mask import AcceptedTractorProposal
from dev.s176.single_witness import SingleWitnessProposal
from shengji.ai import belief_numpy
from shengji.ai.history_legality import first_throw_violation, throw_events
from shengji.engine.cards import Ordering
from shengji.engine.legal import validate_follow, validate_lead
from shengji.engine.round import Trick, TrickPlay
from shengji.rl.encode import CARD_INDEX


@pytest.mark.parametrize("pinned", [True, False])
def test_known_same_holder_pair_reaches_research_draw(monkeypatch, pinned):
    order = Ordering("S", "2")
    lead = ["S3", "S3", "S4", "S4", "BJ"]
    observer, holder, other = 1, 2, 3
    cards_by_seat = [lead, ["C4", "C5", "C6", "C7", "C8"],
                     ["H2", "H2", "S8", "SJ", "SK"], ["S5", "S6", "S7", "S9", "S10"]]
    history = [Trick(0, [TrickPlay(seat, cards) for seat, cards in enumerate(cards_by_seat)])]
    hands = [[], ["C3"], ["S2", "D7"], ["S2"]]
    rnd = SimpleNamespace(ordering=order, history=history, trick=Trick(0), hands=hands, buried=[])
    full = [public + hand for public, hand in zip(cards_by_seat, hands, strict=True)]
    assert validate_lead(lead, full[0], full[1:], order) == (lead, None)
    for seat in (observer, holder, other):
        validate_follow(cards_by_seat[seat], full[seat], lead, order)
    events = throw_events(rnd)
    assert first_throw_violation(events, hands, order) is None
    assert first_throw_violation(events, [[], ["C3"], ["S2", "S2"], ["D7"]], order) == 0

    row = CARD_INDEX["S2"]
    filler = CARD_INDEX["D7"]
    inp = dict(n_c=np.zeros(54, dtype=int), sizes=np.array([1 + (not pinned), 1, 0, 0]),
               K=np.zeros((54, 4), dtype=int), M=np.zeros((54, 4), dtype=bool))
    inp["K"][row, 0] = int(pinned)
    inp["n_c"][row] = 2 - int(pinned)
    inp["n_c"][filler] = 1
    inp["M"][[row, filler], :2] = True
    raw = inp["M"] / np.maximum(inp["M"].sum(1, keepdims=True), 1)
    model = SimpleNamespace(marginals=lambda _: raw)
    monkeypatch.setattr(belief_numpy, "belief_memory", lambda *args, **kwargs: None)
    monkeypatch.setattr(belief_numpy, "decision_inputs", lambda *args, **kwargs: inp)
    options = dict(seed=1, batch=4, prep_telemetry=True, condition_accepted_throws=True)
    served_mask = SingleWitnessProposal(model, rnd, observer, **options)
    candidate = AcceptedTractorProposal(model, rnd, observer, **options)

    assert served_mask.M[row].tolist() == [True, True, False, False]
    assert candidate.M[row].tolist() == [not pinned, True, False, False]
    np.testing.assert_array_equal(inp["M"], served_mask.M)
    if pinned:
        assert candidate.Q[row].tolist() == [0, 1, 0, 0]
        fields = belief_numpy.log_fields(candidate)
        assert fields["belief_receiver_exclusions"] == [[row, 0]]
        replay = belief_numpy.BeliefProposal(model, rnd, observer, seed=1, batch=4,
                                             replay_receiver_exclusions=fields["belief_receiver_exclusions"])
        np.testing.assert_array_equal(replay.M, candidate.M)
        np.testing.assert_array_equal(replay.Q, candidate.Q)
        for _ in range(4):
            drawn, _ = candidate(rnd, observer, None)
            assert drawn[holder].count("S2") == 1
            assert first_throw_violation(events, [drawn[i] if i != observer else hands[i]
                                                 for i in range(4)], order) is None
