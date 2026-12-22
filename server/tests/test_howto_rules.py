"""How to play: every rule the page states, and every card, verdict and score
it shows, is what the engine does.

``STATED`` ties a sentence of the page, in each of its three languages, to a check of
that rule on the engine: rewording the sentence fails here until its entry is
read again, and so does an engine that stops doing what it says. The tables,
answers and scores come from ``howto_cases.json``, which must be what
``scripts/seo_stats/howto_cases.py`` builds."""
from __future__ import annotations

import importlib.util
import json
import random
import re
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

from shengji.engine.cards import RANKS, Ordering, make_deck, points, total_points
from shengji.engine.combos import decompose
from shengji.engine.game import Game
from shengji.engine.legal import IllegalPlay, validate_follow, validate_lead
from shengji.engine.round import HAND_SIZE, KITTY_SIZE, Round

SERVER = Path(__file__).resolve().parents[1]
GUIDES = SERVER.parent / "web" / "content" / "guides"
PAGE = {lang: (GUIDES / lang / "how-to-play.md").read_text(encoding="utf-8") for lang in ("en", "zh", "zh-hant")}
CLUBS = Ordering("C", "2")
RIGHT, YOU, LEFT, PARTNER = range(4)


def _module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("howto_cases", SERVER / "scripts" / "seo_stats" / "howto_cases.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CASES = _module()


def _cards(text: str) -> list[str]:
    return text.split()


def _kinds(text: str, order: Ordering = CLUBS) -> list[str]:
    return [c.kind for c in decompose(_cards(text), order).components]


def _follows(play: str, hand: str, lead: str, order: Ordering = CLUBS) -> bool:
    try:
        validate_follow(_cards(play), _cards(hand), _cards(lead), order)
    except IllegalPlay:
        return False
    return True


def _trick(leader: int, *plays: str, last: bool = False, buried: str = "") -> Round:
    """The four plays in turn from ``leader``, each seat holding its play and
    one card of a suit not led, or nothing more in the ``last`` trick."""
    other = "S" if plays[0][0] == "D" else "D"
    hands: list[list[str]] = [[] for _ in range(4)]
    for i, play in enumerate(plays):
        hands[(leader + i) % 4] = _cards(play) + ([] if last else [other + "3467"[i]])
    rnd = CASES.table(hands, leader, buried=_cards(buried))
    for i, play in enumerate(plays):
        rnd.play((leader + i) % 4, _cards(play))
    return rnd


def _winner(leader: int, *plays: str) -> int:
    trick = _trick(leader, *plays).last_trick
    assert trick
    return trick.winner


def _finish(attackers: int, *, levels: tuple[str, str] = ("2", "2")):
    game = Game(random.Random(0))
    game.level_idx = [RANKS.index(r) for r in levels]
    game.banker = LEFT
    rnd = game.start_round()
    rnd.banker, rnd.phase, rnd.attacker_points = LEFT, "round_end", attackers
    return game.finish_round()


# ----------------------------------------------------------------- the rules

def the_deck_and_the_points() -> None:
    deck = make_deck()
    assert len(deck) == 108 and all(deck.count(c) == 2 for c in deck)
    assert HAND_SIZE == 25 and KITTY_SIZE == 8 and 4 * HAND_SIZE + KITTY_SIZE == 108
    assert {r: points("S" + r) for r in RANKS if points("S" + r)} == {"5": 5, "10": 10, "K": 10}
    assert total_points(deck) == 200


def play_is_clockwise() -> None:
    first = CASES.play_hand()[1][0]
    assert [p.seat for p in first.plays] == [LEFT, PARTNER, RIGHT, YOU]


def follow_the_suit_led() -> None:
    assert not _follows("D3", "S7 D3", "SA") and _follows("S7", "S7 D3", "SA")
    assert _follows("D3", "D3 C4", "SA") and _follows("C4", "D3 C4", "SA")


def the_highest_of_the_suit_led_wins_and_leads_next() -> None:
    rnd = _trick(LEFT, "S9", "S10", "D4", "S6")
    assert rnd.last_trick and rnd.last_trick.winner == rnd.turn == PARTNER


def the_first_of_two_equal_cards_wins() -> None:
    assert _winner(LEFT, "SA", "S3", "SA", "S4") == LEFT
    assert _winner(LEFT, "C5", "H2", "S2", "C4") == PARTNER, "two level cards of other suits are equal"


def the_highest_trump_wins() -> None:
    assert _winner(LEFT, "H9", "H10", "C4", "H6") == RIGHT
    assert _winner(LEFT, "H9", "H10", "C4", "C6") == YOU, "a later, higher trump beats the first"
    assert _winner(LEFT, "H9", "H10", "C6", "C4") == RIGHT, "a later, lower trump does not"
    assert _winner(LEFT, "H9", "H10", "D4", "H6") == PARTNER, "nobody trumped"


def the_trump_order() -> None:
    lv = CLUBS.level
    assert lv("BJ") > lv("LJ") > lv("C2") > lv("H2") == lv("S2") == lv("D2") > lv("CA") > lv("CK") > lv("C4") > lv("C3")
    assert sum(CLUBS.is_trump(c) for c in make_deck()) == 36


def level_cards_are_trumps_and_follow_trump() -> None:
    assert CLUBS.eff_suit("S2") == CLUBS.eff_suit("C4") != CLUBS.eff_suit("S3")
    assert not _follows("S2", "S2 S7", "SA") and _follows("S2", "S2 D3", "SA")
    assert not _follows("D3", "S2 D3", "C4") and _follows("S2", "S2 D3", "C4")


def calling_trump() -> None:
    rnd = Round("2", None, random.Random(0))
    rnd.hands = [_cards("C2 D2"), _cards("H2 H2"), _cards("LJ LJ"), _cards("S2")]
    rnd.declare(0, ["C2"])
    with pytest.raises(IllegalPlay):
        rnd.declare(3, ["S2"])
    rnd.declare(1, ["H2", "H2"])
    rnd.declare(2, ["LJ", "LJ"])
    rnd.phase = "declare"
    rnd.finalize_declare()
    assert rnd.trump_is_nt and rnd.banker == 2, "the caller is the first banker"
    assert Game().levels == ("2", "2")


def no_trump_leaves_only_the_jokers_and_the_level_cards() -> None:
    for level in ("2", "9"):
        trumps = {c for c in make_deck() if Ordering(None, level).is_trump(c)}
        assert trumps == {"BJ", "LJ", *(suit + level for suit in "SHDC")}


def any_trump_answers_a_single_trump() -> None:
    hand = "S2 LJ C3 S7"
    assert all(_follows(c, hand, "C4") for c in ("S2", "LJ", "C3")) and not _follows("S7", hand, "C4")
    assert not _follows("C3 C5", "C3 C5 C6 C6", "C4 C4"), "a pair asks for more than any trumps"


def nobody_calls_trump() -> None:
    rnd = Round("2", None, random.Random(0))
    first = rnd.deal_next()[0]
    rnd.kitty, rnd.phase = _cards("BJ LJ D7 S3 S4 S5 S6 S7"), "declare"
    rnd.finalize_declare()
    assert rnd.trump_suit == "D" and rnd.banker == first, "the first card in the kitty that is not a joker"
    later = Round("2", LEFT, random.Random(0))
    later.kitty, later.phase = _cards("S7 D3 D4 D5 D6 D7 D8 D9"), "declare"
    later.finalize_declare()
    assert later.trump_suit == "S" and later.banker == LEFT, "a later round keeps its banker"


def a_pair_is_two_identical_cards() -> None:
    assert _kinds("S9 S9") == ["pair"] and _kinds("H2 S2") == _kinds("BJ LJ") == ["single", "single"]


def following_a_pair() -> None:
    assert not _follows("HQ HK", "HQ HK H3 H3", "HJ HJ") and _follows("H3 H3", "HQ HK H3 H3", "HJ HJ")
    assert _follows("HQ HK", "HQ HK H5", "HJ HJ"), "no pair: any two of the suit"
    assert _follows("H7 D3", "H7 D3 S4 C5", "HJ HJ") and not _follows("D3 S4", "H7 D3 S4 C5", "HJ HJ"), "one card of the suit goes in"
    assert _follows("D3 C5", "D3 S4 C5", "HJ HJ"), "none of the suit: any two cards"


def only_a_pair_beats_a_pair() -> None:
    assert _winner(LEFT, "HJ HJ", "HA HA", "HQ HK", "H3 H3") == PARTNER
    assert _winner(LEFT, "HJ HJ", "HA HK", "H4 H6", "C3 C5") == LEFT, "two odd trumps lose to a pair"
    assert _winner(LEFT, "HJ HJ", "H7 H9", "H4 H6", "C3 C3") == YOU


def points_go_to_the_winning_team() -> None:
    mine, theirs = _trick(LEFT, "CQ", "BJ", "LJ", "C10"), _trick(LEFT, "DA", "D5", "DK", "H7")
    assert mine.attacker_points == 10 and theirs.attacker_points == 0


def the_banker_buries_eight() -> None:
    rnd = CASES.play_hand()[0]
    assert rnd.banker == LEFT and len(rnd.buried) == 8 and total_points(rnd.buried) == 15
    assert [rnd.is_attacker(s) for s in (YOU, PARTNER, LEFT, RIGHT)] == [True, True, False, False]


def the_kitty_pays_twice_the_cards_led() -> None:
    buried = "D5 SK C3 C4 D3 D4 S3 S6"
    for plays, times in ((("H9", "H3", "H4", "H6"), 2), (("H9 H9", "H3 H4", "H6 H7", "H8 H10"), 4),
                         (("HA HK HK", "H3 H4 H5", "H6 H7 H8", "H9 H10 HJ"), 6), (("H8 H8 H9 H9", "H3 H4 H5 H6", "D6 D7 D8 D9", "S4 S5 S7 S8"), 8)):
        rnd = _trick(YOU, *plays, last=True, buried=buried)
        assert rnd.phase == "round_end" and rnd.kitty_bonus == 15 * times, plays
    lost = _trick(YOU, "H9", "HA", "H4", "H6", last=True, buried=buried)
    assert lost.last_trick and lost.last_trick.winner == LEFT and not lost.kitty_bonus


def the_score_and_the_next_banker() -> None:
    assert all(_finish(p).winner_team == LEFT % 2 and _finish(p).level_change >= 1 for p in range(0, 80, 5))
    assert _finish(75).next_banker == RIGHT and _finish(80).next_banker == PARTNER and _finish(80).winner_team == YOU % 2
    assert [_finish(p).level_change for p in (0, 35, 40, 80, 120, 160, 200, 240, 280)] == [3, 2, 1, 0, 1, 2, 3, 4, 5]


def winning_the_game() -> None:
    assert _finish(40, levels=("A", "7")).game_over
    assert not _finish(200, levels=("7", "A")).game_over, "attackers at ace only take the deal"


def tractors() -> None:
    assert _kinds("S7 S7 S8 S8") == ["tractor"] and _kinds("S7 S7 S9 S9") == ["pair", "pair"]
    assert _kinds("S7 S7 S9 S9", Ordering("C", "8")) == ["tractor"] and _kinds("LJ LJ BJ BJ") == ["tractor"]
    assert set(_kinds("S7 S8 S9 S10")) == {"single"}
    hand, lead = "S3 S3 S4 S4 S9 S9 SK", "S7 S7 S8 S8"
    assert _follows("S3 S3 S4 S4", hand, lead) and not _follows("S3 S3 S9 S9", hand, lead)
    assert not _follows("S3 S3 S9 SK", "S3 S3 S9 S9 SK", lead) and _follows("S3 S3 S9 S9", "S3 S3 S9 S9 SK", lead)
    assert _follows("S3 S9 SK SQ", "S3 S9 SK SQ D4", lead) and not _follows("S3 S9 SK D4", "S3 S9 SK SQ D4", lead)
    assert _follows("S3 S9 D4 D5", "S3 S9 D4 D5 D6", lead), "the suit runs out: any cards"
    # a tractor shorter than the one led is not owed: any three pairs will do
    hand, lead = "S3 S3 S4 S4 S6 S6 SK SK", "S7 S7 S8 S8 S9 S9"
    assert _follows("S3 S3 S6 S6 SK SK", hand, lead) and _follows("S3 S3 S4 S4 SK SK", hand, lead)
    assert not _follows("S3 S3 S6 S6 SK S4", hand, lead)


def throws_stand_or_fail() -> None:
    def lead(cards: str, *others: str) -> list[str]:
        mine = _cards(cards)
        return sorted(validate_lead(mine, mine, [_cards(o) for o in others], CLUBS)[0])

    assert lead("SA SK SK", "SQ SQ S9", "S5", "SJ") == sorted(["SA", "SK", "SK"])
    assert lead("SK SK S7", "SQ SQ S9", "S5", "SJ") == lead("SA S7", "SQ SQ S9", "S5", "SJ") == ["S7"]
    assert lead("SQ S7", "SK S9", "S5", "SJ") == ["S7"], "both singles are beatable: the lower goes"
    assert lead("SQ SQ SJ", "SK SK", "S5", "S4") == ["SJ"], "the pair and the single are beatable: the single goes"
    assert lead("SQ SQ S9 S9", "SK SK", "S5", "S4") == ["S9", "S9"], "both pairs are beatable: the lower goes"
    assert lead("SA SQ SQ", "SK SK", "S3", "S4") == ["SQ", "SQ"]
    assert lead("SA S7", "D3", "S9", "D4") == ["S7"], "a partner's card counts too"
    assert lead("SA SK", "C3 C3", "BJ", "D4") == ["SA", "SK"], "trumps do not"
    assert lead("S3", "SA", "SK", "SQ") == ["S3"] and lead("S3 S3", "SA SA", "SK", "SQ") == ["S3", "S3"], "one unit always stands"


def following_a_throw() -> None:
    hand = "SQ SQ S9 S4"
    assert _follows("SQ SQ S4", hand, "SA SA SK") and not _follows("SQ S9 S4", hand, "SA SA SK")
    assert _follows("S10 S10 S3", "S10 S10 S7 S3", "SA SA SK") and _follows("SJ S8 S5", "SJ S8 S5", "SA SA SK")
    assert not _follows("C9 C8 C7", "C5 C5 C9 C8 C7", "BJ BJ LJ") and _follows("C5 C5 C9", "C5 C5 C9 C8 C7", "BJ BJ LJ")
    assert _winner(PARTNER, "SA SK", "S4 S6", "S7 S9", "C3 C5") == LEFT, "any two trumps beat two singles"


def the_ace_leaves_its_suit_at_level_ace() -> None:
    o = Ordering("H", "A")
    assert o.level("HA") > o.level("SA") == o.level("CA") == o.level("DA") > o.level("HK") > o.level("HQ")


STATED: list[tuple[Callable[[], None], str, str, str]] = [
    (the_deck_and_the_points, "Each 5 is worth 5, and each 10 and king is worth 10.", "5 是 5 分，10 和 K 各 10 分。", "5 是 5 分，10 和 K 各 10 分。"),
    (play_is_clockwise, "Here, play goes clockwise", "这里按顺时针出牌", "這裡按順時針出牌"),
    (follow_the_suit_led, "Everyone must play a card of the same suit, here a spade, if they have one.", "手里有这门花色的人就必须跟", "手裡有這門花色的人就必須跟"),
    (the_highest_of_the_suit_led_wins_and_leads_next, "The highest card of the suit led wins it, and the winner leads the next trick.", "首家那门花色里最大的牌赢，赢的人上手，下一轮由他先出。", "首家那門花色裡最大的牌贏，贏的人上手，下一輪由他先出。"),
    (the_first_of_two_equal_cards_wins, "If two equal cards are played, the first one wins.", "两张一样大的牌，先出的那张算大。", "兩張一樣大的牌，先出的那張算大。"),
    (the_highest_trump_wins, "If more than one trump is played, the highest trump wins. If nobody trumps, the highest card of the suit led wins.", "要是不止一个人出主，主牌大的赢；没人出主，就是首家那门花色里最大的赢。", "要是不止一個人出主，主牌大的贏；沒人出主，就是首家那門花色裡最大的贏。"),
    (the_trump_order, "The ♣2 ranks just below the jokers, and the other 2s come next and are equal.", "♣2 仅次于王；其他三门的 2 排在它后面，一样大", "♣2 僅次於王；其他三門的 2 排在它後面，一樣大"),
    (level_cards_are_trumps_and_follow_trump, "A ♠2 is now a trump and no longer counts as a spade.", "♠2 现在算主牌，不算黑桃。", "♠2 現在算主牌，不算黑桃。"),
    (calling_trump, "A pair of 2s beats a single one. A pair of jokers beats both and means no suit is trump", "一对 2 能反掉单张 2。一对王比它们都大，亮出来就是无主", "一對 2 能反掉單張 2。一對王比它們都大，亮出來就是無主"),
    (calling_trump, "On the first round, if someone calls trump, the player whose card set it is the banker.", "整盘的第一局，有人亮主的话，谁亮的主算数，谁坐庄。", "整盤的第一局，有人亮主的話，誰亮的主算數，誰坐莊。"),
    (no_trump_leaves_only_the_jokers_and_the_level_cards, "In a no-trump round, only the jokers and the level cards are trump.", "打无主的时候，只有大小王和级牌是主。", "打無主的時候，只有大小王和級牌是主。"),
    (any_trump_answers_a_single_trump, "When a single trump is led, any trump you hold will do.", "首家出一张主，你手里有主就得跟，哪张都行。", "首家出一張主，你手裡有主就得跟，哪張都行。"),
    (nobody_calls_trump, "its first card that is not a joker sets the trump suit. If that happens on the first round, the banker is the player who was dealt the first card.", "第一张不是王的牌是什么花色，就什么花色做主。要是整盘第一局没人亮，就由拿到第一张牌的人坐庄。", "第一張不是王的牌是什麼花色，就什麼花色做主。要是整盤第一局沒人亮，就由拿到第一張牌的人坐莊。"),
    (a_pair_is_two_identical_cards, "Two identical cards, the same rank and suit, are a pair.", "花色、点数都一样的两张牌是对子。", "花色、點數都一樣的兩張牌是對子。"),
    (following_a_pair, "With only one card of the suit, play it and add any other card. With none, play any two cards.", "这门花色只剩一张，就跟这一张，另一张随便垫。一张都没有，两张都随便出。", "這門花色只剩一張，就跟這一張，另一張隨便墊。一張都沒有，兩張都隨便出。"),
    (only_a_pair_beats_a_pair, "Only a higher pair of the suit beats a pair, or a pair of trumps from a player with none of the suit.", "能赢对子的，只有同一门里更大的对子，或者没有这门花色的人拿一对主来毙。", "能贏對子的，只有同一門裡更大的對子，或者沒有這門花色的人拿一對主來斃。"),
    (points_go_to_the_winning_team, "The points in a trick go to the team that wins it.", "一轮里的分，归赢这一轮的那一队。", "一輪裡的分，歸贏這一輪的那一隊。"),
    (the_banker_buries_eight, "the banker takes them and buries any eight face down.", "庄家先把底牌拿到手里，再任选 8 张埋回去", "莊家先把底牌拿到手裡，再任選 8 張埋回去"),
    (the_kitty_pays_twice_the_cards_led, "Multiply the buried points by twice the number of cards in the lead. One card means ×2 and two mean ×4", "最后一轮首家出一张，乘 2；出两张，乘 4；出三张，乘 6。", "最後一輪首家出一張，乘 2；出兩張，乘 4；出三張，乘 6。"),
    (the_score_and_the_next_banker, "Under 80, the defenders win the round and go up at least one level.", "闲家不到 80 分，庄家方赢，至少升一级。", "閒家不到 80 分，莊家方贏，至少升一級。"),
    (the_score_and_the_next_banker, "When the defenders win, the banker's partner is the next banker.", "庄家方赢了，下一局由庄家的对家坐庄。", "莊家方贏了，下一局由莊家的對家坐莊。"),
    (the_score_and_the_next_banker, "At 80 or more, the attackers win and become the defenders. The player after the old banker is the new banker.", "闲家拿到 80 分或更多，就上台坐庄，新庄家是原来庄家的下一位。", "閒家拿到 80 分或更多，就上台坐莊，新莊家是原來莊家的下一位。"),
    (the_score_and_the_next_banker, "every 40 points more is another level", "往上每多 40 分再升一级", "往上每多 40 分再升一級"),
    (winning_the_game, "A team wins the game by winning a round at ace as defenders.", "哪一队坐庄打 A 时赢下这一局，整盘就赢了。", "哪一隊坐莊打 A 時贏下這一局，整盤就贏了。"),
    (tractors, "play a tractor of the same length in that suit if you have one. If not, play as many pairs of the suit as you can, up to the number led. Then fill up with other cards of the suit, and with any cards once it runs out.", "你有这门同样长的拖拉机，就得跟拖拉机。没有，就尽量跟对子，首家出几对就跟几对。还不够，用这门的单张补，这门出完了才垫别的。", "你有這門同樣長的拖拉機，就得跟拖拉機。沒有，就儘量跟對子，首家出幾對就跟幾對。還不夠，用這門的單張補，這門出完了才墊別的。"),
    (throws_stand_or_fail, "you play only the part that could be beaten, the lowest one if there are several, and a single before a pair.", "只出被管住的那一手，不止一手就出最小的，单张算比对子小，其余收回。", "只出被管住的那一手，不止一手就出最小的，單張算比對子小，其餘收回。"),
    (following_a_throw, "you owe a pair for each pair in it, as far as your pairs go.", "甩的牌里有几对就跟几对，对子不够，有几对跟几对。", "甩的牌裡有幾對就跟幾對，對子不夠，有幾對跟幾對。"),
    (the_ace_leaves_its_suit_at_level_ace, "its king becomes the top plain trump.", "其余主牌里最大的就成了 K。", "其餘主牌裡最大的就成了 K。"),
]
# the wordings two reviewers of the page caught, in the words it must not use again
WRONG = {"en": ("doubled for each", "a trump wins the trick", "go up a level."), "zh": ("每张翻倍", "庄家方升级；"), "zh-hant": ("每張翻倍", "莊家方升級；")}


def _unstated(page: dict[str, str]) -> list[str]:
    """The rule sentences each language's page no longer says."""
    return [text for _, *texts in STATED for lang, text in zip(page, texts, strict=True) if text not in page[lang]]


@pytest.mark.parametrize("rule", dict.fromkeys(r[0] for r in STATED), ids=lambda rule: rule.__name__)
def test_the_engine_does_what_the_page_states(rule: Callable[[], None]) -> None:
    rule()


def test_the_page_states_each_rule_in_every_language() -> None:
    assert list(PAGE) == ["en", "zh", "zh-hant"]
    assert not _unstated(PAGE), "read each rule's check again, then update its sentence in STATED"


@pytest.mark.parametrize("lang, said, swapped", [
    ("en", "Under 80, the defenders win", "Under 80, the attackers win"),
    ("zh", "闲家不到 80 分，庄家方赢", "闲家不到 80 分，闲家方赢"),
    ("zh-hant", "閒家不到 80 分，莊家方贏", "閒家不到 80 分，閒家方贏"),
])
def test_swapping_only_the_winner_is_caught(lang: str, said: str, swapped: str) -> None:
    assert PAGE[lang].count(said) == 1
    assert len(_unstated({**PAGE, lang: PAGE[lang].replace(said, swapped)})) == 1


def test_no_wrong_wording_returns() -> None:
    for lang, phrases in WRONG.items():
        assert not [p for p in phrases if p in PAGE[lang]], lang


def test_the_fixture_is_the_engine() -> None:
    committed = json.loads(CASES.FIXTURE.read_text(encoding="utf-8"))
    assert committed == json.loads(json.dumps(CASES.build())), "run scripts/seo_stats/howto_cases.py and commit the fixture"


def test_the_tables_show_the_tricks_their_words_describe() -> None:
    """The sentences and labels that name a card, a seat or a score the
    fixture holds."""
    data = CASES.build()
    hand = data["walkthrough"]

    def trick(n: int) -> tuple[list[str], str, int, int]:
        t = hand[n - 1]
        return [" ".join(cards) for _, cards in t["plays"]], t["winner"], t["points"], t["attackers"]

    assert trick(1) == (["SA", "S3", "S10", "S6"], "N", 10, 0)
    assert trick(3) == (["HJ HJ", "HA HA", "HQ HK", "H3 H3"], "E", 10, 10)
    assert trick(4) == (["SA SK", "S4 S6", "S7 S9", "C3 C3"], "N", 10, 10)
    assert trick(9)[:3] == (["H9", "H10", "C4", "H6"], "S", 10)
    assert hand[14]["attackers"] == 30 and trick(16) == (["CQ", "BJ", "LJ", "C10"], "E", 10, 40)
    assert hand[19]["attackers"] == 40 and trick(21) == (["C5", "SQ", "DJ", "H2"], "W", 5, 45)
    assert len(hand) == 21 and (hand[-1]["kitty"], hand[-1]["final"]) == (30, 75)
    assert hand[19]["plays"][0] == ["N", ["BJ"]], "the big joker went one trick early"
    moves = data["moves"]
    legal = {name: [k for k, a in m["answers"].items() if a["legal"]] for name, m in moves.items()}
    assert legal["trick"] == ["S6", "S7", "S9", "SJ"] and legal["pair"] == ["H3 H3", "H8 H8"]
    assert [k for k, a in moves["feed"]["answers"].items() if a["attackers"] == 40] == ["C10"]
    assert {k: (a["winner"], a["attackers"]) for k, a in moves["ruff"]["answers"].items()} == {"C6": ("W", 15), "H7": ("N", 0), "S9": ("N", 0)}
    assert data["owed"]["winner"] == "E" and data["owed"]["points"] == 35
    assert [t["lead"] == t["played"] for t in data["throws"]] == [True, False, False]
    rnd, _tricks, before_you = CASES.play_hand()
    assert sorted(c for c in before_you[3].hands[YOU] if CLUBS.eff_suit(c) == "H") == sorted(moves["pair"]["shown"]), "these are your hearts"
    assert sorted(before_you[16].hands[YOU]) == sorted(moves["feed"]["shown"]) and all(map(CLUBS.is_trump, moves["feed"]["shown"]))
    assert rnd.kitty_bonus == 30


def test_the_three_pages_have_the_same_blocks_and_sentences() -> None:
    def shape(text: str) -> list[tuple[str, int]]:
        return [(key, value.count("|")) for key, value in re.findall(r"^(kind|scene|say|note|ask|best|ok|no|lede): (.*)$", text, re.M)]

    assert shape(PAGE["zh-hant"]) == shape(PAGE["zh"]) == shape(PAGE["en"])
