"""What one ladder seat may see, and a round rebuilt from only that.

``seat_view`` is the JSON a bot receives: ``api.table_view.round_core`` with
plain engine codes, plus the ladder's public fields (the round's whole trick
history, every declaration shown, the deal's progress) and the seat's own
private ones (the kitty while it buries, what it buried, its decision and
strikes). Another seat's cards, the undealt deck and the kitty never enter it
except where the rules show them to everyone.

``view_to_round`` goes the other way: from a view alone it builds an engine
``Round`` in which every card the seat cannot see is dealt at random, with
the right count in each place. House bots and the SDK decide on that round,
so they see exactly what a remote bot sees.
"""
from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from ..api.table_view import round_core, trick_json
from ..engine.cards import Ordering, make_deck
from ..engine.game import Game
from ..engine.round import HAND_SIZE, KITTY_SIZE, Round, Trick, TrickPlay
from .actions import legal_block

SPEC_VERSION = "0.1"
DEAL_CARDS = 4 * HAND_SIZE
# engine phases as a bot sees them: the deal and its final window are both
# for declaring, told apart by ``deal.final``
PHASES = {"deal": "declare", "declare": "declare", "bury": "bury", "play": "play",
          "round_end": "round_end", "game_over": "over"}


@dataclass(frozen=True)
class LadderSeat:
    bot_id: str
    name: str
    house: bool


@dataclass(frozen=True)
class Strikes:
    in_row: int = 0
    match: int = 0
    limit_in_row: int = 3


class TableLike(Protocol):
    """The least a ladder table supplies for a view."""

    @property
    def game_id(self) -> str: ...

    @property
    def rev(self) -> int: ...

    @property
    def status(self) -> str: ...

    @property
    def engine(self) -> str: ...

    @property
    def game(self) -> Game: ...

    @property
    def seats(self) -> Sequence[LadderSeat]: ...

    def deadline_ms(self, seat: int) -> int | None:
        """Milliseconds left for the seat's decision; None when no clock runs."""
        ...

    def strikes(self, seat: int) -> Strikes: ...


def _dealt(rnd: Round) -> int:
    if rnd.phase == "deal":
        return sum(len(h) for h in rnd.hands)
    return DEAL_CARDS


def _sort_codes(rnd: Round, codes: list[str]) -> list[str]:
    """Own cards in display order: the order they were dealt or chosen in
    says nothing a bot needs."""
    ordering = rnd.ordering
    assert ordering is not None
    return sorted(codes, key=ordering.sort_key)


def _round_block(rnd: Round, seat: int, core: dict[str, Any]) -> dict[str, Any]:
    banker = rnd.banker == seat
    return {
        "trump_rank": rnd.trump_rank,
        "banker": core["banker"],
        "trump": core["trump"],
        "deal": {"dealt": _dealt(rnd), "final": rnd.phase == "declare"},
        "declarations": [{"seat": d["seat"], "cards": list(d["cards"]), "strength": d["strength"]}
                         for d in rnd.declarations],
        "passed": core["passed"],
        "turn": core["turn"],
        "hand": core["hand"],
        "hand_counts": [len(h) for h in rnd.hands],
        "kitty": _sort_codes(rnd, rnd.kitty) if banker and rnd.phase == "bury" else None,
        "buried": (_sort_codes(rnd, rnd.buried)
                   if banker and rnd.phase in ("play", "round_end") else None),
        "trick": core["trick"],
        "tricks": [trick_json(t, rnd.ordering) for t in rnd.history],
        "attacker_points": core["attacker_points"],
        "notice": core["notice"],
        "last_result": core["round_result"],
    }


def _decision(table: TableLike, rnd: Round, seat: int, *,
              options: list[list[str]]) -> dict[str, Any] | None:
    """The seat's pending decision. During the deal a seat is asked only
    when it holds a declaration; in the final window every seat that has
    not passed is asked, whatever it holds, so the wait reveals nothing."""
    phase = rnd.phase
    if (phase == "deal" and options) or (phase == "declare" and seat not in rnd.passed):
        return {"type": "declare", "deadline_ms": table.deadline_ms(seat), "options": options}
    if phase == "bury" and rnd.banker == seat:
        return {"type": "bury", "deadline_ms": table.deadline_ms(seat), "bury_count": KITTY_SIZE}
    if phase == "play" and rnd.turn == seat:
        return {"type": "play", "deadline_ms": table.deadline_ms(seat),
                "legal": legal_block(rnd, seat)}
    return None


def seat_view(table: TableLike, seat: int) -> dict[str, Any]:
    """The ladder view of ``seat``: spec section 2, in plain engine codes."""
    game = table.game
    rnd = game.round
    assert rnd is not None
    core = round_core(game, rnd, seat)
    over = game.game_over
    return {
        "spec": SPEC_VERSION,
        "game_id": table.game_id,
        "rev": table.rev,
        "status": table.status,
        "engine": table.engine,
        "you": seat,
        "seats": [{"seat": s, "bot_id": info.bot_id, "name": info.name, "team": s % 2,
                   "house": info.house} for s, info in enumerate(table.seats)],
        "match": {"round_no": game.round_no, "levels": core["levels"],
                  "games_won": core["games_won"]},
        "phase": PHASES[core["phase"]],
        "round": _round_block(rnd, seat, core),
        "decision": None if over else _decision(table, rnd, seat, options=core["declare_options"]),
        "strikes": asdict(table.strikes(seat)),
    }


# ------------------------------------------------------------ rebuild
def _trick(d: Mapping[str, Any]) -> Trick:
    return Trick(leader=d["leader"],
                 plays=[TrickPlay(p["seat"], list(p["cards"])) for p in d["plays"]],
                 winner=d.get("winner"), points=d.get("points", 0))


def _engine_phase(view: Mapping[str, Any]) -> str:
    phase = view["phase"]
    if phase == "declare":
        return "declare" if view["round"]["deal"]["final"] else "deal"
    return "round_end" if phase == "over" else phase


def _restore_public(rnd: Round, view: Mapping[str, Any]) -> None:
    rv = view["round"]
    rnd.phase = _engine_phase(view)
    rnd.first_round = view["match"]["round_no"] == 1
    rnd.declarations = [{"seat": d["seat"], "cards": list(d["cards"]), "strength": d["strength"]}
                        for d in rv["declarations"]]
    rnd.declaration = rnd.declarations[-1] if rnd.declarations else None
    rnd.passed = set(rv["passed"])
    rnd.turn = rv["turn"]
    trump = rv["trump"]
    if trump is not None:
        rnd.trump_is_nt = trump["suit"] == "NT"
        rnd.trump_suit = None if rnd.trump_is_nt else trump["suit"]
        rnd.ordering = Ordering(rnd.trump_suit, rnd.trump_rank)
    rnd.history = [_trick(t) for t in rv["tricks"]]
    rnd.last_trick = rnd.history[-1] if rnd.history else None
    rnd.trick = _trick(rv["trick"]) if rv["trick"] is not None else None
    rnd.attacker_points = rv["attacker_points"]
    rnd.message = None
    notice = rv["notice"]
    rnd.notice = dict(notice) if notice is not None else None
    rnd._notice_seq = notice["id"] if notice is not None else 0
    rnd._notice_plays_left = Round.NOTICE_PLAYS if notice is not None else 0
    result = rv["last_result"]
    if rnd.phase == "round_end" and result is not None:
        rnd.kitty_bonus = result["kitty_points"]
        rnd.last_trick_winner = rnd.last_trick.winner if rnd.last_trick else None


def _played_by(view: Mapping[str, Any]) -> list[Counter[str]]:
    rv = view["round"]
    played: list[Counter[str]] = [Counter() for _ in range(4)]
    tricks = [*rv["tricks"], *([rv["trick"]] if rv["trick"] is not None else [])]
    for t in tricks:
        for p in t["plays"]:
            played[p["seat"]].update(p["cards"])
    return played


def _shown(view: Mapping[str, Any], played: list[Counter[str]]) -> list[Counter[str]]:
    """Cards each seat showed in a declaration and has not played since:
    they are still in that seat's hand (or, for the banker, its burial)."""
    shown: list[Counter[str]] = [Counter() for _ in range(4)]
    for d in view["round"]["declarations"]:
        need = Counter(d["cards"])
        for code, n in need.items():
            shown[d["seat"]][code] = max(shown[d["seat"]][code], n)
    return [shown[s] - played[s] for s in range(4)]


def _known_buried(view: Mapping[str, Any]) -> list[str] | None:
    rv = view["round"]
    if rv["buried"] is not None:
        return list(rv["buried"])
    result = rv["last_result"]
    if view["phase"] in ("round_end", "over") and result is not None:
        return list(result["kitty_cards"])
    return None


def _round_robin(dealt: list[list[str]], tail: list[str]) -> list[str]:
    """A deck whose round-robin deal gives each seat ``dealt[seat]`` in
    order, followed by ``tail``."""
    n = sum(len(h) for h in dealt)
    return [dealt[i % 4][i // 4] for i in range(n)] + tail


def _deal_hidden(rnd: Round, view: Mapping[str, Any], rng: random.Random) -> None:
    rv = view["round"]
    you = view["you"]
    played = _played_by(view)
    buried = _known_buried(view)
    pool = Counter(make_deck()) - Counter(rv["hand"]) - sum(played, Counter()) - Counter(buried or [])
    shown = _shown(view, played)
    hands: list[list[str]] = [[] for _ in range(4)]
    hands[you] = list(rv["hand"])
    for s in range(4):
        if s != you:
            forced = shown[s] & pool
            hands[s] = list(forced.elements())
            pool -= forced
    rest = list(pool.elements())
    rng.shuffle(rest)
    for s in range(4):
        if s != you:
            take = rv["hand_counts"][s] - len(hands[s])
            hands[s] += rest[:take]
            del rest[:take]
    rnd.hands = hands
    _place_kitty(rnd, view, rest=rest, buried=buried, played=played)


def _place_kitty(rnd: Round, view: Mapping[str, Any], *, rest: list[str],
                 buried: list[str] | None, played: list[Counter[str]]) -> None:
    """Fill the kitty, burial and deck from what the hands left over."""
    rv = view["round"]
    phase = rnd.phase
    if phase == "deal":
        rnd.deck = _round_robin(rnd.hands, rest)
        rnd.kitty = rnd.deck[DEAL_CARDS:]
        rnd._deal_pos = rv["deal"]["dealt"]
        return
    if phase == "declare":
        rnd.kitty = rest
        rnd.deck = _round_robin(rnd.hands, rest)
        return
    banker = rnd.banker
    assert banker is not None
    if phase == "bury":
        # the banker's hand holds the kitty: its own view names it,
        # otherwise any eight of the banker's cards stand in for it
        rnd.kitty = list(rv["kitty"]) if rv["kitty"] is not None else rnd.hands[banker][-KITTY_SIZE:]
    else:
        rnd.buried = buried if buried is not None else rest
        rnd.kitty = list(rnd.buried)
    held = [Counter(rnd.hands[s]) + played[s] for s in range(4)]
    held[banker] = held[banker] + Counter(rnd.buried) - Counter(rnd.kitty)
    rnd.deck = _round_robin([list(c.elements()) for c in held], list(rnd.kitty))


def view_to_round(view: Mapping[str, Any], rng: random.Random) -> Round:
    """An engine round consistent with ``view``: the seat's own cards and
    every public fact as shown, every unseen card dealt at random (other
    hands, the kitty and undealt deck, a burial the seat did not see). A
    declared card not yet played stays with the seat that showed it."""
    rv = view["round"]
    rnd = Round(rv["trump_rank"], rv["banker"], rng)
    _restore_public(rnd, view)
    _deal_hidden(rnd, view, rng)
    return rnd
