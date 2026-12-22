"""The how-to-play page's engine data.

* ``walkthrough``: every trick of the hand the page teaches from (seed 121,
  SmartBot in every seat): who led, the four plays, the winner, the points and
  the attackers' running total, with the kitty bonus at the end.
* ``buried``: the 8 cards its banker buried.
* ``moves``: the page's "your move" questions. Each is a position the reader
  plays last in, the cards shown, and for every way to answer with ``need`` of
  them the engine's verdict: refused, or the winner, the trick's points and
  the attackers' total after it. ``trick``, ``pair`` and ``feed`` are tricks 1,
  3 and 16 of the hand; ``ruff`` is a made-up trick.
* ``owed``: a throw that holds a pair, led by East, and what each hand must
  give it.
* ``throws``: three leads from one made-up hand, and what each may play.
* ``bands``: what each attackers' total from 0 to 200 does.

Usage (from server/): python scripts/seo_stats/howto_cases.py [OUT.json]
The default output is web/src/guides/__fixtures__/howto_cases.json.
"""

from __future__ import annotations

import copy
import itertools
import json
import random
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SERVER))

from shengji.engine.cards import Ordering  # noqa: E402
from shengji.engine.game import Game  # noqa: E402
from shengji.engine.legal import IllegalPlay, validate_lead  # noqa: E402
from shengji.engine.round import Round, Trick  # noqa: E402

FIXTURE = SERVER.parent / "web" / "src" / "guides" / "__fixtures__" / "howto_cases.json"
ORDER = Ordering("C", "2")
SEATS = {0: "S", 1: "W", 2: "N", 3: "E"}
YOU, BANKER = 1, 2
# question: (trick of the hand, the cards shown, how many to play)
ASKED = {
    "trick": (1, "S6 S7 S9 SJ H3 D9", 1),
    "pair": (3, "H3 H3 H4 H5 H6 H8 H8", 2),
    "feed": (16, "C8 C10 CJ CA S2 H2", 1),
}
RUFF = ["DK H6", "C6 H7 S9", "DA H3", "D5 H4"]
RUFF_PLAYED = [["DA"], ["D5"], ["DK"]]
# from South: what each seat holds, and what it plays once East has led
OWED_HANDS = ["SQ SQ S9 S4", "S10 S10 S7 S3", "SJ S8 S5 D4", "SA SA SK S6"]
OWED = ["SQ SQ S4", "S10 S10 S3", "SJ S8 S5", "SA SA SK"]
THROW_HANDS = ["SA SK SK S7 D9", "SQ SQ S9 S3 H4", "S5 S4 D3 D7", "SJ S10 S6 H5 H8"]
THROWS = ["SA SK SK", "SK SK S7", "SA S7"]


def table(hands: list[list[str]], leader: int, *, buried: list[str] | None = None, attackers: int = 0,
          order: Ordering = ORDER) -> Round:
    """A round at the play phase with these cards left, clubs trump, 2s the
    level, and North the banker."""
    rnd = Round(order.trump_rank, BANKER, random.Random(0))
    rnd.hands = [list(h) for h in hands]
    rnd.kitty, rnd.buried = [], list(buried or [])
    rnd.trump_suit, rnd.trump_is_nt, rnd.ordering = order.trump_suit, order.trump_suit is None, order
    rnd.phase, rnd.trick, rnd.turn, rnd.attacker_points = "play", Trick(leader=leader), leader, attackers
    return rnd


def answers(before: Round, shown: list[str], need: int) -> dict[str, dict]:
    out = {}
    for combo in sorted(set(itertools.combinations(sorted(shown), need))):
        rnd = copy.deepcopy(before)
        try:
            rnd.play(YOU, list(combo))
        except IllegalPlay:
            out[" ".join(combo)] = {"legal": False}
            continue
        trick = rnd.last_trick
        out[" ".join(combo)] = {"legal": True, "winner": SEATS[trick.winner], "points": trick.points,
                                "attackers": rnd.attacker_points}
    return out


def bands() -> dict[str, list]:
    out = {}
    for points in range(0, 205, 5):
        game = Game(random.Random(0))
        game.banker = 0
        rnd = game.start_round()
        rnd.banker, rnd.phase, rnd.attacker_points = 0, "round_end", points
        result = game.finish_round()
        out[str(points)] = ["def" if result.winner_team == 0 else "att", result.level_change]
    return out


def play_hand() -> tuple[Round, list[Trick], dict[int, Round]]:
    """The hand played out, its tricks, and the table each time the reader's
    seat had the move, by trick number."""
    from shengji.ai.smart import SmartBot

    rnd = Round("2", None, random.Random(121))
    bots = [SmartBot() for _ in range(4)]
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        cards = bots[seat].decide_declare(rnd, seat)
        if cards:
            try:
                rnd.declare(seat, cards)
            except IllegalPlay:
                pass
    for seat in range(4):
        cards = bots[seat].decide_declare(rnd, seat, final=True)
        if cards:
            try:
                rnd.declare(seat, cards)
            except IllegalPlay:
                pass
    rnd.finalize_declare()
    rnd.bury(rnd.banker, bots[rnd.banker].decide_bury(rnd, rnd.banker))
    tricks: list[Trick] = []
    before_you: dict[int, Round] = {}
    while rnd.phase == "play":
        seat = rnd.turn
        if seat == YOU:
            before_you[len(tricks) + 1] = copy.deepcopy(rnd)
        before = rnd.last_trick
        rnd.play(seat, bots[seat].decide_play(rnd, seat))
        if rnd.last_trick is not before:
            tricks.append(rnd.last_trick)
    return rnd, tricks, before_you


def walkthrough(rnd: Round, tricks: list[Trick]) -> list[dict]:
    out, total = [], 0
    for t in tricks:
        if rnd.is_attacker(t.winner):
            total += t.points
        out.append({"plays": [[SEATS[p.seat], p.cards] for p in t.plays], "winner": SEATS[t.winner],
                    "points": t.points, "attackers": total})
    out[-1]["kitty"] = rnd.kitty_bonus
    out[-1]["final"] = rnd.attacker_points
    return out


def build() -> dict:
    rnd, tricks, before_you = play_hand()
    moves = {name: {"trick": n, "shown": cards.split(), "need": need, "answers": answers(before_you[n], cards.split(), need)}
             for name, (n, cards, need) in ASKED.items()}
    ruff = table([h.split() for h in RUFF], BANKER)
    for i, cards in enumerate(RUFF_PLAYED):
        ruff.play((BANKER + i) % 4, cards)
    shown = RUFF[YOU].split()
    moves["ruff"] = {"plays": RUFF_PLAYED, "shown": shown, "need": 1, "answers": answers(ruff, shown, 1)}
    owed = table([h.split() for h in OWED_HANDS], 3)
    for seat in (3, 0, 1, 2):
        owed.play(seat, OWED[seat].split())
    trick = owed.last_trick
    follow = {"plays": [[SEATS[p.seat], p.cards] for p in trick.plays], "winner": SEATS[trick.winner], "points": trick.points}
    hands = [h.split() for h in THROW_HANDS]
    throws = [{"lead": lead.split(), "played": validate_lead(lead.split(), hands[0], hands[1:], ORDER)[0]} for lead in THROWS]
    return {"walkthrough": walkthrough(rnd, tricks), "buried": sorted(rnd.buried), "moves": moves, "owed": follow, "throws": throws, "bands": bands()}


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else FIXTURE
    out.write_text(json.dumps(build(), separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{out}")


if __name__ == "__main__":
    main()
