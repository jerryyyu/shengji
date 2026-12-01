from copy import deepcopy

import pytest

from dev.s178 import lead_anchor, lead_errors
from shengji.engine import fast
from shengji.engine.round import actual_play_after
from shengji.harvest.legal import enumerate_legal


@pytest.mark.skipif(not fast.is_active(), reason="R55 uses the compiled engine")
def test_exact_loss_decomposes_over_the_recorded_ballot():
    root = lead_anchor.fixture()
    seat = root.turn
    legal = enumerate_legal(root, seat, cap=None)
    admitted = [["S10", "S10", "SK"]]
    index = legal.actions.index(admitted[0])
    record = dict(admitted=admitted, admitted_indices=[index], played=admitted[0],
                  legal_complete=True, actions=len(legal.actions), value_means=[0.5])
    branch = deepcopy(root)
    previous = branch.last_trick
    branch.play(seat, record["played"])
    committed = actual_play_after(branch, seat, previous)
    result = lead_errors.price(root, record, committed)
    assert result["legal"] == 36 and result["shortlist_loss"] == 2 and result["selection_loss"] == 0
    optimum = list(result["optimal"][0])
    record["admitted"] = [*admitted, optimum]
    record["value_means"].append(0.25)
    record["admitted_indices"].append(legal.actions.index(optimum))
    result = lead_errors.price(root, record, committed)
    assert result["shortlist_loss"] == 0 and result["selection_loss"] == 2
    with pytest.raises(ValueError, match="committed lead"):
        lead_errors.price(root, record, ["BJ"])
    record["admitted_indices"][0] = -1
    with pytest.raises(ValueError, match="legal inventory"):
        lead_errors.price(root, record, committed)
