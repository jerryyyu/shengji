"""The how-to-play page's engine data: the follow checker's positions and the
whole walkthrough hand.

* ``follow``: for each position (a lead, clubs trump, 2 as the level rank, and
  one 9-card hand), every set of cards from the hand of the lead's size,
  keyed by the hand indices it uses, with the engine's verdict: ``ok`` or
  ``win`` (legal; ``win`` when it would beat the lead) or the reason it is
  illegal (``suit``, ``pair``, ``tractor``, ``all``). The page's script only
  looks these up.
* ``hand``: the 25 tricks of the walkthrough hand (seed 121, SmartBot in every
  seat): who led, the four plays, the winner, the points and the attackers'
  running total, with the kitty bonus at the end.

Usage (from server/): python scripts/seo_stats/howto_cases.py [OUT.json]
The default output is web/src/guides/__fixtures__/howto_cases.json.
"""

from __future__ import annotations

import itertools
import json
import random
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SERVER))

from shengji.engine.cards import Ordering  # noqa: E402
from shengji.engine.combos import decompose  # noqa: E402
from shengji.engine.legal import IllegalPlay, beats, uniform_suit, validate_follow  # noqa: E402
from shengji.engine.round import Round  # noqa: E402

FIXTURE = SERVER.parent / "web" / "src" / "guides" / "__fixtures__" / "howto_cases.json"
ORDER = Ordering("C", "2")
HAND = "SK S9 S4 HQ HQ H7 C6 C6 BJ".split()
LEADS = {
    "single": "S8",
    "pair": "H3 H3",
    "odd": "SJ SJ",
    "trump": "C3 C3",
    "tractor": "H4 H4 H5 H5",
    "void": "D5 D5",
}
SEATS = {0: "S", 1: "W", 2: "N", 3: "E"}


def _reason(message: str) -> str:
    for code, text in (("pair", "pairs"), ("tractor", "tractor"), ("all", "all your cards"), ("suit", "follow suit")):
        if text in message:
            return code
    raise ValueError(message)


def follow_case(lead: list[str]) -> dict[str, str]:
    suit = uniform_suit(lead, ORDER)
    top = decompose(lead, ORDER).top_level()
    out = {}
    for idx in itertools.combinations(range(len(HAND)), len(lead)):
        play = [HAND[i] for i in idx]
        try:
            validate_follow(play, HAND, lead, ORDER)
        except IllegalPlay as e:
            out[",".join(map(str, idx))] = _reason(str(e))
            continue
        out[",".join(map(str, idx))] = "win" if beats(play, lead, suit, top, ORDER)[0] else "ok"
    return out


def walkthrough() -> list[dict]:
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
    tricks = []
    while rnd.phase == "play":
        seat = rnd.turn
        before = rnd.last_trick
        rnd.play(seat, bots[seat].decide_play(rnd, seat))
        if rnd.last_trick is not before:
            tricks.append(rnd.last_trick)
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
    return {
        "hand": HAND,
        "follow": {k: {"lead": v.split(), "plays": follow_case(v.split())} for k, v in LEADS.items()},
        "walkthrough": walkthrough(),
    }


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else FIXTURE
    out.write_text(json.dumps(build(), separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{out}")


if __name__ == "__main__":
    main()
