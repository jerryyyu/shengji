from types import SimpleNamespace

import numpy as np
import pytest

from dev.s176.pair_witness import PairWitnessProposal
from dev.s176.single_witness import SingleWitnessProposal
from shengji.ai import belief_numpy
from shengji.ai.refusal import Refusal, refusal_consistent
from shengji.engine.cards import Ordering
from shengji.engine.legal import validate_lead
from shengji.engine.round import Trick, TrickPlay
from shengji.rl.encode import CARD_INDEX


@pytest.mark.parametrize("deterministic", [False, True], ids=["two-holders", "one-holder"])
def test_mixed_throw_refusal_reaches_mask_marginals_and_draw(monkeypatch, deterministic):
    order = Ordering("S", "2")
    attempted = ["D7", "DA", "DA"]
    throw_time = [["H6", *attempted], ["C4"], ["D8"], ["H4"]]
    forced, notice = validate_lead(attempted, throw_time[0], throw_time[1:], order)
    assert forced == ["D7"] and notice
    refusal = Refusal(0, tuple(attempted), tuple(forced), 0)
    rnd = SimpleNamespace(ordering=order, history=[], trick=Trick(0, [TrickPlay(0, forced)]),
                          hands=[["DA", "DA", "H6"], ["C4"], ["D8"], ["H4"]], buried=["H5"])
    seat = 1
    beating_row = CARD_INDEX["D8"]
    free_rows = [CARD_INDEX[code] for code in ("D8", "H4", "H5", "H6")]
    inp = dict(n_c=np.zeros(54, dtype=int), sizes=np.ones(4, dtype=int),
               K=np.zeros((54, 4), dtype=int), M=np.zeros((54, 4), dtype=bool))
    inp["n_c"][free_rows] = 1
    inp["M"][free_rows] = True
    inp["M"][beating_row, 1] = not deterministic
    inp["K"][CARD_INDEX["DA"], 2] = 2
    raw = inp["M"] / np.maximum(inp["M"].sum(1, keepdims=True), 1)
    model = SimpleNamespace(marginals=lambda _: raw)
    monkeypatch.setattr(belief_numpy, "belief_memory", lambda *args, **kwargs: None)
    monkeypatch.setattr(belief_numpy, "decision_inputs", lambda *args, **kwargs: inp)

    base = PairWitnessProposal(model, rnd, seat, [refusal], seed=1, batch=4,
                               condition_single_refusals=True, prep_telemetry=True)
    conditioned = SingleWitnessProposal(model, rnd, seat, [refusal], seed=1, batch=4,
                                         condition_single_refusals=True, prep_telemetry=True)
    assert base.P is conditioned.P is raw
    assert base.M[beating_row].tolist() == [True, not deterministic, True, True]
    assert conditioned.M[beating_row].tolist() == [True, not deterministic, False, False]
    assert conditioned.Q[beating_row].tolist() == ([1.0, 0.0, 0.0, 0.0] if deterministic
                                                   else [0.5, 0.5, 0.0, 0.0])
    np.testing.assert_array_equal(base.M, inp["M"])
    excluded = belief_numpy.log_fields(conditioned)["belief_receiver_exclusions"]
    assert excluded == [[beating_row, 2], [beating_row, 3]]
    replay = belief_numpy.BeliefProposal(model, rnd, seat, [refusal], seed=1, batch=4,
                                         replay_receiver_exclusions=excluded, prep_telemetry=True)
    np.testing.assert_array_equal(replay.M, conditioned.M)
    np.testing.assert_array_equal(replay.Q, conditioned.Q)
    for _ in range(4):
        proposed_hands, buried = conditioned(rnd, seat, None)
        hands = [rnd.hands[seat] if holder == seat else proposed_hands[holder] for holder in range(4)]
        assert "D8" not in buried
        assert refusal_consistent(rnd, hands, refusal)


@pytest.mark.parametrize("resolution", ["public", "known", "actor", "terminal", "two-codes", "two-copies"])
def test_single_clause_leaves_mask_open_without_a_required_free_copy(resolution):
    from dev.s176.single_witness import condition_single_witnesses

    order = Ordering("S", "2")
    refusal = Refusal(0, ("D7", "DA", "DA"), ("D7",), 0)
    plays = [TrickPlay(0, ["D7"])]
    hands = [["DA", "DA"], [], [], []]
    rnd = SimpleNamespace(ordering=order, history=[], trick=Trick(0, plays), hands=hands)
    n_c, K = np.zeros(54, dtype=int), np.zeros((54, 4), dtype=int)
    sizes = np.full(4, 2, dtype=int)
    row = CARD_INDEX["D8"]
    n_c[row] = 1
    if resolution == "public":
        plays.append(TrickPlay(2, ["D8"]))
    elif resolution == "known":
        K[row, 0] = 1
    elif resolution == "actor":
        hands[1].append("D8")
    elif resolution == "terminal":
        n_c[row] = 0
        sizes[:] = 0
    elif resolution == "two-codes":
        n_c[CARD_INDEX["D9"]] = 1
    elif resolution == "two-copies":
        n_c[row] = 2
    mask = np.ones((54, 4), dtype=bool)
    condition_single_witnesses(rnd, 1, [refusal], dict(n_c=n_c, K=K, sizes=sizes), mask)
    assert mask.all()
