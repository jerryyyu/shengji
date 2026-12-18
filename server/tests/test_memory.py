import random

from shengji.ai.env import play_round
from shengji.ai.heuristic import HeuristicBot
from shengji.ai.memory import Memory
from shengji.ai.smart import SmartBot
from shengji.engine.cards import Ordering
from shengji.engine.game import Game
from shengji.engine.round import Round, Trick, TrickPlay


def make_round_with_history():
    rnd = Round("2", 0, random.Random(1))
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.finalize_declare()  # nobody declared: trump flipped from kitty
    return rnd


def test_void_inference_and_counting():
    rnd = make_round_with_history()
    o = rnd.ordering
    # Fabricate a resolved trick: seat 1 follows with an off-suit card.
    lead_code = next(c for c in rnd.hands[0] if o.eff_suit(c) != "T")
    lead_suit = o.eff_suit(lead_code)
    off = next(c for c in rnd.hands[1] if o.eff_suit(c) != lead_suit)
    t = Trick(leader=0, plays=[
        TrickPlay(0, [lead_code]), TrickPlay(1, [off]),
    ])
    rnd.history.append(t)
    mem = Memory(rnd, 2)
    assert lead_suit in mem.voids[1]
    assert not mem.voids[0]
    assert mem.played[lead_code] >= 1
    # played + own copies are excluded from unseen
    own = rnd.hands[2][0]
    assert mem.unseen[own] <= 2 - rnd.hands[2].count(own)


def test_boss_detection():
    rnd = make_round_with_history()
    mem = Memory(rnd, 0)
    from shengji.engine.cards import BJ
    if BJ in rnd.hands[0]:
        assert mem.is_boss(BJ)
    # after both big jokers are publicly played, little joker becomes boss
    rnd.history.append(Trick(leader=1, plays=[TrickPlay(1, [BJ]), TrickPlay(2, [BJ])]))
    mem = Memory(rnd, 0)
    from shengji.engine.cards import LJ
    if rnd.hands[0].count(LJ) == 2 or (LJ in rnd.hands[0]):
        assert mem.higher_unseen("T", rnd.ordering.level(LJ)) == 0


def test_smartbot_full_games():
    bots = [SmartBot(), HeuristicBot(), SmartBot(), HeuristicBot()]
    for seed in range(3):
        game = Game(random.Random(seed))
        log = play_round(game, bots)
        assert log.attacker_points >= 0


def test_bot_can_trump_a_throw():
    from shengji.engine.combos import decompose
    from shengji.engine.legal import beats
    o = Ordering("H", "2")
    bot = HeuristicBot()
    lead = ["SA", "SK", "SK"]  # throw: single + pair
    hand = ["H5", "H5", "H8", "C4", "D6"]  # spade-void, holds trump pair+single
    inc_top = decompose(lead, o).top_level()
    play = bot._cheapest_winning(hand, lead, "S", inc_top, o)
    assert play is not None and len(play) == 3
    won, _ = beats(play, lead, "S", inc_top, o)
    assert won


def test_mcbot_plays_legally():
    from shengji.ai.mcbot import MCBot
    mc = MCBot(seed=0)
    mc.N_DETERMINIZATIONS = 3  # keep the test fast
    bots = [mc, SmartBot(), SmartBot(), SmartBot()]
    game = Game(random.Random(0))
    play_round(game, bots)
    assert all(len(h) == 0 for h in game.round.hands)


def test_mcbot_level_objective_and_mc_bury():
    from shengji.ai.mcbot import MCBot
    cls = type("M", (MCBot,), {"LEVEL_OBJECTIVE": True, "MC_BURY": True,
                               "N_DETERMINIZATIONS": 3, "N_BURY_WORLDS": 3})
    mc = cls(seed=0)
    # the 80-point cliff must dominate small point differences
    assert mc._score(80) - mc._score(79) > 30
    assert mc._score(40) - mc._score(39) > 30
    assert mc._score(0) < mc._score(5)
    bots = [cls(seed=0), SmartBot(), cls(seed=1), SmartBot()]
    game = Game(random.Random(2))
    play_round(game, bots)
    assert all(len(h) == 0 for h in game.round.hands)


def test_opening_unseen_preserves_draw_order_and_burial_privacy():
    from collections import Counter

    from shengji.engine.cards import make_deck

    rnd = make_round_with_history()
    banker = rnd.banker
    rnd.bury(banker, HeuristicBot().decide_bury(rnd, banker))
    deck = Counter(sorted(make_deck()))
    for seat in range(4):
        for private in (False, True):
            expected = deck - Counter(rnd.hands[seat])
            if private and seat == banker:
                expected -= Counter(rnd.buried)
            mem = Memory(rnd, seat, own_kitty=private)
            assert list(mem.unseen.items()) == list(expected.items())
            mem.unseen.clear()
            assert Memory(rnd, seat, own_kitty=private).unseen == expected
