"""Suit grouping and bury scores preserve hand order across ties."""

import random
from collections import Counter
from itertools import product

from shengji.ai import heuristic
from shengji.ai.smart import SmartBot
from shengji.engine import fast
from shengji.engine.cards import BJ, RANKS, TRUMP, Ordering, make_deck, points
from shengji.engine.legal import suit_cards
from shengji.engine.round import Round

from test_heuristic_lead_prefilter import _pure_lead, _round


def _old_groups(hand, ordering):
    return {s: suit_cards(hand, s, ordering)
            for s in (*heuristic.PLAIN_SUITS, TRUMP)}


def test_partition_matches_stable_filters_for_every_trump_configuration():
    rng = random.Random(20261006)
    deck = make_deck()
    for suit in (None, *heuristic.PLAIN_SUITS):
        for rank in RANKS:
            ordering = Ordering(suit, rank)
            for size in (0, 1, 2, 8, 25, 33, 108):
                hand = rng.sample(deck, size)
                before = hand.copy()
                got = heuristic._lead_suit_groups(hand, ordering)
                want = _old_groups(hand, ordering)
                assert list(got.items()) == list(want.items())
                assert hand == before
                # A caller cannot mutate the input or a later result via a bucket.
                got[TRUMP].append("BJ")
                assert hand == before
                assert heuristic._lead_suit_groups(hand, ordering) == want


def test_lead_actions_and_rng_match_five_filter_reference(monkeypatch):
    rng = random.Random(20261007)
    deck = make_deck()
    for suit in (None, *heuristic.PLAIN_SUITS):
        for rank in RANKS:
            for _ in range(12):
                hand = rng.sample(deck, rng.randint(1, 33))
                rnd = _round(hand, suit, rank)
                state = random.getstate()
                new = _pure_lead(heuristic.HeuristicBot(), rnd, 0)
                with monkeypatch.context() as patch:
                    patch.setattr(heuristic, "_lead_suit_groups", _old_groups)
                    old = _pure_lead(heuristic.HeuristicBot(), rnd, 0)
                assert new == old, (suit, rank, hand)
                assert rnd.hands[0] == hand
                assert random.getstate() == state


def test_custom_ordering_preserves_filter_call_order_and_unknown_tags(monkeypatch):
    # This is the pure duck-typed surface; the compiled helper requires a
    # real ordering context. Existing native-router tests cover that boundary.
    monkeypatch.setattr(heuristic, "suit_cards", fast._saved.get("suit_cards", suit_cards))
    class CustomOrdering:
        def __init__(self):
            self.calls = []

        def eff_suit(self, card):
            self.calls.append(card)
            return "unknown" if card == "BJ" else card[0]

    ordering = CustomOrdering()
    hand = ["S2", "BJ", "H3", "S2"]
    actual = heuristic._lead_suit_groups(hand, ordering)
    assert ordering.calls == hand * 5
    assert actual == {"S": ["S2", "S2"], "H": ["H3"], "D": [], "C": [], TRUMP: []}


def _bury_by_card(bot, hand, ordering):
    lengths = Counter(ordering.eff_suit(c) for c in hand)

    def score(card):
        suit = ordering.eff_suit(card)
        level = ordering.level(card)
        if suit == TRUMP:
            return 100 + level
        value = float(level)
        if level >= len(ordering.plain_ranks) - 1:
            value += 40
        if hand.count(card) >= 2:
            value += 25
        value += points(card) * bot._bury_points_mult(lengths[TRUMP], hand.count(BJ) > 0)
        return value - bot._bury_short_bonus(lengths[suit])

    return sorted(hand, key=score)[:8]


def test_bury_suit_bonuses_preserve_ordered_kitty_and_hand():
    rng = random.Random(91)
    deck = make_deck()
    bots = (heuristic.HeuristicBot(), SmartBot())
    for rank, suit in product(RANKS, (None, *heuristic.PLAIN_SUITS)):
        rnd = Round(rank, 0, rng)
        rnd.ordering = Ordering(suit, rank)
        for _ in range(8):
            hand = rng.sample(deck, 33)
            rnd.hands[0] = hand.copy()
            for bot in bots:
                assert bot.decide_bury(rnd, 0) == _bury_by_card(bot, hand, rnd.ordering)
                assert rnd.hands[0] == hand


def test_bury_respects_custom_card_levels():
    class Reversed(Ordering):
        def level(self, code):
            return -super().level(code)

    rnd = Round("7", 0, random.Random(7))
    rnd.ordering = Reversed("H", "7")
    hand = rnd.hands[0] = make_deck()[:33]
    bot = heuristic.HeuristicBot()
    assert bot.decide_bury(rnd, 0) == _bury_by_card(bot, hand, rnd.ordering)
