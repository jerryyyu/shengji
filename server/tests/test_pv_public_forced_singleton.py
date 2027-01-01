from copy import deepcopy
import random

import numpy as np
import pytest

from shengji.engine.cards import Ordering, make_deck
from shengji.engine.round import Round, Trick, TrickPlay
from shengji.train.policy_value_search import PolicyValueBot, _public_forced_singleton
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


def select(rnd, acts, means, *, enabled=True, exact=True):
    return decision(rnd, acts, means, enabled=enabled, exact=exact)[1]


def decision(rnd, acts, means, *, enabled=True, exact=True):
    bot = PolicyValueBot(predict, evaluator=ZeroEvaluator(), doomed_throw_reselect=True,
                         doomed_throw_reselect_exact_guard=True, public_forced_singleton=enabled)
    worlds = [(rnd.hands, rnd.buried)]
    i = bot._select(rnd, 3, acts, np.array(means), worlds, exact=exact)
    return i, bot._played_cards(acts[i]), bot._doomed_throw_record()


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
    assert select(rnd, [throw, ["C7"], ["BJ"]], [2, 1.99, 1]) == throw
    assert select(rnd, [throw, ["BJ"]], [2, 1]) == throw
    assert select(rnd, [throw, ["BJ"]], [2, 2]) == ["BJ"]
    # An alternative that meets the floor keeps the ordinary re-selection priority.
    assert select(rnd, [throw, ["C7"], ["BJ"]], [2, 2, 2]) == ["BJ"]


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
    assert select(rnd, [throw, ["SK"]], [2, 1]) == throw
    rnd.play(3, throw)
    assert rnd.notice["forced"] == ["SQ"]


def test_nonexact_reselection_is_unchanged():
    rnd = position()
    acts = [["BJ", "C7"], ["BJ"]]
    assert select(rnd, acts, [2, 1], exact=False) == select(
        rnd, acts, [2, 1], exact=False, enabled=False)
