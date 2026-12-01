from copy import deepcopy
import random

import numpy as np
import pytest

from shengji.engine.cards import Ordering, make_deck
from shengji.engine.round import Round, Trick, TrickPlay
from shengji.train.policy_value_search import PolicyValueBot, _public_forced_singleton
from shengji.train.pv_search_policy import PVSearchBudgetExceeded
from test_pv_admission_rules import ZeroEvaluator, predict


def position():
    rnd = Round("8", 0, random.Random(4))
    rnd.phase = "play"
    rnd.ordering = Ordering("C", "8")
    rnd.turn = 3
    rnd.trick = Trick(3)
    hand = ["BJ", "C7", "C2", "D6", "DQ", "C4"]
    rest = make_deck()
    for card in hand:
        rest.remove(card)
    random.Random(5).shuffle(rest)
    # Keep the other 19 cards of the actor outside the declared trump suit.
    for card in list(rest):
        if len(hand) < 25 and rnd.ordering.eff_suit(card) != "T":
            rest.remove(card)
            hand.append(card)
    rnd.hands = [rest[:25], rest[25:50], rest[50:75], hand]
    rnd.buried = rest[75:]
    return rnd


def select(rnd, acts, means, *, enabled=True, off_ballot=False, exact=True):
    return decision(rnd, acts, means, enabled=enabled, off_ballot=off_ballot, exact=exact)[1]


def decision(rnd, acts, means, *, enabled=True, off_ballot=False, exact=True, check_budget=None):
    bot = PolicyValueBot(predict, evaluator=ZeroEvaluator(), doomed_throw_reselect=True,
                         doomed_throw_reselect_exact_guard=True, public_forced_singleton=enabled,
                         public_forced_singleton_off_ballot=off_ballot)
    worlds = [(rnd.hands, rnd.buried)]
    i = bot._select(rnd, 3, acts, np.array(means), worlds, exact=exact, check_budget=check_budget)
    return i, bot._swap_doomed_throw(rnd, 3, acts[i], worlds), bot._doomed_throw_record()


def test_exact_alias_submits_the_committed_card_without_showing_the_big_joker():
    original = position()
    revised = deepcopy(original)
    acts = [["BJ", "C7"], ["C7"], ["BJ"]]
    means = [2.09375, 2.09375, 1.953125]
    original.play(3, select(original, acts, means, enabled=False))
    revised.play(3, select(revised, acts, means))
    assert original.hands == revised.hands and original.trick == revised.trick
    assert original.notice["attempted"] == ["BJ", "C7"] and original.notice["forced"] == ["C7"]
    assert revised.notice is None


def test_admitted_alias_must_tie_the_exact_floor():
    rnd = position()
    throw = ["BJ", "C7"]
    assert select(rnd, [throw, ["C7"], ["BJ"]], [2, 1.99, 1], off_ballot=True) == throw
    assert select(rnd, [throw, ["BJ"]], [2, 1]) == throw
    assert select(rnd, [throw, ["BJ"]], [2, 2], off_ballot=True) == ["BJ"]
    # An alternative that meets the floor keeps the ordinary re-selection priority.
    assert select(rnd, [throw, ["C7"], ["BJ"]], [2, 2, 2], off_ballot=True) == ["BJ"]


@pytest.mark.parametrize("other_throw_ties", [False, True])
def test_off_ballot_singleton_replays_same_trick_without_a_notice(other_throw_ties):
    original = position()
    revised = deepcopy(original)
    acts = [["BJ", "C7"], ["C2", "C4"], ["BJ"]]
    means = [2.0, 2.0 if other_throw_ties else 1.0, 1.0]
    original.play(3, select(original, acts, means))
    winner, played, record = decision(revised, acts, means, off_ballot=True)
    revised.play(3, played)

    assert played == ["C7"] and played not in acts
    assert winner == 0 and record["doomed_throw_reselect_fallback_forced"] is True
    assert record["doomed_throw_reselect_to"] == "C7"
    assert record["doomed_throw_reselect_doomed_candidates"] == (2 if other_throw_ties else 0)
    assert original.hands == revised.hands and original.trick == revised.trick
    assert original.notice["attempted"] == ["BJ", "C7"] and original.notice["forced"] == ["C7"]
    assert revised.notice is None


def test_harvest_keeps_the_off_ballot_singleton_as_a_point_mass():
    from collections import Counter
    from types import SimpleNamespace

    from shengji.harvest.trajectory import _play_fields

    rnd = position()
    acts = [["BJ", "C7"], ["BJ"]]
    winner, played, reselect = decision(rnd, acts, [2, 1], off_ballot=True)
    bot = SimpleNamespace(
        last_decision_record=dict(reselect, schema="pv-search-decision-v1", admitted=acts,
                                  admitted_indices=[0, 1], selected_index=winner, played=played),
        last_ballot=acts, last_legal=None, last_exploration=None, last_widening=None,
        production_probe=None, WIDEN=(),
    )
    stats = Counter()
    row = _play_fields({}, "synthetic", 0, 0, rnd, 3, [], played, bot, 64, stats)
    assert stats["doomed_throw_fallback"] == 1
    assert row["ballot"] == [row["action"]] == [["C7"]]
    assert row["allocation"]["searched"] is False
    assert row["allocation"]["weights"] == [1.0]
    assert row["action_values"] is None


def test_off_ballot_override_respects_the_publish_deadline():
    rnd = position()
    throw = ["BJ", "C7"]

    def expire():
        raise PVSearchBudgetExceeded("expired at publication")

    winner, played, record = decision(rnd, [throw, ["BJ"]], [2, 1], off_ballot=True, check_budget=expire)
    assert (winner, played) == (0, throw)
    assert record["doomed_throw_reselect_abandoned"] == "budget"
    assert record["doomed_throw_reselect_fallback_forced"] is False


@pytest.mark.parametrize("higher_in_kitty", [True, False])
def test_unknown_kitty_must_be_too_small_for_all_higher_cards(higher_in_kitty):
    rnd = position()
    rnd.hands[3] = ["SK", "S9"]
    # The plain spades above nine are 10, J, Q, K, A. One king is held.
    assert _public_forced_singleton(rnd, 3, ["S9", "SK"]) == ["S9"]
    rnd.history = [Trick(0, [TrickPlay(0, ["S10"])])]
    rnd.buried = (["SA"] if higher_in_kitty else ["D2"]) * 2
    assert _public_forced_singleton(rnd, 3, ["S9", "SK"]) is None
    rnd.banker = 3
    assert _public_forced_singleton(rnd, 3, ["S9", "SK"]) == ["S9"]


def test_sampled_refusal_alone_does_not_change_the_submitted_lead():
    rnd = position()
    rnd.hands[3] = ["SQ", "SK", "D2"]
    rnd.hands[0] = ["SA"]
    throw = ["SQ", "SK"]
    assert _public_forced_singleton(rnd, 3, throw) is None
    assert select(rnd, [throw, ["SQ"], ["SK"]], [2, 2, 1]) == throw
    assert select(rnd, [throw, ["SK"]], [2, 1], off_ballot=True) == throw
    rnd.play(3, throw)
    assert rnd.notice["forced"] == ["SQ"]


def test_nonexact_reselection_is_unchanged():
    rnd = position()
    acts = [["BJ", "C7"], ["BJ"]]
    assert select(rnd, acts, [2, 1], exact=False, off_ballot=True) == select(
        rnd, acts, [2, 1], exact=False, enabled=False)
