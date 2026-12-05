import json
import random
from types import SimpleNamespace

import numpy as np
import pytest

from dev.bd_declare_speed.distill_student import DeclareHead, _positive_regret, _trunk_input, ballot_features, fit_head
from dev.bd_declare_speed.distill_teacher import actor_view
from shengji.engine.round import Round


class CountingTrunk:
    package_sha256 = "test"

    def __init__(self):
        self.calls = 0

    def first_lead_card_states(self, inputs):
        assert len(inputs) == 1 and len(inputs[0]["tok_int"]) == 0
        self.calls += 1
        return np.arange(108, dtype=np.float32).reshape(1, 54, 2), np.zeros((1, 2), np.float32)


def test_actor_input_keeps_unknown_banker_and_never_reads_hidden_cards():
    rnd = Round("2", None, random.Random(0))
    rnd.hands[2] = ["S2"]
    original = actor_view(rnd, 2, False)
    encoded = _trunk_input(json.loads(json.dumps(original)))
    assert encoded["banker"] is None
    rnd.kitty.reverse()
    rnd.deck.reverse()
    encoded_after = _trunk_input(actor_view(rnd, 2, False))
    for key in ("X", "M", "card_feat", "row_card"):
        np.testing.assert_array_equal(encoded_after[key], encoded[key])
    rnd.hands[0] = ["LJ", "LJ"]
    rnd.declare(0, ["LJ", "LJ"])
    assert not np.array_equal(_trunk_input(actor_view(rnd, 2, False))["X"], encoded["X"])


@pytest.mark.parametrize("second_layer,regret_scale", [(False, None), (True, None), (True, 0.009)])
def test_teacher_to_fit_to_live_ballot_uses_one_trunk_and_never_calls_teacher(second_layer, regret_scale):
    pytest.importorskip("torch")
    rnd = Round("2", None, random.Random(0))
    rnd.hands[2] = ["S2"]
    trunk = CountingTrunk()
    row = dict(actor=actor_view(rnd, 2, False), choice="PASS", values=[-0.5, 1.0],
               candidates=[dict(banker=2, trump="S", cards="S2"),
                           dict(banker=0, trump="flip", cards="PASS")])
    head = fit_head(trunk, json.loads(json.dumps([row])), epochs=120, second_layer=second_layer, regret_scale=regret_scale)
    assert trunk.calls == 1
    payload = json.loads(json.dumps(head.to_payload()))
    assert ("second_weight" in payload) is second_layer
    head = DeclareHead.from_payload(payload)
    scores = head.predict(ballot_features(trunk, row["actor"], row["candidates"]))
    np.testing.assert_allclose(scores[:, 1], row["values"], atol=0.03)
    assert scores[:, 0].argmax() == 1

    bot = SimpleNamespace(declare_gate=lambda *_: (["S2"], True), unified_value_model=trunk)
    assert head.decide(bot, rnd, 2) is None
    assert trunk.calls == 3
    bot.declare_gate = lambda *_: (["S2"], False)
    assert head.decide(bot, rnd, 2) == ["S2"]
    assert trunk.calls == 3



def test_positive_regret_uses_teacher_margin_and_value_gap():
    torch = pytest.importorskip("torch")
    values = torch.tensor([[0.4, 0.399, 0.3, 0.41]])
    costs = _positive_regret(values, torch.tensor([0]))
    np.testing.assert_allclose(costs.numpy(), [[0, 0.001, 0.1, 0]], atol=1e-7)
