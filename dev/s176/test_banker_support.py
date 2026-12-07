from collections import Counter
from copy import deepcopy
from unittest.mock import patch

import numpy as np
import pytest

from dev.s171.census import DEFAULT_INPUTS, Side, served_env
from dev.s176.banker_support import BankerSupportError, BankerSupportSide, _matches
from shengji.engine import fast
from shengji.engine.cards import make_deck
from shengji.engine.round import Round
from shengji.rl.encode import CARD_INDEX
from shengji.train import belief_labels


@pytest.fixture(scope="module")
def release_side():
    if not fast.is_active():
        pytest.skip("R55 play consumer requires the compiled engine")
    try:
        env = served_env(DEFAULT_INPUTS)
    except ValueError as missing:
        if not str(missing).startswith("missing release"):
            raise
        # The release-55 packages live on the fleet hosts, not on a CI runner.
        pytest.skip(str(missing))
    return Side(env)


def _declared_round(*, retain_twin=False):
    rnd = Round("2", 0)
    banker = ("S2 S3 S3 S4 S4 S6 S6 S7 S7 S8 S8 S9 S9 SJ SJ SQ SQ "
              "H5 H5 H10 H10 HK HK D5 D5 D10 D10 DK DK C5 C5 C10 C10").split()
    if retain_twin:
        banker[banker.index("S8")] = "S2"
    other_cards = iter((Counter(make_deck()) - Counter(banker)).elements())
    banker_cards = iter(banker[:25])
    rnd.deck = [next(banker_cards) if i % 4 == 0 else next(other_cards)
                for i in range(100)] + banker[25:]
    rnd.kitty = rnd.deck[100:]
    assert Counter(rnd.deck) == Counter(make_deck())
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.declare(0, ["S2"])
    rnd.finalize_declare()
    return rnd


@pytest.fixture
def round_with_buried_show():
    rnd = _declared_round()
    rnd.bury(0, "S2 S3 S3 S4 S4 S6 S6 S7".split())
    rnd.play(0, ["S7"])
    assert rnd.turn == 1
    return rnd


def _capture(bot, rnd):
    inputs, seen_worlds = [], []
    marginals = bot.belief_model.marginals
    value_means = bot._value_means

    def observe_inputs(inp):
        inputs.append({key: value.copy() if isinstance(value, np.ndarray) else value
                       for key, value in inp.items()})
        return marginals(inp)

    def observe_worlds(root, seat, actions, worlds, check_budget=None):
        seen_worlds.extend(worlds)
        return value_means(root, seat, actions, worlds, check_budget)

    with (patch.object(bot.belief_model, "marginals", observe_inputs),
          patch.object(bot, "_value_means", observe_worlds)):
        cards = bot.decide_play(rnd, rnd.turn)
    assert bot.last_decision_record["work_complete"]
    assert bot.unified_shared_hits > 0
    assert inputs and seen_worlds
    return cards, inputs, seen_worlds


def _assert_same_inputs(left, right):
    assert len(left) == len(right)
    for row, other in zip(left, right):
        assert row.keys() == other.keys()
        for name in row:
            np.testing.assert_array_equal(row[name], other[name], err_msg=name)


def test_r55_disabled_preserves_move_model_inputs_and_draws(release_side, round_with_buried_show):
    root = round_with_buried_show
    baseline = _capture(release_side.make(7), root)
    disabled = _capture(BankerSupportSide(release_side).make(7), deepcopy(root))
    assert baseline[0] == disabled[0]
    _assert_same_inputs(baseline[1], disabled[1])
    assert baseline[2] == disabled[2]
    row = CARD_INDEX["S2"]
    assert baseline[1][0]["K"][row].tolist() == [0, 0, 1, 0]
    assert all("S2" in hands[0] for hands, _ in baseline[2])


def test_r55_union_support_preserves_hidden_equivalence_and_reaches_search(
        release_side, round_with_buried_show):
    root = round_with_buried_show
    swapped = deepcopy(root)
    swapped.hands[0].remove("S8")
    swapped.hands[0].append("S2")
    swapped.buried.remove("S2")
    swapped.buried.append("S8")
    side = BankerSupportSide(release_side, enabled=True)
    first = _capture(side.make(7), root)
    second = _capture(side.make(7), swapped)
    assert first[0] == second[0]
    _assert_same_inputs(first[1], second[1])
    assert first[2] == second[2]
    row = CARD_INDEX["S2"]
    assert first[1][0]["K"][row].tolist() == [0, 0, 0, 0]
    assert len(first[2]) >= 64
    assert all(_matches(hands, kitty, 0, {"S2": 1}) for hands, kitty in first[2])
    root.play(1, first[0])


def test_real_r55_retains_banker_hand_pin_proven_by_refusal(release_side):
    root = _declared_round(retain_twin=True)
    root.bury(0, "S2 S3 S3 S4 S4 S6 S6 S7".split())
    root.play(0, ["S7", "S2"])
    assert root.notice["kind"] == "failed_throw"
    assert root.notice["forced"] == ["S7"]
    side = BankerSupportSide(release_side, enabled=True)
    _, inputs, worlds = _capture(side.make(7), root)
    assert inputs[0]["K"][CARD_INDEX["S2"]].tolist() == [0, 0, 1, 0]
    assert all("S2" in hands[0] for hands, _ in worlds)


@pytest.mark.parametrize("key", ["belief_fallback", "history_fill_worlds"])
def test_r55_refuses_uncertified_draws_before_search(
        release_side, round_with_buried_show, key):
    root = round_with_buried_show
    bot = BankerSupportSide(release_side, enabled=True).make(7)

    from shengji.train import pv_search_policy
    draw = pv_search_policy.sample_worlds_history_legal

    def unexpected_completion(*args, **kwargs):
        worlds, attempts, stats = draw(*args, **kwargs)
        return worlds, attempts, {**stats, key: 1}

    patch_draw = (patch.object(bot.belief_model, "marginals", side_effect=ValueError("test fault"))
                  if key == "belief_fallback" else
                  patch.object(pv_search_policy, "sample_worlds_history_legal", unexpected_completion))
    with (patch_draw,
          patch.object(bot, "_value_means", side_effect=AssertionError("uncertified worlds reached scoring")),
          pytest.raises(BankerSupportError, match="uncertified banker declaration draw")):
        bot.decide_play(root, root.turn)

    assert belief_labels.actor_memory(root, root.turn, ()).known["S2"] == (root.banker, 1)


def test_real_search_consumes_kitty_only_show_when_banker_proves_void(release_side):
    kitty = "S3 S4 S5 S6 S7 S8 S9 D3".split()
    seats = [list(cards) for cards in (("S2", "H3"), ("HA", "SA", "S2"),
                                      ("H4", "S10"), ("H5", "SJ"))]
    deck = Counter(make_deck())
    for cards in [kitty, *seats]:
        deck.subtract(cards)
    seats[0] += [c for c in deck.elements() if c[0] in "DC" and c[1:] != "2"][:23]
    deck.subtract(seats[0][2:])
    for cards in seats[1:]:
        rest = list(deck.elements())[:25 - len(cards)]
        cards.extend(rest)
        deck.subtract(rest)
    rnd = Round("2", 0)
    rnd.deck = [card for cards in zip(*seats) for card in cards] + kitty
    rnd.kitty = rnd.deck[100:]
    assert Counter(rnd.deck) == Counter(make_deck())
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.declare(0, ["S2"])
    rnd.finalize_declare()
    rnd.bury(0, ["S2", *kitty[:-1]])
    for play in ("H3", "HA", "H4", "H5", "SA", "S10", "SJ", "D3"):
        rnd.play(rnd.turn, [play])
    assert rnd.turn == 1
    assert "T" in belief_labels.actor_memory(rnd, 1, ()).voids[0]
    bot = BankerSupportSide(release_side, enabled=True).make(7)
    cards, _, worlds = _capture(bot, rnd)
    assert len(worlds) >= 64
    assert all("S2" not in hands[0] and "S2" in buried for hands, buried in worlds)
    rnd.play(1, cards)


def test_only_forced_residual_copies_are_restricted_before_drawing():
    from dev.s176.banker_support import _UnionProposal

    proposal = object.__new__(_UnionProposal)
    proposal.seat, proposal.banker = 1, 0
    proposal.bounds = {"S2": 1, "H2": 2}
    single, pair = CARD_INDEX["S2"], CARD_INDEX["H2"]
    known = np.zeros((len(CARD_INDEX), 4), dtype=int)
    hidden = np.zeros(len(CARD_INDEX), dtype=int)
    hidden[single] = 2
    hidden[pair] = 1
    known[pair, 2] = 1
    mask = np.ones_like(known, dtype=bool)
    _, filtered = proposal._draw_inputs({"K": known, "n_c": hidden}, mask)
    assert filtered[single].tolist() == [True, True, True, True]
    assert filtered[pair].tolist() == [False, False, True, True]
    assert mask.all()
