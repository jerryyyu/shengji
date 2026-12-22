"""Rule claims and card examples on the public rules pages (web/content/rules/)
and in the guides (web/content/guides/), checked against the engine, so a page cannot keep
saying something the game does not do.

Two kinds of check. Every card diagram that shows a combination, a trick, a
throw or a declaration carries its trump suit and level rank, and the engine
recomputes what the diagram claims. The worked hands in the prose come from
seeded deals played by SmartBot in all four seats (the same per-card declare
calls the server makes). The numbers the guides publish, the tables and the
quoted figures, are read out of the English and Simplified Chinese sources and
compared with those replays and with the engine's scoring, so editing a
published number, or a SmartBot change that moves one, fails here. The
Traditional Chinese sources must carry the Simplified ones' numbers, cards and
Latin text in the same order, so the same checks hold for them.
"""

from __future__ import annotations

import functools
import random
import re
from collections import Counter
from pathlib import Path

import pytest

from shengji.engine.cards import RANKS, Ordering, card_rank, make_deck, total_points
from shengji.engine.combos import decompose
from shengji.engine.game import Game
from shengji.engine.legal import IllegalPlay, beats, uniform_suit, validate_follow, validate_lead
from shengji.engine.round import KITTY_MULTIPLIER, Round, Trick

WEB = Path(__file__).resolve().parents[2] / "web"
PUBLIC = WEB / "public"
GUIDES = WEB / "content" / "guides"
RULES = WEB / "content" / "rules"


def _dealt(seed: int = 0) -> Round:
    rnd = Round("2", None, random.Random(seed))
    while rnd.phase == "deal":
        rnd.deal_next()
    return rnd


def _give(rnd: Round, seat: int, codes: list[str]) -> None:
    """Move ``codes`` into ``seat``'s hand by swapping, so every hand keeps 25."""
    for code in codes:
        need = codes.count(code)
        while rnd.hands[seat].count(code) < need:
            donor = next(s for s in range(4) if s != seat and code in rnd.hands[s])
            spare = next(c for c in rnd.hands[seat] if c not in codes)
            rnd.hands[donor][rnd.hands[donor].index(code)] = spare
            rnd.hands[seat][rnd.hands[seat].index(spare)] = code


def test_first_round_banker_is_the_standing_declarer_not_the_first():
    rnd = _dealt()
    _give(rnd, 2, ["S2"])
    _give(rnd, 0, ["H2", "H2"])
    rnd.declare(2, ["S2"])
    rnd.declare(0, ["H2", "H2"])
    rnd.finalize_declare()
    assert rnd.banker == 0 and rnd.trump_suit == "H"


def test_first_round_without_a_declaration_banks_the_first_seat_dealt():
    rnd = _dealt(1)
    first_card_seat = 0  # deal_next hands card 0 to seat 0
    rnd.finalize_declare()
    assert rnd.banker == first_card_seat
    flipped = next(c for c in rnd.kitty if c not in ("LJ", "BJ"))
    assert rnd.trump_suit == flipped[0]


def test_the_rules_pages_state_the_first_round_banker_rule():
    en = (PUBLIC / "rules" / "index.html").read_text(encoding="utf-8")
    zh = (PUBLIC / "rules" / "zh" / "index.html").read_text(encoding="utf-8")
    assert "the first player to declare becomes the banker" not in en
    assert "the player whose declaration stands" in en
    assert "the banker is the player dealt the first card" in en
    assert "第一个亮主的人当庄家" not in zh
    assert "最后亮主的人坐庄" in zh and "拿到第一张牌的人坐庄" in zh
    hant = (PUBLIC / "rules" / "zh-hant" / "index.html").read_text(encoding="utf-8")
    assert "最後亮主的人坐莊" in hant and "拿到第一張牌的人坐莊" in hant


def _blocks() -> list[tuple[str, dict[str, str]]]:
    out = []
    for path in [*sorted(GUIDES.glob("*/*.md")), *sorted(RULES.glob("*.md"))]:
        text = path.read_text(encoding="utf-8")
        for body in re.findall(r"```cards\n(.*?)```", text, re.S):
            fields = dict(re.match(r"([a-z]+):\s*(.*)$", line.strip()).groups()
                          for line in body.splitlines() if line.strip())
            out.append((f"{path.parent.name}/{path.name}", fields))
    return out


def _groups(value: str) -> list[list[str]]:
    return [g.split() for g in value.split("|")]


def _ordering(fields: dict[str, str]) -> Ordering:
    trump = fields["trump"]
    return Ordering(None if trump == "NT" else trump, fields["rank"])


BLOCKS = _blocks()


def test_the_guides_have_checked_diagrams():
    assert len(BLOCKS) >= 24
    kinds = Counter(f.get("kind", "hand") for _, f in BLOCKS)
    assert kinds["trick"] >= 10 and kinds["throw"] >= 2 and kinds["levels"] >= 6


@pytest.mark.parametrize("where, fields", [b for b in BLOCKS if b[1].get("kind") in ("trick", "throw")
                                           or "check" in b[1]])
def test_each_diagram_claim_holds_in_the_engine(where, fields):
    kind = fields.get("kind", "hand")
    check = fields.get("check")
    if check == "declare":
        # each show is strictly stronger than the one before it
        rnd = Round(fields["rank"], None, random.Random(0))
        shows = _groups(fields["cards"] if "cards" in fields else fields["plays"])
        strengths = [rnd._declaration_strength(s) for s in shows]
        assert None not in strengths and strengths == sorted(set(strengths)), where
        if kind == "trick":
            assert int(fields["winner"]) == len(shows), where
        return
    o = _ordering(fields)
    if check == "order":
        # one effective suit, high to low; each group strictly above the next,
        # and a group labelled equal holds a single level
        groups = _groups(fields["cards"])
        labels = fields.get("labels", "").split("|")
        assert len({o.eff_suit(c) for g in groups for c in g}) == 1, where
        for i, group in enumerate(groups):
            levels = [o.level(c) for c in group]
            assert levels == sorted(levels, reverse=True), (where, group)
            if i < len(labels) and re.search(r"equal|一样大|一樣大", labels[i]):
                assert len(set(levels)) == 1, (where, group)
        for upper, lower in zip(groups, groups[1:]):
            assert min(map(o.level, upper)) > max(map(o.level, lower)), (where, upper, lower)
        return
    if check == "combos":
        marks = fields.get("marks", "").split("|") if "marks" in fields else []
        for i, group in enumerate(_groups(fields["cards"])):
            dec = decompose(group, o)
            one = uniform_suit(group, o) is not None and len(dec.components) == 1
            combo = one and dec.components[0].kind in ("pair", "tractor")
            mark = marks[i].strip() if i < len(marks) else "good"
            assert combo == (mark == "good"), (where, group)
        return
    if kind == "trick":
        plays = _groups(fields["plays"])
        lead = plays[0]
        suit = uniform_suit(lead, o)
        top = decompose(lead, o).top_level()
        winner = 0
        for i, play in enumerate(plays[1:], 1):
            assert len(play) == len(lead), where
            won, new_top = beats(play, lead, suit, top, o)
            if won:
                winner, top, suit = i, new_top, o.eff_suit(play[0])
        assert winner + 1 == int(fields["winner"]), where
        return
    if kind == "throw":
        attempt, forced = fields["cards"].split(), fields["forced"].split()
        other = fields["others"].split()
        played, message = validate_lead(attempt, list(attempt), [other, [], []], o)
        assert message is not None and sorted(played) == sorted(forced), where


# The interactive figures (web/src/guides/interactive.ts): every trick
# player and every quiz position is replayed here.

def _bars(value: str) -> list[str]:
    return [v.strip() for v in value.split("|")]


def _trick_winner(plays: list[list[str]], o: Ordering) -> int:
    lead = plays[0]
    suit = uniform_suit(lead, o)
    top = decompose(lead, o).top_level()
    winner = 0
    for i, play in enumerate(plays[1:], 1):
        won, new_top = beats(play, lead, suit, top, o)
        if won:
            winner, top, suit = i, new_top, o.eff_suit(play[0])
    return winner


PLAYS = [b for b in BLOCKS if b[1].get("kind") == "play"]
QUIZZES = [b for b in BLOCKS if b[1].get("kind") == "quiz"]


def test_the_interactive_figures_exist():
    for lang in ("en", "zh", "zh-hant"):
        where = f"{lang}/how-to-play.md"
        assert sum(w == where for w, _ in PLAYS) >= 5, where
        assert sum(w == where for w, _ in QUIZZES) >= 3, where
        assert sum(w == where and f.get("kind") == "ladder" for w, f in BLOCKS) == 1, where


@pytest.mark.parametrize("where, fields", PLAYS)
def test_each_trick_player_holds_in_the_engine(where, fields):
    """Legal lead (a failed throw forced to what the page shows), legal
    follows from the shown holdings, the winner, the points and the tally."""
    o = _ordering(fields)
    plays = _groups(fields["plays"])
    holds = _groups(fields["holds"])
    assert len(plays) == len(holds) == 4, where
    lead = fields["attempt"].split() if "attempt" in fields else plays[0]
    played, message = validate_lead(lead, holds[0], holds[1:], o)
    assert sorted(played) == sorted(plays[0]), where
    assert (message is not None) == ("attempt" in fields), where
    for play, hand in zip(plays[1:], holds[1:]):
        validate_follow(play, hand, plays[0], o)
    out = {int(n) - 1 for n in fields.get("out", "").split()}
    for i, hand in enumerate(holds):
        has_suit = any(o.eff_suit(c) == o.eff_suit(plays[0][0]) for c in hand)
        assert has_suit == (i not in out), (where, i)
    winner = _trick_winner(plays, o)
    assert winner + 1 == int(fields["winner"]), where
    attack = {int(n) - 1 for n in fields["attack"].split()}
    assert len(attack) == 2 and attack in ({0, 2}, {1, 3}), where
    pts = total_points([c for p in plays for c in p])
    if "tally" in fields:
        before, after = map(int, fields["tally"].split())
        assert after == before + (pts if winner in attack else 0), where
    # the caption and the result line quote this trick's points (a per-card house penalty aside)
    for text in (fields.get("caption", ""), _bars(fields["say"])[-1]):
        for n in re.findall(r"(?<!\d)(\d+) points(?! per card)|(?<!罚 )(?<!罰 )(?<!每张 )(?<!每張 )(?<!\d)(\d+) 分", text):
            assert int(n[0] or n[1]) == pts, (where, text)


@pytest.mark.parametrize("where, fields", [b for b in PLAYS if "from" in b[1]])
def test_each_walkthrough_trick_player_is_the_real_trick(where, fields):
    """A `from: <seed> <trick>` player is that trick of the replayed hand:
    the same plays in order, and each holding is the seat's cards in the
    led suit then (its trumps, for a seat out of the suit)."""
    seed, n = map(int, fields["from"].split())
    hand = _hand(seed)
    rnd = hand["rnd"]
    o = rnd.ordering
    seats = {"S": 0, "W": 1, "N": 2, "E": 3}
    order = [seats[s] for s in fields["seats"].split()]
    trick = hand["tricks"][n]
    assert [p.seat for p in trick.plays] == order, where
    assert [sorted(p.cards) for p in trick.plays] == [sorted(p) for p in _groups(fields["plays"])], where
    held = {s: list(hand["dealt"][s]) for s in range(4)}
    held[rnd.banker] += hand["kitty"]
    for c in rnd.buried:
        held[rnd.banker].remove(c)
    for t in hand["tricks"][:n]:
        for p in t.plays:
            for c in p.cards:
                held[p.seat].remove(c)
    led = o.eff_suit(trick.plays[0].cards[0])
    for seat, shown in zip(order, _groups(fields["holds"])):
        suit = [c for c in held[seat] if o.eff_suit(c) == led] or [c for c in held[seat] if o.is_trump(c)]
        assert sorted(shown) == sorted(suit), (where, seat)
    attackers = {i for i, s in enumerate(order) if rnd.is_attacker(s)}
    assert attackers == {int(k) - 1 for k in fields["attack"].split()}, where
    before = _attacker_points_before(hand, n)
    assert fields["tally"].split() == [str(before), str(_attacker_points_before(hand, n + 1))], where


@pytest.mark.parametrize("where, fields", QUIZZES)
def test_each_quiz_answer_holds_in_the_engine(where, fields):
    """Each option's stated legality (a follow) or standing (a lead), the
    trick's winner after each option, and a legal answer."""
    o = _ordering(fields)
    hand = fields["hand"].split()
    options = _groups(fields["options"])
    answer = int(fields["answer"]) - 1
    if "plays" in fields:
        plays = _groups(fields["plays"])
        legal = _bars(fields["legal"])
        assert len(legal) == len(options), where
        for option, want in zip(options, legal):
            try:
                validate_follow(option, hand, plays[0], o)
                ok = True
            except IllegalPlay:
                ok = False
            assert ok == (want == "yes"), (where, option)
        assert legal[answer] == "yes", where
        if "wins" in fields:
            for option, want in zip(options, _bars(fields["wins"])):
                assert _trick_winner(plays + [option], o) + 1 == int(want), (where, option)
    else:
        # a lead: the other hands hold every card of the suit not in yours or
        # already gone, all in one hand (the hardest case for a throw)
        gone = fields.get("gone", "").split()
        suit = o.eff_suit(hand[0])
        rest = [c for c in make_deck() if o.eff_suit(c) == suit]
        for c in hand + gone:
            rest.remove(c)
        stands = _bars(fields["stands"])
        for option, want in zip(options, stands):
            _, message = validate_lead(option, hand, [rest, [], []], o)
            assert (message is None) == (want == "yes"), (where, option)
            if want == "no":
                # it only can fail: with no unseen card above its lowest part it stands
                low = [c for c in rest if o.level(c) < min(map(o.level, option))]
                assert validate_lead(option, hand, [low, [], []], o)[1] is None, (where, option)
                # and it fails on any single unseen card above that part
                for c in {c for c in rest if o.level(c) > min(map(o.level, option))}:
                    played, message = validate_lead(option, hand, [[c], [], []], o)
                    assert message is not None and played == [min(option, key=o.level)], (where, option, c)
        assert stands[answer] == "yes", where


VERDICTS = [b for b in BLOCKS if b[1].get("kind") == "verdicts"]


@pytest.mark.parametrize("where, fields", VERDICTS)
def test_each_pair_and_tractor_verdict_holds_in_the_engine(where, fields):
    """how-to-play's "is this a tractor?" cases: the engine's decomposition
    gives the page's verdict, at the case's own level."""
    cases = _groups(fields["cases"])
    ranks = _bars(fields["ranks"])
    verdicts = _bars(fields["verdicts"])
    assert len(cases) == len(ranks) == len(verdicts) >= 8, where
    for cards, rank, want in zip(cases, ranks, verdicts):
        o = Ordering(fields["trump"], rank)
        dec = decompose(cards, o)
        one = uniform_suit(cards, o) is not None and len(dec.components) == 1
        got = dec.components[0].kind if one and dec.components[0].kind in ("pair", "tractor") else "no"
        assert got == want, (where, cards, rank)


def _howto_module():
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "scripts" / "seo_stats" / "howto_cases.py"
    spec = importlib.util.spec_from_file_location("seo_howto_cases", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_howto_fixture_is_the_engine():
    """web/src/guides/__fixtures__/howto_cases.json, which the follow checker
    and the whole-hand strip are built from, is what the engine says: every
    follow verdict, and the walkthrough hand trick by trick."""
    import json

    module = _howto_module()
    committed = json.loads(module.FIXTURE.read_text(encoding="utf-8"))
    assert committed == json.loads(json.dumps(module.build())), "run scripts/seo_stats/howto_cases.py and commit the fixture"
    walk = _hand(121)
    tricks = walk["tricks"]
    assert len(committed["walkthrough"]) == len(tricks) == 21
    seats = {0: "S", 1: "W", 2: "N", 3: "E"}
    for row, t in zip(committed["walkthrough"], tricks):
        assert row["plays"] == [[seats[p.seat], p.cards] for p in t.plays]
        assert row["winner"] == seats[t.winner] and row["points"] == t.points
    assert committed["walkthrough"][-1]["final"] == walk["rnd"].attacker_points == 75
    for lang in ("en", "zh", "zh-hant"):
        text = _source(lang, "how-to-play")
        assert "kind: timeline" in text and "kind: follow" in text
        n = len(tricks)
        assert {"en": f"{n} tricks", "zh": f"一共 {n} 轮", "zh-hant": f"一共 {n} 輪"}[lang] in text


def test_the_ladder_fixture_is_the_engine_order():
    """web/src/guides/__fixtures__/ladders.json, which the ladder's script is
    tested on, is the engine's trump order for every suit and level."""
    import importlib.util
    import json

    path = Path(__file__).resolve().parents[1] / "scripts" / "seo_stats" / "ladder_cases.py"
    spec = importlib.util.spec_from_file_location("seo_ladder_cases", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    committed = json.loads(module.FIXTURE.read_text(encoding="utf-8"))
    assert committed == module.build(), "run scripts/seo_stats/ladder_cases.py and commit the fixture"
    for key, groups in committed.items():
        trump, rank = key.split()
        o = Ordering(None if trump == "NT" else trump, rank)
        flat = [c for g in groups for c in g]
        assert len(flat) == len(set(flat)) == (6 if trump == "NT" else 18), key
        assert all(o.is_trump(c) for c in flat), key
        levels = [o.level(g[0]) for g in groups]
        assert levels == sorted(set(levels), reverse=True), key
        assert all(len({o.level(c) for c in g}) == 1 for g in groups), key


def _bot_round(seed: int, bury: list[str] | None = None) -> dict:
    """A first-round hand at level 2, SmartBot in every seat."""
    from shengji.ai.smart import SmartBot

    rnd = Round("2", None, random.Random(seed))
    bots = [SmartBot() for _ in range(4)]
    shows = []
    while rnd.phase == "deal":
        seat, index, _ = rnd.deal_next()
        cards = bots[seat].decide_declare(rnd, seat)
        if cards:
            try:
                rnd.declare(seat, cards)
                shows.append((index, seat, cards))
            except IllegalPlay:
                pass
    dealt = [list(h) for h in rnd.hands]
    for seat in range(4):
        cards = bots[seat].decide_declare(rnd, seat, final=True)
        if cards:
            try:
                rnd.declare(seat, cards)
                shows.append(("final", seat, cards))
            except IllegalPlay:
                pass
    kitty = list(rnd.kitty)
    rnd.finalize_declare()
    banker = rnd.banker
    rnd.bury(banker, bury or bots[banker].decide_bury(rnd, banker))
    tricks: list[Trick] = []
    while rnd.phase == "play":
        seat = rnd.turn
        before = rnd.last_trick
        rnd.play(seat, bots[seat].decide_play(rnd, seat))
        if rnd.last_trick is not before:
            tricks.append(rnd.last_trick)
    return {"rnd": rnd, "shows": shows, "dealt": dealt, "kitty": kitty, "tricks": tricks}


def _attacker_points_before(hand: dict, n: int) -> int:
    rnd = hand["rnd"]
    return sum(t.points for t in hand["tricks"][:n] if rnd.is_attacker(t.winner))


def _plays(trick: Trick) -> list[tuple[int, list[str]]]:
    return [(p.seat, sorted(p.cards)) for p in trick.plays]


def test_the_walkthrough_hand():
    """how-to-play, burying-the-kitty and scoring-and-levels quote this hand.
    Seats: South 0, West 1, North 2, East 3."""
    hand = _bot_round(121)
    rnd, tricks = hand["rnd"], hand["tricks"]
    assert hand["shows"] == [(58, 2, ["C2"])]
    assert rnd.banker == 2 and rnd.trump_suit == "C"
    assert sorted(hand["kitty"]) == sorted("SA HK HJ D2 CK H9 D3 SK".split())
    assert sorted(rnd.buried) == sorted("S3 D3 H4 H6 DJ DQ D5 SK".split())
    assert total_points(rnd.buried) == 15
    assert len(rnd.hands[2]) == 0 and len(tricks[0].plays[0].cards) == 1
    assert _plays(tricks[0]) == [(2, ["SA"]), (3, ["S3"]), (0, ["S10"]), (1, ["S6"])]
    assert _plays(tricks[2]) == [(2, ["HJ", "HJ"]), (3, ["HA", "HA"]), (0, ["HK", "HQ"]), (1, ["H3", "H3"])]
    assert tricks[2].winner == 3 and tricks[2].points == 10
    assert _plays(tricks[3]) == [(3, ["SA", "SK"]), (0, ["S4", "S6"]), (1, ["S7", "S9"]), (2, ["C3", "C3"])]
    assert tricks[3].winner == 2 and tricks[3].points == 10
    assert _plays(tricks[4]) == [(2, ["HK"]), (3, ["HQ"]), (0, ["CK"]), (1, ["H4"])]
    assert tricks[4].winner == 0 and tricks[4].points == 20
    # the page says the ruff on trick 5 saved nothing: without it North's ♥K wins
    o5 = rnd.ordering
    unruffed = [["HK"], ["HQ"], ["D9"], ["H4"]]
    assert _trick_winner(unruffed, o5) == 0 and not o5.is_trump("D9")
    assert all(p.cards != ["HA"] for t in tricks[4:] for p in t.plays)
    assert sum(p.cards.count("HA") for t in tricks[:4] for p in t.plays) == 2
    assert _plays(tricks[-1]) == [(2, ["C5"]), (3, ["SQ"]), (0, ["DJ"]), (1, ["H2"])]
    assert tricks[-2].plays[0].cards == ["BJ"] and tricks[-2].winner == 2
    assert _attacker_points_before(hand, len(tricks) - 1) == 40
    assert rnd.last_trick_winner == 1 and rnd.kitty_bonus == 30
    assert rnd.attacker_points == 75 and rnd.attacker_points - rnd.kitty_bonus == 45
    game = Game(start_level="2")
    game.round, game.banker = rnd, None
    result = game.finish_round()
    assert result.winner_team == 0 and result.level_change == 1 and result.next_banker == 0
    assert result.new_levels == ("3", "2")
    o = rnd.ordering
    trumps = [c for c in hand["dealt"][2] + hand["kitty"] if o.is_trump(c)]
    assert len(trumps) == 13 and "BJ" in trumps


def test_the_overcall_hand():
    """declaring-trump: partner shows ♠2 at card 67, you overcall ♥2♥2 at 85."""
    hand = _bot_round(108)
    assert hand["shows"] == [(66, 2, ["S2"]), (84, 0, ["H2", "H2"])]
    rnd = Round("2", None, random.Random(108))
    while rnd._deal_pos < 67:
        rnd.deal_next()
    assert sorted(rnd.hands[0]) == sorted("S7 SJ SQ SA H8 H10 HQ C8 C9 CK D4 D5 D9 D9 DJ H2 BJ".split())

    def count(cards, suit):
        return sum(1 for c in cards if c in ("LJ", "BJ") or card_rank(c) == "2" or c[0] == suit)

    assert count(rnd.hands[0], "H") == 5
    while rnd._deal_pos < 85:
        rnd.deal_next()
    assert (count(rnd.hands[0], "S"), count(rnd.hands[0], "H")) == (9, 7)
    dealt = hand["dealt"]
    assert (count(dealt[0], "S"), count(dealt[0], "H")) == (10, 8)
    assert (count(dealt[2], "S"), count(dealt[2], "H")) == (10, 9)
    assert count(dealt[0], "S") + count(dealt[2], "S") == 20
    assert count(dealt[0], "H") + count(dealt[2], "H") == 17
    assert hand["rnd"].banker == 0 and hand["rnd"].attacker_points < 80


def test_the_real_throw_stood():
    """pairs-tractors-throws: the banker's ♦J♦J♦A, hearts trump, took 20."""
    hand = _bot_round(108)
    first = hand["tricks"][0]
    assert hand["rnd"].trump_suit == "H"
    assert sorted(first.plays[0].cards) == ["DA", "DJ", "DJ"]
    assert first.winner == first.plays[0].seat == hand["rnd"].banker and first.points == 20


H2 = Ordering("H", "2")


# The numbers the guides publish, read out of the sources in both languages
# and compared with the engine: editing a published number fails here.

SUIT_SIGN = {"♠": "S", "♥": "H", "♦": "D", "♣": "C"}


def _source(lang: str, slug: str) -> str:
    path = RULES / f"{lang}.md" if slug == "rules" else GUIDES / lang / f"{slug}.md"
    return path.read_text(encoding="utf-8")


def _cards_in(text: str) -> list[str]:
    return [SUIT_SIGN[s] + r for s, r in re.findall(r"([♠♥♦♣])(10|[2-9JQKA])", text)]


def _table(text: str, header: str) -> list[list[str]]:
    """The body rows of the first pipe table whose header row matches."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("|") and re.search(header, line):
            rows = []
            for row in lines[i + 2:]:
                if not row.startswith("|"):
                    break
                rows.append([c.strip() for c in row.strip().strip("|").split("|")])
            return rows
    raise AssertionError(f"no table with header {header!r}")


def _int(cell: str) -> int:
    return int(re.search(r"\d+", cell).group())


@functools.cache
def _hand(seed: int, bury: tuple[str, ...] | None = None) -> dict:
    return _bot_round(seed, list(bury) if bury else None)


def _finish(points: int, level: str = "5") -> tuple[int, int]:
    """(winning team relative to the banker: 0 defenders / 1 attackers, levels)."""
    game = Game(start_level=level)
    rnd = Round(level, 0)
    rnd.phase, rnd.attacker_points = "round_end", points
    game.round, game.banker = rnd, 0
    result = game.finish_round()
    return result.winner_team, result.level_change


@pytest.mark.parametrize("lang", ["en", "zh", "zh-hant"])
def test_the_published_bury_replay_table(lang):
    walk = _hand(121)
    banker_cards = walk["dealt"][2] + walk["kitty"]
    rows = _table(_source(lang, "burying-the-kitty"), r"Void made|做出绝门|做出絕門")
    assert len(rows) == 4
    void_word = {"none": None, "没有": None, "沒有": None, "spades": "S", "黑桃": "S", "diamonds": "D", "方块": "D", "方塊": "D"}
    for bury_cell, points_cell, void_cell, score_cell in rows:
        bury = _cards_in(bury_cell)
        if not bury:
            suit = "D" if re.search(r"diamonds|方块|方塊", bury_cell) else None
            assert suit, bury_cell
            bury = [c for c in banker_cards if c[0] == suit and card_rank(c) != "2"]
        assert len(bury) == 8, bury_cell
        hand = _hand(121, tuple(bury))
        kept = Counter(banker_cards) - Counter(bury)
        voids = [s for s in "SHD" if not any(c[0] == s and card_rank(c) != "2" for c in kept.elements())]
        assert voids == ([void_word[void_cell]] if void_word[void_cell] else []), (lang, bury_cell)
        assert _int(points_cell) == total_points(bury), (lang, bury_cell)
        assert _int(score_cell) == hand["rnd"].attacker_points, (lang, bury_cell)


@pytest.mark.parametrize("lang", ["en", "zh", "zh-hant"])
def test_the_published_kitty_risk_table(lang):
    text = _source(lang, "burying-the-kitty")
    rows = _table(text, r"Buried 15 is worth|底里 15 分变成|底裡 15 分變成")
    cards_led = {"A single": 1, "A pair": 2, "A tractor of two pairs": 4, "单张": 1, "对子": 2, "两连对": 4,
                 "單張": 1, "對子": 2, "兩連對": 4}
    assert [cards_led[r[0]] for r in rows] == [1, 2, 4]
    for lead, worth in rows:
        assert _int(worth) == 15 * KITTY_MULTIPLIER * cards_led[lead], (lang, lead)


@pytest.mark.parametrize("slug", ["scoring-and-levels", "rules"])
@pytest.mark.parametrize("lang", ["en", "zh", "zh-hant"])
def test_the_published_scoring_table(lang, slug):
    rows = _table(_source(lang, slug), r"Attackers' points|闲家得分|閒家得分")
    assert len(rows) == 8
    expected_low = 0
    for points_cell, result in rows:
        bounds = [int(n) for n in re.findall(r"\d+", points_cell)]
        assert bounds[0] == expected_low, (lang, points_cell)
        expected_low = bounds[-1] + 5
        attackers = bool(re.match(r"Attackers|闲家|閒家", result))
        gain = re.search(r"up (\d+)|升 (\d+) [级級]", result)
        levels = int(next(g for g in gain.groups() if g)) if gain else 0
        if not gain:
            assert re.search(r"no level change|不升[级級]", result), result
        for points in bounds:
            assert _finish(points) == (int(attackers), levels), (lang, points_cell, points)


@pytest.mark.parametrize("lang", ["en", "zh", "zh-hant"])
def test_the_rules_tables(lang):
    text = _source(lang, "rules")
    deck = make_deck()
    rows = _table(text, r"In two decks|两副牌里|兩副牌裡")
    assert [r[0] for r in rows] == ["5", "10", "K"]
    for rank, points, total in rows:
        each = total_points([f"S{rank}"])
        copies = sum(card_rank(c) == rank for c in deck)
        assert _int(points) == each and [int(n) for n in re.findall(r"\d+", total)] == [copies, copies * each], (lang, rank)
    assert sum(total_points([c]) for c in deck) == 200 and re.search(r"200 (points|分)", text)
    rows = _table(text, r"Kitty points|底分乘")
    cards_led = {"A single": 1, "A pair": 2, "A pair and a single": 3, "A tractor of two pairs": 4,
                 "单张": 1, "对子": 2, "一对加一张": 3, "两连对": 4, "單張": 1, "對子": 2, "一對加一張": 3, "兩連對": 4}
    assert [cards_led[r[0]] for r in rows] == [1, 2, 3, 4]
    for lead, times in rows:
        assert _int(times) == KITTY_MULTIPLIER * cards_led[lead], (lang, lead)
    assert "×12" in _source(lang, "how-to-win") and KITTY_MULTIPLIER * 6 == 12


def test_a_tie_goes_to_the_card_played_first():
    top = decompose(["SA"], H2).top_level()
    assert not beats(["SA"], ["SA"], "S", top, H2)[0]


def _walk_facts() -> dict[str, tuple[int, ...]]:
    walk = _hand(121)
    rnd, tricks = walk["rnd"], walk["tricks"]
    before_last = _attacker_points_before(walk, len(tricks) - 1)
    buried = total_points(rnd.buried)
    last_points = tricks[-1].points
    _, change = _finish(rnd.attacker_points, "2")
    trumps = [c for c in walk["dealt"][2] + walk["kitty"] if rnd.ordering.is_trump(c)]
    side = Counter(rnd.ordering.eff_suit(c) for c in walk["dealt"][2] + walk["kitty"])
    overcall = _hand(108)
    deal = Round("2", None, random.Random(108))
    while deal._deal_pos < 85:
        deal.deal_next()

    def count(cards, suit):
        return sum(1 for c in cards if c in ("LJ", "BJ") or card_rank(c) == "2" or c[0] == suit)

    d0, d2 = overcall["dealt"][0], overcall["dealt"][2]
    ordering = Ordering("C", "2")
    return {
        "show": (walk["shows"][0][0] + 1,),
        "buried": (buried,),
        "trick3": (tricks[2].points,),
        "trick5": (tricks[4].points,),
        "ruffs": (tricks[3].points,),
        "before_last": (before_last,),
        "kitty_single": (buried, KITTY_MULTIPLIER, rnd.kitty_bonus),
        "kitty_pair": (buried, 2 * KITTY_MULTIPLIER, buried * 2 * KITTY_MULTIPLIER),
        "pair_total": (before_last, before_last + buried * 2 * KITTY_MULTIPLIER),
        "last_points": (last_points,),
        "final": (rnd.attacker_points,),
        "short": (80 - rnd.attacker_points,),
        "no_bonus": (rnd.attacker_points - rnd.kitty_bonus,),
        "new_level": (2 + change,),
        "change": (change,),
        "trumps": (len(trumps),),
        "side": (side["S"], side["H"], side["D"]),
        "suit_trumps": (sum(ordering.is_trump(c) for c in make_deck()),),
        "nt_trumps": (sum(Ordering(None, "2").is_trump(c) for c in make_deck()),),
        "average": (round(25 * 36 / 108),),
        "nt_average": (round(25 * 12 / 108),),
        "overcall_shows": (overcall["shows"][0][0] + 1, overcall["shows"][1][0] + 1),
        "at_85": (count(deal.hands[0], "S"), count(deal.hands[0], "H")),
        "dealt_counts": (count(d0, "S"), count(d0, "H"), count(d2, "S"), count(d2, "H")),
        "team_loss": (count(d0, "S") + count(d2, "S") - count(d0, "H") - count(d2, "H"),),
        "real_throw": (overcall["tricks"][0].points,),
    }


# (guide, english pattern, chinese pattern, fact). Each pattern must match the
# source at least once, and every match's numbers must equal the fact.
CLAIMS = [
    ("how-to-play", r"as the (\d+)th card dealt", r"发到第 (\d+) 张牌时", "show"),
    ("how-to-play", r"That is (\d+) of the 108 cards", r"108 张里有 (\d+) 张主", "suit_trumps"),
    ("how-to-play", r"North buried ♦5 and ♠K, (\d+) points", r"北家埋了 ♦5 和 ♠K，(\d+) 分", "buried"),
    ("how-to-play", r"the ♥K's (\d+) points went", r"♥K 的 (\d+) 分就让闲家拿走了", "trick3"),
    ("how-to-play", r"That's (\d+) points the attackers didn't get", r"这一轮 (\d+) 分，闲家一分没拿到", "trick5"),
    ("how-to-play", r"the attackers had (\d+), well short", r"进最后一轮之前，闲家只有 (\d+) 分", "before_last"),
    ("how-to-play", r"the kitty: (\d+) points, doubled", r"底里 (\d+) 分，最后一轮首家出的是单张", "buried"),
    ("how-to-play", r"The (\d+) in the trick", r"这一轮本身的 (\d+) 分", "last_points"),
    ("how-to-play", r"plus (\d+) from the kitty took the attackers from (\d+) to (\d+)",
     r"底里的 (\d+) 分，闲家从 (\d+) 分变成 (\d+) 分", None),
    ("how-to-play", r"At (\d+) the attackers fell (\d+) short", r"(\d+) 分，差 (\d+) 分不到 80", None),
    ("how-to-play", r"North–South's level, (\d+)", r"打南北的级：(\d+)", "new_level"),
    ("how-to-play", r"North's (\d+) buried points", r"北家埋的 (\d+) 分差点", "buried"),
    ("how-to-play", r"the attackers had (\d+)\.", r"不算抠底，闲家只有 (\d+) 分", "no_bonus"),
    ("how-to-play", r"North's ruff on trick 4 kept (\d+) points", r"第四轮北家那一毙，就保住了 (\d+) 分", "ruffs"),
    ("burying-the-kitty", r"North had (\d+) trumps", r"北家有 (\d+) 张主", "trumps"),
    ("burying-the-kitty", r"labels: Trumps \((\d+)\)", r"labels: 主牌（(\d+) 张）", "trumps"),
    ("burying-the-kitty", r"Spades \((\d+)\) \| Hearts \((\d+)\) \| Diamonds \((\d+)\)",
     r"黑桃（(\d+) 张） \| 红桃（(\d+) 张） \| 方块（(\d+) 张）", "side"),
    ("burying-the-kitty", r"♦J ♦Q, (\d+) points, and kept", r"♦J ♦Q，(\d+) 分，留一张", "buried"),
    ("burying-the-kitty", r"scoring the kitty at (\d+) × (\d+) = (\d+)", r"抠底 (\d+) × (\d+) = (\d+) 分", "kitty_single"),
    ("burying-the-kitty", r"for (\d+) in all", r"一共 (\d+) 分", "final"),
    ("burying-the-kitty", r"but by (\d+) points", r"只赢了 (\d+) 分", "short"),
    ("burying-the-kitty", r"it buried (\d+) points in the hand above", r"它埋了 (\d+) 分", "buried"),
    ("burying-the-kitty", r"holds about (\d+)\.", r"平均只有 (\d+) 张左右的主", "average"),
    ("scoring-and-levels", r"buried ♦5 and ♠K, (\d+) points", r"庄家埋了 ♦5 和 ♠K，(\d+) 分", "buried"),
    ("scoring-and-levels", r"The attackers had (\d+) going into", r"进最后一轮前闲家有 (\d+) 分", "before_last"),
    ("scoring-and-levels", r"the trick held a (\d+)", r"这一轮里有 (\d+) 分", "last_points"),
    ("scoring-and-levels", r"the kitty added (\d+) × (\d+) = (\d+)", r"底里再加 (\d+) × (\d+) = (\d+) 分", "kitty_single"),
    ("scoring-and-levels", r"Final score (\d+)", r"最后 (\d+) 分", "final"),
    ("scoring-and-levels", r"worth (\d+) × (\d+) = (\d+)", r"光底牌就是 (\d+) × (\d+) = (\d+) 分", "kitty_pair"),
    ("scoring-and-levels", r"taking them from (\d+) to at least (\d+)", r"闲家从 (\d+) 分至少到 (\d+) 分", "pair_total"),
    ("scoring-and-levels", r"The (\d+) in the real hand above", r"上面那局的 (\d+) 分", "final"),
    ("scoring-and-levels", r"is one level for the defenders()", r"是庄家方升 (\d+) 级", None),
    ("scoring-and-levels", r"Five more points()", r"再多 (\d+) 分", None),
    ("declaring-trump", r"as the (\d+)th card\. At card (\d+)", r"摸到第 (\d+) 张时亮了 ♠2。第 (\d+) 张", "overcall_shows"),
    ("declaring-trump", r"spades as trump gave you (\d+) .*?Hearts gave you (\d+)",
     r"按黑桃数有 (\d+) 张（.*?按红桃数只有 (\d+) 张", "at_85"),
    ("declaring-trump", r"you held (\d+) trumps counted as spades and (\d+) as hearts; your partner, (\d+) and (\d+)",
     r"你按黑桃数有 (\d+) 张主，按红桃 (\d+) 张；对家是 (\d+) 张和 (\d+) 张", "dealt_counts"),
    ("declaring-trump", r"cost the team (\d+) trumps", r"一共少了 (\d+) 张主", "team_loss"),
    ("declaring-trump", r"has (\d+) trumps", r"有花色的主一共 (\d+) 张", "suit_trumps"),
    ("declaring-trump", r"holds about (\d+) on average", r"平均 (\d+) 张左右", "average"),
    ("declaring-trump", r"(\d+) in the deck, about (\d+) a hand", r"一共 (\d+) 张，每家 (\d+) 张左右", None),
    ("pairs-tractors-throws", r"The throw stood and took (\d+) points", r"甩牌成立，一手拿了 (\d+) 分", "real_throw"),
]


def _expected(fact: str | None, pattern: str, facts: dict) -> tuple[int, ...] | None:
    if fact is not None:
        return facts[fact]
    special = {
        "plus (\\d+) from the kitty": (facts["kitty_single"][2],) + facts["pair_total"][:1] + facts["final"],
        "底里的 (\\d+) 分，闲家从": (facts["kitty_single"][2],) + facts["pair_total"][:1] + facts["final"],
        "At (\\d+) the attackers fell": facts["final"] + facts["short"],
        "(\\d+) 分，差 (\\d+) 分不到 80": facts["final"] + facts["short"],
        "是庄家方升 (\\d+) 级": facts["change"],
        "再多 (\\d+) 分": facts["short"],
        "(\\d+) in the deck, about": facts["nt_trumps"] + facts["nt_average"],
        "一共 (\\d+) 张，每家": facts["nt_trumps"] + facts["nt_average"],
    }
    for key, value in special.items():
        if pattern.startswith(key) or key in pattern:
            return value
    return None  # an English phrase with no number, checked by presence only


@pytest.mark.parametrize("slug, en, zh, fact", CLAIMS)
def test_each_published_number_matches_the_engine(slug, en, zh, fact):
    facts = _walk_facts()
    for lang, pattern in (("en", en), ("zh", zh)):
        text = _source(lang, slug)
        matches = list(re.finditer(pattern, text, re.S))
        assert matches, f"{lang}/{slug}.md no longer says {pattern!r}: update the claim with the text"
        want = _expected(fact, pattern, facts)
        for m in matches:
            got = tuple(int(g) for g in m.groups() if g)
            if want is not None:
                assert got == want, (lang, slug, m.group(0), want)
            else:
                assert got == (), (lang, slug, m.group(0))


# Another name for a game, which the Traditional guides give Taiwan and Hong
# Kong readers wherever the game is named; dropped from both sides.
HANT_ONLY = ("（大老二）", "（紅心大戰）")
CHINESE_NUMERALS = "〇零一二三四五六七八九十百千万两半"
HANT_NUMERALS = str.maketrans({"萬": "万", "兩": "两"})


def _fact_tokens(text: str, hant: bool) -> list[str]:
    """Every number, card, symbol and Latin word in a Chinese source, in order:
    what a script conversion must leave unchanged. The page dates are the
    Traditional page's own."""
    text = re.sub(r"^(updated|published): .*$", "", text, flags=re.M)
    for extra in HANT_ONLY:
        text = text.replace(extra, "").replace(extra.replace("紅心大戰", "红心大战"), "")
    if hant:
        text = text.translate(HANT_NUMERALS).replace("/zh-hant/", "/zh/").replace("/rules/zh-hant", "/rules/zh").replace("lang: hant", "lang: zh")
    return re.findall(rf"[0-9]+|[♠♥♦♣]|[A-Za-z]+|[−+×=%]|[{CHINESE_NUMERALS}]", text)


@pytest.mark.parametrize("slug", ["rules", *sorted(p.stem for p in (GUIDES / "zh").glob("*.md"))])
def test_each_traditional_guide_states_the_simplified_ones_facts(slug):
    zh = _fact_tokens(_source("zh", slug), hant=False)
    hant = _fact_tokens(_source("zh-hant", slug), hant=True)
    assert hant == zh, next((i, zh[i - 3:i + 3], hant[i - 3:i + 3]) for i in range(min(len(zh), len(hant)) + 1)
                           if i >= min(len(zh), len(hant)) or zh[i] != hant[i])


def test_every_simplified_guide_has_a_traditional_one():
    assert sorted(p.name for p in (GUIDES / "zh").glob("*.md")) == sorted(p.name for p in (GUIDES / "zh-hant").glob("*.md"))


def test_the_published_levels_diagrams():
    walk = _hand(121)
    _, change = _finish(walk["rnd"].attacker_points, "2")
    for lang in ("en", "zh", "zh-hant"):
        body = re.search(r"kind: levels\nfrom: (\w+)\nto: (\w+)", _source(lang, "how-to-play"))
        assert body.groups() == ("2", str(2 + change))
        body = re.search(r"kind: levels\nfrom: (\w+)\nto: (\w+)", _source(lang, "names-and-variants"))
        _, gain = _finish(20, body.group(1))
        assert body.group(2) == RANKS[RANKS.index(body.group(1)) + gain]


def test_the_published_other_numbers():
    for lang in ("en", "zh"):
        scoring = _source(lang, "scoring-and-levels")
        m = re.search(r"(\d+) \+ (\d+) \+ (\d+) = (\d+)", scoring)
        deck = make_deck()
        fives, tens, kings = (sum(total_points([c]) for c in deck if card_rank(c) == r) for r in ("5", "10", "K"))
        assert tuple(map(int, m.groups())) == (fives, tens, kings, 200)
        m = re.search(r"(\d+) in tricks plus (\d+) buried points under a pair lead is (\d+) \+ (\d+) = (\d+): up (\d+)"
                      r"|牌面上拿 (\d+) 分，底里 (\d+) 分、最后一轮首家出对子，就是 (\d+) \+ (\d+) = (\d+) 分：升 (\d+) 级",
                      scoring)
        tricks, buried, a, b, total, up = (int(g) for g in m.groups() if g)
        assert (a, b, total) == (tricks, buried * 2 * KITTY_MULTIPLIER, tricks + buried * 2 * KITTY_MULTIPLIER)
        assert _finish(total)[1] == up
        m = re.search(r"(\d+) buried points × (\d+) = (\d+)|底里 (\d+) 分 × (\d+) = (\d+)", scoring)
        buried, mult, total = (int(g) for g in m.groups() if g)
        assert (mult, total) == (2 * KITTY_MULTIPLIER, buried * mult)
        from shengji.engine.rules_profile import SHENGJIORG, kitty_multiplier
        m = re.search(r"×(\d+)[,，]? (?:not|而不是) ×(\d+)", scoring)
        lead = ["SA", "SA", "SK"]
        o = Ordering("H", "2")
        assert tuple(map(int, m.groups())) == (kitty_multiplier(lead, o, SHENGJIORG), kitty_multiplier(lead, o, ""))
        names = _source(lang, "names-and-variants")
        m = re.search(r"(\d+) (?:points|分)。?\.? ?(?:Four suits make|四门一共) (\d+)", names)
        assert tuple(map(int, m.groups())) == (total_points("S5 S5 S10 S10 SK SK".split()), 200)
        declaring = _source(lang, "declaring-trump")
        m = re.search(r"(?:until|发完后) (\d+) (?:seconds|秒).*?(?:at least|至少再留) (\d+)", declaring, re.S)
        from shengji.api.server import DECLARE_EXTEND, DECLARE_GRACE
        assert tuple(map(int, m.groups())) == (int(DECLARE_GRACE), int(DECLARE_EXTEND))


def test_pairs_need_identical_cards():
    assert decompose(["S2", "D2"], H2).components[0].kind == "single"
    assert decompose(["S9", "H9"], Ordering("H", "2")).components[0].kind == "single"


def test_the_level_rank_closes_the_gap():
    dec = decompose(["S7", "S7", "S9", "S9"], Ordering("H", "8"))
    assert [c.kind for c in dec.components] == ["tractor"]
    assert len(decompose(["S7", "S7", "S9", "S9"], H2).components) == 2


def test_no_trump_tractor_and_trump_counts():
    nt = Ordering(None, "7")
    assert [c.kind for c in decompose(["LJ", "LJ", "BJ", "BJ"], nt).components] == ["tractor"]
    deck = make_deck()
    assert sum(H2.is_trump(c) for c in deck) == 36
    assert sum(Ordering(None, "2").is_trump(c) for c in deck) == 12
    assert sum(total_points([c]) for c in deck) == 200
    assert round(25 * 36 / 108) == 8 and round(25 * 12 / 108) == 3


@pytest.mark.parametrize("hand, play, legal", [
    ("S3 S3 SJ SK", "SJ SK", False),
    ("S3 S3 SJ SK", "S3 S3", True),
    ("S3 SJ SK", "S3 SK", True),
    ("S3 C4 C5", "S3 C4", True),
    ("S3 C4 C5", "C4 C5", False),
])
def test_following_a_pair(hand, play, legal):
    try:
        validate_follow(play.split(), hand.split(), ["SQ", "SQ"], H2)
        ok = True
    except IllegalPlay:
        ok = False
    assert ok == legal


def test_following_a_tractor():
    lead = "S7 S7 S8 S8".split()
    hand = "SJ SJ SQ SQ S4 S4 SK".split()
    validate_follow("SJ SJ SQ SQ".split(), hand, lead, H2)
    with pytest.raises(IllegalPlay):
        validate_follow("SJ SJ S4 S4".split(), hand, lead, H2)
    assert beats("SJ SJ SQ SQ".split(), lead, "S", decompose(lead, H2).top_level(), H2)[0]
    other = "S4 S4 SJ SJ SK".split()
    validate_follow("S4 S4 SJ SJ".split(), other, lead, H2)
    with pytest.raises(IllegalPlay):
        validate_follow("S4 S4 SJ SK".split(), other, lead, H2)
    assert not beats("S4 S4 SJ SJ".split(), lead, "S", decompose(lead, H2).top_level(), H2)[0]
    # out of the suit: a trump tractor beats it, two separate trump pairs do not
    assert beats("H3 H3 H4 H4".split(), lead, "S", decompose(lead, H2).top_level(), H2)[0]
    assert not beats("H3 H3 H6 H6".split(), lead, "S", decompose(lead, H2).top_level(), H2)[0]


def test_throws():
    aak = "SA SA SK".split()
    rich = "SK SK SQ SQ SJ".split()
    assert validate_lead(aak, aak, [rich, [], []], H2) == (aak, None)
    # a pair that someone can top is forced
    played, msg = validate_lead("SA SQ SQ".split(), "SA SQ SQ".split(), [["SK", "SK"], [], []], H2)
    assert msg and sorted(played) == ["SQ", "SQ"]
    # the partner's hand counts: a throw is checked against all three other seats
    rnd = Round("2", 0)
    rnd.ordering, rnd.trump_suit = H2, "H"
    rnd.hands = [["SA", "SK"], ["C3", "C4"], ["SA", "S3"], ["C5", "C6"]]
    rnd.phase, rnd.turn, rnd.trick = "play", 0, Trick(leader=0)
    rnd.play(0, ["SA", "SK"])
    assert rnd.trick.plays[0].cards == ["SK"] and rnd.hands[0] == ["SA"]
    # a player out of the suit does not make a throw fail
    ruffer = "H3 H3 H5 C4".split()
    assert validate_lead("SA SK".split(), "SA SK".split(), [ruffer, ["S3"], ["S4"]], H2)[1] is None


def test_ruffing_a_throw_needs_the_shape():
    lead = "SA SA SK".split()
    top = decompose(lead, H2).top_level()
    assert beats("H3 H3 H5".split(), lead, "S", top, H2)[0]
    assert not beats("H3 H5 H9".split(), lead, "S", top, H2)[0]
    won, h_top = beats("H3 H3 H5".split(), lead, "S", top, H2)
    assert beats("H6 H6 H4".split(), lead, "T", h_top, H2)[0]


def test_declaration_strengths():
    rnd = _dealt(5)
    _give(rnd, 0, ["H2", "H2"])
    _give(rnd, 1, ["S2", "S2", "LJ"])
    _give(rnd, 3, ["C2"])
    rnd.declare(0, ["H2"])
    with pytest.raises(IllegalPlay):
        rnd.declare(3, ["C2"])           # a single cannot replace a single
    with pytest.raises(IllegalPlay):
        rnd.declare(1, ["LJ"])           # a single joker is no show
    rnd.declare(0, ["H2", "H2"])         # reinforcing your own show
    with pytest.raises(IllegalPlay):
        rnd.declare(1, ["S2", "S2"])     # a pair cannot replace a pair


def test_joker_pairs_replace_level_pairs_and_big_beats_little():
    """declaring-trump: a little-joker pair replaces a level pair, a big-joker
    pair replaces a little-joker pair; only an equal-strength pair cannot."""
    rnd = _dealt(5)
    _give(rnd, 0, ["H2", "H2"])
    _give(rnd, 1, ["LJ", "LJ"])
    _give(rnd, 3, ["BJ", "BJ"])
    rnd.declare(0, ["H2", "H2"])
    rnd.declare(1, ["LJ", "LJ"])
    rnd.declare(3, ["BJ", "BJ"])
    assert rnd.declaration["seat"] == 3


def test_jokers_and_level_cards_are_always_trump():
    """zh declaring-trump (常主) and the rules: whatever the trump suit,
    the jokers and all eight level cards are trump; side suits run A down to
    the lowest rank that is not the level (3 at level 2)."""
    for rank in RANKS:
        for trump in ("S", "H", "D", "C", None):
            o = Ordering(trump, rank)
            assert o.is_trump("BJ") and o.is_trump("LJ")
            assert all(o.is_trump(s + rank) for s in "SHDC")
    o = Ordering("H", "2")
    spades = sorted((c for c in make_deck() if o.eff_suit(c) == "S"), key=o.level)
    assert card_rank(spades[0]) == "3" and card_rank(spades[-1]) == "A"


def test_the_declare_window():
    from shengji.api.server import DECLARE_EXTEND, DECLARE_GRACE

    assert (DECLARE_GRACE, DECLARE_EXTEND) == (5.0, 3.0)


@pytest.mark.parametrize("points, winner_is_attacker, change", [
    (0, False, 3), (5, False, 2), (35, False, 2), (40, False, 1), (75, False, 1),
    (80, True, 0), (115, True, 0), (120, True, 1), (155, True, 1), (160, True, 2),
    (195, True, 2), (200, True, 3), (235, True, 3), (240, True, 4), (250, True, 4), (275, True, 4),
])
def test_the_scoring_table(points, winner_is_attacker, change):
    game = Game(start_level="5")
    rnd = Round("5", 0)
    rnd.phase, rnd.attacker_points = "round_end", points
    game.round, game.banker = rnd, 0
    result = game.finish_round()
    assert (result.winner_team == 1) == winner_is_attacker
    assert result.level_change == change
    assert result.next_banker == (1 if winner_is_attacker else 2)


def test_ace_caps_and_must_be_defended():
    game = Game(start_level="K")
    rnd = Round("K", 0)
    rnd.phase, rnd.attacker_points = "round_end", 0
    game.round, game.banker = rnd, 0
    assert game.finish_round().new_levels[0] == "A" and not game.game_over
    rnd = Round("A", 2)
    rnd.phase, rnd.attacker_points = "round_end", 85
    game.round = rnd
    assert not game.finish_round().game_over
    game2 = Game(start_level="A")
    rnd = Round("A", 0)
    rnd.phase, rnd.attacker_points = "round_end", 75
    game2.round, game2.banker = rnd, 0
    assert game2.finish_round().game_over


def test_the_kitty_multiplier_counts_the_cards_led():
    assert KITTY_MULTIPLIER == 2
    # scoring-and-levels' last trick: clubs trump, 25 buried, a pair led
    rnd = Round("2", 2)
    rnd.ordering = Ordering("C", "2")
    rnd.trump_suit = "C"
    rnd.hands = [["S4", "S8"], ["LJ", "LJ"], ["C10", "C10"], ["C9", "C9"]]
    rnd.buried = ["S5", "S10", "D10", "C3", "C4", "C6", "C7", "D3"]
    assert total_points(rnd.buried) == 25
    rnd.phase, rnd.turn, rnd.trick = "play", 3, Trick(leader=3)
    for seat in (3, 0, 1, 2):
        rnd.play(seat, list(rnd.hands[seat]))
    assert rnd.last_trick_winner == 1 and rnd.is_attacker(1)
    assert rnd.kitty_bonus == 100 and rnd.attacker_points == 100 + 20
    # a throw of a pair and a single: three cards led, x6
    assert KITTY_MULTIPLIER * len(["SA", "SA", "SK"]) == 6


# The toughest-decisions pages and the counting guide. Their positions come
# from the bot's self-play, and the simulated scores and percentages they
# quote come from play-outs that are not rerun here. The counts, the card
# points, the rules and the scoring each page states are checked below.

# (winner seat, plays in order) for every trick before the position.
DONT_FEED_HISTORY = [
    (0, "C10 C10 C8 C8 CA | C6 CJ CQ HJ S2 | C2 C5 C7 C7 CK | C2 C3 C3 C4 CA"),
    (0, "HK | H7 | H10 | H4"),
    (1, "S9 S9 | BJ BJ | H9 H9 | D2 D2"),
    (0, "H5 H5 | H2 H2 | H3 H7 | HA HA"),
    (3, "HQ | H3 | HK | DK"),
    (1, "CK | C5 | DK | C4"),
    (2, "SJ SJ | SA SA | S8 S8 | S3 S3"),
    (2, "SK | S6 | S5 | S6"),
    (0, "SQ | S5 | SK | S7"),
    (2, "DQ | D4 | DA | D8"),
]
DONT_FEED_HAND = "C9 D10 D3 D7 D8 DJ H10 LJ".split()
DONT_FEED_KITTY = "C6 CJ H4 H6 H8 S2 S4 S7".split()

LAST_THROW_HISTORY = [
    (2, "HJ | S2 | LJ | HJ"),
    (2, "CK CK | C8 C8 | D10 S5 | C6 C9"),
    (0, "CQ | CA | H9 | C4"),
    (2, "HA | D2 | H2 | H3"),
    (2, "CA CJ | C3 C7 | D5 SQ | C10 C3"),
    (0, "HA | C2 | H2 | H3"),
    (0, "HK HK | H10 H10 | H4 H5 | H9 S2"),
    (0, "H6 H6 | H5 H8 | H7 HQ | D2 H4"),
    (3, "H8 | D4 | C2 | BJ"),
    (1, "S10 | S6 | SA | S3"),
    (2, "DK | DA | D9 | D7"),
    (0, "C5 | C10 | HQ | DQ"),
    (2, "S9 S9 | S7 S7 | SJ SJ | S3 S8"),
    (1, "SQ | SK | S6 | SA"),
]
# Seats 0 to 3 at the last trick; seat 0 is the banker, seat 1 is you.
LAST_THROW_HANDS = ["D4 D9 DA DJ H7 LJ", "D3 D3 D6 D6 D8 D8", "BJ DJ DK S10 S8 SK", "D10 D5 D7 DQ S4 S5"]
LAST_THROW_KITTY = "C4 C5 C6 C7 C9 CJ CQ S4".split()


def _played(history) -> list[str]:
    return [c for _, plays in history for g in _groups(plays) for c in g]


def _matches(lang: str, slug: str, pattern: str) -> list[tuple[int, ...]]:
    found = [tuple(int(g) for g in m.groups()) for m in re.finditer(pattern, _source(lang, slug))]
    assert found, f"{lang}/{slug}.md no longer says {pattern!r}: update the claim with the text"
    return found


def test_the_last_trick_throw_page():
    o = Ordering("H", "2")
    played = _played(LAST_THROW_HISTORY)
    hand = LAST_THROW_HANDS[1].split()
    plain_diamonds = [c for c in played if o.eff_suit(c) == "D"]
    assert len(plain_diamonds) == 8 and len(set(plain_diamonds)) == 8
    unseen = Counter(c for c in make_deck() if o.eff_suit(c) == "D") - Counter(plain_diamonds) - Counter(hand)
    assert [c for c, n in unseen.items() if n == 2] == ["DJ"]
    assert [c.kind for c in decompose(hand, o).components] == ["pair", "pair", "pair"]
    attackers = sum(total_points(_groups(p)[0] + sum(_groups(p)[1:], [])) for w, p in LAST_THROW_HISTORY if w in (1, 3))
    still_out = 200 - total_points(played) - total_points(hand)
    assert (attackers, still_out) == (20, 55)
    # a void player trumps the six only with three trump pairs
    top = decompose(hand, o).top_level()
    assert beats("H3 H3 H5 H5 H9 H9".split(), hand, "D", top, o)[0]
    assert not beats("H3 H3 H5 H5 H9 HK".split(), hand, "D", top, o)[0]
    # the throw stands against the real hands, and the last trick plays out
    others = [LAST_THROW_HANDS[s].split() for s in (2, 3, 0)]
    assert validate_lead(hand, list(hand), others, o) == (hand, None)
    rnd = Round("2", 0)
    rnd.ordering, rnd.trump_suit = o, "H"
    rnd.hands = [h.split() for h in LAST_THROW_HANDS]
    rnd.buried = list(LAST_THROW_KITTY)
    rnd.attacker_points = attackers
    rnd.phase, rnd.turn, rnd.trick = "play", 1, Trick(leader=1)
    for seat in (1, 2, 3, 0):
        rnd.play(seat, list(rnd.hands[seat]))
    trick = rnd.last_trick.points
    kitty = total_points(LAST_THROW_KITTY)
    assert rnd.last_trick_winner == 1 and (trick, kitty, rnd.kitty_bonus) == (50, 5, 60)
    assert rnd.attacker_points == 130 and kitty * KITTY_MULTIPLIER * len(hand) == 60
    assert _finish(130, "2") == (1, 1)
    for lang in ("en", "zh"):
        slug = "tough-last-trick-throw"
        assert _matches(lang, slug, r"(\d+) × 2 × 6 = (\d+)") == [(kitty, 60)]
        assert _matches(lang, slug, r"(\d+) \+ (\d+) \+ (\d+) = (\d+)") == [(20, trick, 60, 130)]
        out = r"\*\*Still out:\*\* (\d+) points" if lang == "en" else r"\*\*还剩：\*\*(\d+) 分"
        assert _matches(lang, slug, out) == [(still_out,)]
        seen = r"\*\*Diamonds played:\*\* (\d+)" if lang == "en" else r"\*\*已出方块：\*\*(\d+) 张"
        assert _matches(lang, slug, seen) == [(8,)]
        body = re.search(r"kind: levels\nfrom: (\w+)\nto: (\w+)", _source(lang, slug))
        assert body.groups() == ("2", "3")


def test_the_dont_feed_page_and_the_counting_example():
    o = Ordering("D", "9")
    played = _played(DONT_FEED_HISTORY)
    higher = [c for c in make_deck() if c[0] == "S" and o.eff_suit(c) == "S" and card_rank(c) in ("J", "Q", "K", "A")]
    out = Counter(higher) - Counter(played) - Counter(DONT_FEED_HAND) - Counter(DONT_FEED_KITTY)
    assert len(higher) == 8 and list(out.elements()) == ["SQ"]
    assert not any(o.eff_suit(c) == "S" for c in DONT_FEED_HAND)
    assert sum(o.is_trump(c) for c in DONT_FEED_HAND) == 7
    attackers = sum(total_points(_groups(p)[0] + sum(_groups(p)[1:], [])) for w, p in DONT_FEED_HISTORY if w in (1, 3))
    trick = total_points(["S10", "S10", "H10"])
    assert (attackers, trick) == (45, 30)
    for lang in ("en", "zh"):
        feed = r"takes the attackers from (\d+) to (\d+)" if lang == "en" else r"闲家从 (\d+) 分到 (\d+) 分"
        assert _matches(lang, "tough-dont-feed-the-trick", feed) == [(attackers, attackers + trick)]
        for slug in ("tough-dont-feed-the-trick", "counting-cards"):
            label = r"labels: Played \((\d+)\) \| Still out \((\d+)\)" if lang == "en" else r"labels: 已出（(\d+) 张） \| 还在外面（(\d+) 张）"
            assert _matches(lang, slug, label) == [(7, 1)]
    assert _finish(70, "9") == (0, 1)


def test_the_bury_page():
    o = Ordering(None, "2")
    hand = ("BJ BJ C10 C2 C4 C4 C6 C7 CA CQ D10 D2 D2 D5 D6 D8 H2 H3 H4 H6 H7 H8 H9 HA HK HQ LJ "
            "S2 S3 S5 S8 S9 SJ").split()
    trumps = sum(o.is_trump(c) for c in hand)
    deck_trumps = sum(o.is_trump(c) for c in make_deck())
    assert (len(hand), trumps, deck_trumps) == (33, 8, 12)
    for lang in ("en", "zh"):
        text = _source(lang, "tough-bury-short-suits")
        situation = text[:text.index("- **A.**")]
        shown = [c for line in re.findall(r"^cards: ([^\n]+)", situation, re.M) for c in line.split() if c != "|"]
        assert sorted(shown) == sorted(hand)
        options = dict(re.findall(r"^- \*\*([AB])\.\*\* ([^:：]+)", text, re.M))
        a, b = (_cards_in(options[k]) for k in "AB")
        assert len(a) == len(b) == 8 and not Counter(a) - Counter(hand) and not Counter(b) - Counter(hand)
        assert (total_points(a), total_points(b)) == (20, 0)
        kept = Counter(hand) - Counter(a)
        assert [c for c in kept.elements() if not o.is_trump(c) and c[0] in "DS"] == ["SJ"]
        mine = r"\*\*Your trumps:\*\* (\d+) of the (\d+)" if lang == "en" else r"\*\*你的主：\*\*(\d+) 张里你有 (\d+) 张"
        want = (trumps, deck_trumps) if lang == "en" else (deck_trumps, trumps)
        assert _matches(lang, "tough-bury-short-suits", mine) == [want]
        body = re.search(r"kind: levels\nfrom: (\w+)\nto: (\w+)", text)
        assert body.groups() == ("2", "3")
    assert _finish(45, "2") == (0, 1)


def test_the_feed_page():
    o = Ordering("S", "8")
    lead = "C3 C3 CJ CJ CA".split()
    assert sorted(c.kind for c in decompose(lead, o).components) == ["pair", "pair", "single"]
    top = decompose(lead, o).top_level()
    assert beats("S3 S3 S6 S6 S9".split(), lead, "C", top, o)[0]          # two trump pairs and a trump
    assert not beats("S3 S3 S6 S9 SK".split(), lead, "C", top, o)[0]      # one pair is not the shape
    for lang in ("en", "zh"):
        text = _source(lang, "tough-feed-partners-throw")
        options = re.findall(r"^- \*\*[A-D]\.\*\* ([^:：]+)[:：] ?(\d+ points|\d+ 分|no points|没有分)", text, re.M)
        assert len(options) == 4, lang
        for cards, points in options:
            stated = 0 if re.match(r"no points|没有分", points) else _int(points)
            assert total_points(_cards_in(cards)) == stated, (lang, cards)
        body = re.search(r"kind: levels\nfrom: (\w+)\nto: (\w+)", text)
        assert body.groups() == ("8", "9")
    assert _finish(75, "8") == (0, 1)


def test_the_keep_the_jokers_page():
    kitty_cards = "C4 C6 D3 H10 H6 H6 H8 H9".split()
    kitty = total_points(kitty_cards)
    assert kitty == 10
    assert total_points("H5 H5 H4 HQ H7 H7".split()) == 10 and total_points(["CK", "SJ"]) == 10
    for lang in ("en", "zh"):
        slug = "tough-keep-the-big-jokers"
        line = re.search(r"\*\*(?:Your kitty:|你埋的底：)\*\* ?([^\n]+)", _source(lang, slug)).group(1)
        assert sorted(_cards_in(line)) == sorted(kitty_cards) and _int(line.split(",")[-1].split("，")[-1]) == kitty
        mult = r"(\d+) for a single, (\d+) for a pair" if lang == "en" else r"单张是 (\d+) 分，对子是 (\d+) 分"
        assert _matches(lang, slug, mult) == [(kitty * KITTY_MULTIPLIER, kitty * KITTY_MULTIPLIER * 2)]
        body = re.search(r"kind: levels\nfrom: (\w+)\nto: (\w+)", _source(lang, slug))
        assert body.groups() == ("2", "3")
    assert _finish(40, "2") == (0, 1) and _finish(35, "2") == (0, 2)


def test_the_counting_guide_numbers():
    deck = make_deck()
    suit = Ordering("H", "2")
    in_suit = sum(1 for c in deck if c[0] == "H" and card_rank(c) != "2")
    expected = {
        "suit": sum(suit.is_trump(c) for c in deck),
        "nt": sum(Ordering(None, "2").is_trump(c) for c in deck),
        "rest": in_suit,
        "total": total_points(deck),
    }
    assert (expected["suit"], expected["nt"], expected["rest"]) == (36, 12, 24)
    patterns = {
        "en": {"suit": r"there are (\d+) trumps in the deck", "nt": r"there are (\d+), the jokers",
               "rest": r"the other (\d+) cards of the trump suit", "total": r"(\d+) points in all"},
        "zh": {"suit": r"一共 (\d+) 张主", "nt": r"无主时只有 (\d+) 张", "rest": r"主花色的另外 (\d+) 张",
               "total": r"算分，一共 (\d+) 分"},
    }
    for lang, pats in patterns.items():
        for key, pattern in pats.items():
            assert _matches(lang, "counting-cards", pattern) == [(expected[key],)], (lang, key)
