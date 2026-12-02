from collections import Counter
import json
from types import SimpleNamespace

import numpy as np
import pytest

from dev.s176.legal_fallback import solve_world
from dev.s176.short_pair_caps import ShortPairProposal, draw_capped_worlds, follow_copy_caps
from dev.s176.short_pair_replay import regenerate_short_pair
from server.scripts import belief_debug
from shengji.ai import belief_numpy, history_legality
from shengji.ai.mcbot import MCBot
from shengji.ai.memory import Memory
from shengji.engine.cards import Ordering
from shengji.engine.legal import validate_follow, validate_lead
from shengji.engine.round import Trick, TrickPlay
from shengji.harvest.trajectory import pv_fields_from_record
from shengji.rl.encode import CARD_INDEX
from shengji.train.belief_seq import BeliefSeqError


def test_draw_checks_residual_capacity_even_with_positive_mass():
    counts = np.array([2, 1])
    caps = np.array([[1, 1, 1, 0], [1, 0, 0, 0]])
    sizes = np.array([1, 1, 1, 0])
    weights = np.array([[1, 0, 0, 0], [1, 0, 0, 0]])
    sampled = draw_capped_worlds(weights, counts, caps > 0, sizes, 16,
                                 np.random.default_rng(4), caps=caps)
    expected = np.broadcast_to([[0, 1, 1, 0], [1, 0, 0, 0]], sampled.shape)
    np.testing.assert_array_equal(sampled, expected)
    with pytest.raises(BeliefSeqError, match="infeasible capped world inputs"):
        draw_capped_worlds(weights, counts, caps > 0, [2, 0, 0, 1], 1,
                           np.random.default_rng(4), caps=caps)


@pytest.mark.parametrize("faithful,capacity", [(False, False), (True, False), (False, True)])
def test_short_pair_caps_reach_decoded_draw_and_history_consumer(monkeypatch, faithful, capacity):
    order = Ordering("S", "2")
    observer = 2
    lead = ["H3", "H3"]
    played_cards = [lead, ["H4", "H5"], ["H7", "H8"], ["H10", "H10"]]
    hands = [["H4", "HJ", "D6"], ["H9", "HJ", "D7"],
             ["C8", "C9", "C10"], ["H9", "D8", "DQ"]]
    rnd = SimpleNamespace(
        ordering=order, hands=hands, buried=[], trick=Trick(0), banker=observer,
        declaration=None, deck=[code for cards in played_cards + hands for code in cards],
        history=[Trick(0, [TrickPlay(seat, cards) for seat, cards in enumerate(played_cards)])],
    )
    throw_time = [cards + hand for cards, hand in zip(played_cards, hands, strict=True)]
    assert validate_lead(lead, throw_time[0], throw_time[1:], order) == (lead, None)
    for seat in (1, 2, 3):
        validate_follow(played_cards[seat], throw_time[seat], lead, order)
    follows = history_legality.follow_events(rnd, observer)
    assert history_legality.first_violation(follows, hands, order) is None
    bad_hands = [hands[0], ["H9", "H9", "HJ"], hands[2], ["D7", "D8", "DQ"]]
    assert history_legality.first_violation(follows, bad_hands, order) == 0

    inp = dict(n_c=np.zeros(54, dtype=int), sizes=np.array([3, 2, 2, 0]),
               K=np.zeros((54, 4), dtype=int), M=np.zeros((54, 4), dtype=bool))
    for receiver, holder in enumerate((3, 0, 1)):
        for code in hands[holder]:
            inp["n_c"][CARD_INDEX[code]] += 1
            inp["M"][CARD_INDEX[code], :3] = True
    row = CARD_INDEX["H9"]
    later = CARD_INDEX["H4"]
    pinned = CARD_INDEX["D6"]
    pinned_pair = CARD_INDEX["HJ"]
    inp["K"][pinned, 1] = 1
    inp["K"][pinned_pair, 2] = 1
    inp["n_c"][[pinned, pinned_pair]] -= 1
    # Favor the unobserved H9 pair at seat 1, which the card-count cap must stop.
    weights = np.where(inp["M"], 1.0, 0.0)
    weights[row, 2] = 100
    model = SimpleNamespace(marginals=lambda _: weights)
    monkeypatch.setattr(belief_numpy, "belief_memory", lambda *args, **kwargs: None)
    monkeypatch.setattr(belief_numpy, "decision_inputs", lambda *args, **kwargs: inp)

    options = dict(seed=9, batch=24, prep_telemetry=True, faithful=faithful, capacity=capacity)
    proposal = ShortPairProposal(model, rnd, observer, **options)
    assert proposal.free_copy_caps[row].tolist() == [2, 2, 1, 2]
    assert proposal.M[row, 2]
    assert not proposal.M[later, 2]
    assert belief_numpy.log_fields(proposal)["belief_receiver_exclusions"] == [[later, 2], [pinned_pair, 2]]
    assert inp["M"][later, 2]

    worlds, _, stats = history_legality.sample_worlds_history_legal(
        SimpleNamespace(SAMPLE_ATTEMPT_FACTOR=1), rnd, observer, 24, mem=None,
        propose=proposal, valid_fill=True, throws=True,
        complete=lambda rnd, seat, drawn, buried: [drawn.get(s, hands[seat]) for s in range(4)],
    )
    assert stats["history_rejections"] == stats["history_resampled_worlds"] == 0
    assert len({tuple(tuple(ids) for ids in world) for world, _ in worlds}) > 1
    for world, kitty in worlds:
        assert not kitty
        assert list(map(len, world)) == list(map(len, hands))
        assert Counter(c for hand in world for c in hand) == Counter(c for hand in hands for c in hand)
        assert "D6" in world[0] and "H4" not in world[1] and world[1].count("H9") <= 1
        assert world[1].count("HJ") == 1
        assert history_legality.first_violation(follows, world, order) is None
    capped_pin = {**inp, "K": inp["K"].copy(), "n_c": inp["n_c"].copy()}
    capped_pin["K"][row, 2] = 1
    capped_pin["n_c"][row] -= 1
    assert follow_copy_caps(rnd, observer, capped_pin)[row].tolist() == [1, 1, 0, 1]
    capped_pin["K"][later, 2] = 1
    capped_pin["n_c"][later] -= 1
    with pytest.raises(belief_numpy.BeliefNumpyError, match="known copies contradict"):
        follow_copy_caps(rnd, observer, capped_pin)
    if faithful:
        # Recovery must use the same hard input bounds, even with a permissive
        # callback and a scorer that prefers a pair in the capped hand.
        witness, buried = solve_world(proposal, lambda *_: True, None)
        assert not buried and witness[1].count("H9") <= 1

    # Exercise the replay boundary with the same existing draw constraints,
    # history consumer and trajectory field projection that record the proposal.
    recorded = ShortPairProposal(model, rnd, observer, **options,
                                 forbidden=history_legality.draw_constraints(rnd, observer))
    count = options["batch"]
    history_options = {"recover": solve_world} if faithful else {}
    expected, _, stats = history_legality.sample_worlds_history_legal(
        MCBot(seed=0), rnd, observer, count, mem=Memory(rnd, observer),
        propose=recorded, constrain=True, valid_fill=True, throws=True, **history_options,
    )
    rec = {**stats, **belief_numpy.log_fields(recorded), "belief_seed": options["seed"],
           "belief_proposed": recorded.drawn, "worlds": count, "admitted": [["C8"]],
           "admitted_indices": [0], "selected_index": 0, "played": ["C8"], "value_means": [0.0]}
    _, _, values = pv_fields_from_record(rec, rec["admitted"])
    fields = belief_debug.shard_fields(json.loads(json.dumps({"action_values": values})))
    receipt = fields["belief_draw_constraints"]
    assert receipt["copy_caps"] == [[row, 2, 1]]
    assert fields["belief_receiver_exclusions"] == [[pinned_pair, 2]]
    with pytest.raises(belief_debug.BeliefDebugError, match="unsupported belief draw constraints"):
        belief_debug.regenerate(model, rnd, observer, fields, count)
    restored, worlds, restored_stats, fill = regenerate_short_pair(model, rnd, observer, fields, count)
    assert worlds == expected and restored_stats == stats and fill == 0
    assert restored.draw_constraints_receipt() == receipt
    assert np.array_equal(restored.M, recorded.M)
    assert np.array_equal(restored.Q, recorded.Q)
    with pytest.raises(belief_debug.BeliefDebugError, match="mask omits a zero copy cap"):
        regenerate_short_pair(model, rnd, observer, {**fields, "belief_receiver_exclusions": []}, count)
    corrupted = {**fields, "belief_draw_constraints": {**receipt, "copy_caps": [[row, 2, True]]}}
    with pytest.raises(belief_debug.BeliefDebugError, match="do not match public history"):
        regenerate_short_pair(model, rnd, observer, corrupted, count)
