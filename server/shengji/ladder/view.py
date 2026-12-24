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
from ..engine.cards import Ordering, card_suit, make_deck
from ..engine.game import Game
from ..engine.round import HAND_SIZE, KITTY_SIZE, Round, Trick, TrickPlay
from ..ai.history_legality import (FollowEvent, accepted_throw_forbidden, draw_constraints, first_throw_violation,
                                   first_violation, follow_events, ThrowEvent, throw_events)
from ..engine.legal import pair_count
from ..ai.refusal import observe_refusal, refusal_consistent, throw_trick_index
from .actions import legal_block

SPEC_VERSION = "0.1"
DEAL_CARDS = 4 * HAND_SIZE
# the place index, after the four hands, for unseen cards outside every hand
REST = 4
# draws tried before a view is declared unreconstructable
MAX_DRAWS = 400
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


def _notice(rnd: Round, notice: dict[str, Any] | None) -> dict[str, Any] | None:
    """The engine's notice, a failed throw's with ``trick``: the index of
    the trick it led, so a rebuilt round can hold the world to it."""
    if notice is None or notice.get("kind") != "failed_throw":
        return notice
    return {**notice, "trick": throw_trick_index(rnd, notice["seat"], notice["forced"])}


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
        "notice": _notice(rnd, core["notice"]),
        "last_result": core["round_result"],
    }


def _decision(table: TableLike, rnd: Round, seat: int, *,
              options: list[list[str]]) -> dict[str, Any] | None:
    """The seat's pending decision. During the deal a seat is asked only
    when it holds a declaration. In the final window the table asks the
    seats in turn (``turn``), each whatever it holds, so the wait reveals
    nothing; a round with no turn set asks every seat that has not passed."""
    phase = rnd.phase
    final_turn = phase == "declare" and seat not in rnd.passed and rnd.turn in (None, seat)
    if (phase == "deal" and options) or final_turn:
        return {"type": "declare", "deadline_ms": table.deadline_ms(seat), "options": options}
    if phase == "bury" and rnd.banker == seat:
        return {"type": "bury", "deadline_ms": table.deadline_ms(seat), "bury_count": KITTY_SIZE}
    if phase == "play" and rnd.turn == seat:
        return {"type": "play", "deadline_ms": table.deadline_ms(seat),
                "legal": legal_block(rnd, seat)}
    return None


def seat_view(table: TableLike, seat: int, *, can_act: bool = True) -> dict[str, Any]:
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
        "decision": None if over or not can_act else _decision(table, rnd, seat, options=core["declare_options"]),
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
    _restore_notice(rnd, rv["notice"])
    result = rv["last_result"]
    if rnd.phase == "round_end" and result is not None:
        rnd.kitty_bonus = result["kitty_points"]
        rnd.last_trick_winner = rnd.last_trick.winner if rnd.last_trick else None


def _restore_notice(rnd: Round, notice: Mapping[str, Any] | None) -> None:
    """The notice in engine form, aged by the plays since its throw so the
    engine and ``refusal.observe_refusal`` place it where the view does."""
    rnd.notice = {k: v for k, v in notice.items() if k != "trick"} if notice is not None else None
    rnd._notice_seq = notice["id"] if notice is not None else 0
    rnd._notice_plays_left = Round.NOTICE_PLAYS if notice is not None else 0
    index = notice.get("trick") if notice is not None else None
    if index is not None:
        committed = 4 * len(rnd.history) + (len(rnd.trick.plays) if rnd.trick else 0)
        rnd._notice_plays_left = Round.NOTICE_PLAYS - (committed - 1 - 4 * index)


def _played_by(view: Mapping[str, Any]) -> list[Counter[str]]:
    rv = view["round"]
    played: list[Counter[str]] = [Counter() for _ in range(4)]
    tricks = [*rv["tricks"], *([rv["trick"]] if rv["trick"] is not None else [])]
    for t in tricks:
        for p in t["plays"]:
            played[p["seat"]].update(p["cards"])
    return played


def _held(view: Mapping[str, Any], played: list[Counter[str]]) -> tuple[list[Counter[str]], list[Counter[str]]]:
    """Cards public evidence places with each seat that it has not played
    since, as (shown in a declaration, handed back by a failed throw). A
    declared card may since have been buried by the banker; a card a throw
    handed back during play is in the thrower's hand."""
    rv = view["round"]
    shown: list[Counter[str]] = [Counter() for _ in range(4)]
    for d in rv["declarations"]:
        shown[d["seat"]] |= Counter(d["cards"])
    shown = [shown[s] - played[s] for s in range(4)]
    back: list[Counter[str]] = [Counter() for _ in range(4)]
    notice = rv["notice"]
    if notice is not None and notice.get("kind") == "failed_throw" and notice.get("trick") is not None:
        seat = notice["seat"]
        tricks = [*rv["tricks"], *([rv["trick"]] if rv["trick"] is not None else [])]
        after: Counter[str] = Counter()
        for t in tricks[notice["trick"] + 1:]:
            after.update(c for p in t["plays"] if p["seat"] == seat for c in p["cards"])
        back[seat] = Counter(notice["attempted"]) - Counter(notice["forced"]) - after
    return shown, back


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


class Unreconstructable(ValueError):
    """No world fitting the view was found: the view contradicts itself, or
    its constraints left no draw within the budget."""


@dataclass(frozen=True)
class _Places:
    """Where the unseen cards go: the other seats' hand sizes, the size of
    ``REST`` (the undealt deck, the final-window kitty or a burial the seat
    did not see) and which seat's shown cards may sit in that burial; and
    what each seat's hand cannot hold now: a suit it showed out of, a code
    the history excludes, a pair in a suit where a follow showed it held no
    more pairs."""
    you: int
    need: tuple[int, ...]
    rest: int
    burial_of: int | None
    voids: tuple[frozenset[str], ...]
    forbidden: tuple[frozenset[str], ...]
    no_pair: tuple[frozenset[str], ...]


def _voids(rnd: Round, events: list[FollowEvent]) -> tuple[frozenset[str], ...]:
    """Effective suits each seat has shown out of: a follow with fewer cards
    of the led suit than were led means the seat held no more of it."""
    out: list[set[str]] = [set() for _ in range(4)]
    ordering = rnd.ordering
    for ev in events:
        assert ordering is not None
        suit = ordering.eff_suit(ev.lead[0])
        if sum(ordering.eff_suit(c) == suit for c in ev.cards) < len(ev.lead):
            out[ev.seat].add(suit)
    return tuple(frozenset(v) for v in out)


def _no_pair(rnd: Round, events: list[FollowEvent]) -> tuple[frozenset[str], ...]:
    """Effective suits in which a seat can hold no pair now: a follow that
    showed fewer pairs of the led suit than were led means the seat held no
    more, and every pair it held went into that follow."""
    out: list[set[str]] = [set() for _ in range(4)]
    ordering = rnd.ordering
    assert ordering is not None
    for ev in events:
        led = pair_count(list(ev.lead)) if len(ev.lead) > 1 else 0
        suit = ordering.eff_suit(ev.lead[0])
        if led and pair_count([c for c in ev.cards if ordering.eff_suit(c) == suit]) < led:
            out[ev.seat].add(suit)
    return tuple(frozenset(v) for v in out)


def _forbidden(rnd: Round, you: int, pool: Counter[str], *,
               events: list[FollowEvent]) -> tuple[frozenset[str], ...]:
    """Codes a seat's hand cannot hold now, one card at a time: any that
    would have beaten a component of a throw that stood, and the twin of a
    card played after a follow that showed the seat held no more pairs."""
    out: list[set[str]] = [set() for _ in range(4)]
    for seat, codes in accepted_throw_forbidden(rnd, you, set(pool)).items():
        out[seat] |= codes
    for (seat, _suit), twins in draw_constraints(rnd, you, events).items():
        out[seat] |= set(twins)
    return tuple(frozenset(v) for v in out)


def _mask(spots: Sequence[int]) -> int:
    return sum(1 << p for p in spots)


# every set of places, as a bitmask over the four hands and ``REST``
_SUBSETS = range(1 << (REST + 1))
_SUPERSETS = tuple(tuple(t for t in _SUBSETS if m & ~t == 0) for m in _SUBSETS)
# Placing a card consumes slack only in sets containing its destination
# but not all its options. In every superset the reservation cancels it.
_CONSUMED = tuple(
    tuple(tuple(t for t in _SUBSETS if t >> p & 1 and m & ~t) for p in range(REST + 1))
    for m in _SUBSETS
)


def _slack(items: Sequence[tuple[str, tuple[int, ...]]], left: Sequence[int]) -> list[int] | None:
    """Per set of places T, its room minus the cards that may go nowhere
    else (Hall's condition): every card can still be placed exactly when no
    slack is negative. None when some already is."""
    room = [sum(left[p] for p in range(REST + 1) if t >> p & 1) for t in _SUBSETS]
    for _, spots in items:
        for t in _SUPERSETS[_mask(spots)]:
            room[t] -= 1
    return None if min(room) < 0 else room


def _items(pool: Counter[str], held: tuple[list[Counter[str]], list[Counter[str]]], places: _Places,
           *, ordering: Ordering | None) -> list[tuple[str, tuple[int, ...]]]:
    """Each unseen card with the places it may go: a returned card to its
    seat, a shown one to its seat (or the burial it may sit in), any other
    to every hand not void in its suit nor barred from it, and ``REST``."""
    free = Counter(pool)
    items: list[tuple[str, tuple[int, ...]]] = []
    shown, back = held
    for s in range(4):
        for code in back[s].elements():
            free[code] -= 1
            items.append((code, (s,)))
        for code in shown[s].elements():
            free[code] -= 1
            spots: tuple[int, ...] = (s,)
            if s == places.burial_of:
                # A declaration predates burial. A later void or forbidden twin
                # can leave the burial as the only place for the shown card.
                suit = ordering.eff_suit(code) if ordering is not None else None
                spots = (REST,) if suit in places.voids[s] or code in places.forbidden[s] else (s, REST)
            items.append((code, spots))
    others = [s for s in range(4) if s != places.you]
    for code in free.elements():
        suit = ordering.eff_suit(code) if ordering is not None else None
        items.append((code, (*(s for s in others
                               if suit not in places.voids[s] and code not in places.forbidden[s]), REST)))
    return items


def _draw_once(items: list[tuple[str, tuple[int, ...]]], slack: list[int], places: _Places,
               *, rnd: Round, rng: random.Random) -> list[list[str]] | None:
    """One random placement honouring every capacity, held card, void,
    forbidden code and pair ban; None at a dead end. The most constrained
    cards are placed first, each into an open place chosen in proportion to
    the room left there among the places that leave every card still to
    come somewhere to go, so capacities alone never end a draw. The history
    test still checks the result: these bans are the part of it a
    card-by-card deal can honour."""
    ordering = rnd.ordering
    left = [*places.need, places.rest]
    rng.shuffle(items)
    items.sort(key=lambda item: len(item[1]))
    out: list[list[str]] = [[] for _ in range(5)]
    for code, spots in items:
        suit = ordering.eff_suit(code) if ordering is not None else None
        consumed = _CONSUMED[_mask(spots)]
        open_spots = [p for p in spots if left[p] > 0
                      and not (p < REST and suit in places.no_pair[p] and code in out[p])
                      and all(slack[t] > 0 for t in consumed[p])]
        if not open_spots:
            return None
        spot = rng.choices(open_spots, weights=[left[p] for p in open_spots])[0]
        out[spot].append(code)
        left[spot] -= 1
        for t in consumed[spot]:
            slack[t] -= 1
    return out


def _places(rnd: Round, view: Mapping[str, Any], *, pool: Counter[str],
            events: list[FollowEvent]) -> _Places:
    rv = view["round"]
    you = view["you"]
    need = tuple(0 if s == you else rv["hand_counts"][s] for s in range(4))
    rest = sum(pool.values()) - sum(need)
    hidden_burial = rnd.phase == "play" and rv["buried"] is None
    burial_of = rnd.banker if hidden_burial else None
    if rnd.ordering is None:
        none = (frozenset[str](),) * 4
        return _Places(you=you, need=need, rest=rest, burial_of=burial_of, voids=none, forbidden=none, no_pair=none)
    return _Places(you=you, need=need, rest=rest, burial_of=burial_of, voids=_voids(rnd, events),
                   forbidden=_forbidden(rnd, you, pool, events=events), no_pair=_no_pair(rnd, events))


def _check_held(held: tuple[list[Counter[str]], list[Counter[str]]], pool: Counter[str],
                places: _Places) -> None:
    shown, back = held
    claimed = sum(shown, Counter()) + sum(back, Counter())
    if claimed - pool:
        raise Unreconstructable(f"cards placed by evidence are not unseen: {sorted((claimed - pool).elements())}")
    for s in range(4):
        room = places.need[s] + (places.rest if s == places.burial_of else 0)
        if sum(shown[s].values()) + sum(back[s].values()) > room or sum(back[s].values()) > places.need[s]:
            raise Unreconstructable(f"seat {s} must hold more shown cards than it has room for")


def _history_fits(rnd: Round, hands: list[list[str]], *, events: list[FollowEvent],
                  throws: list[ThrowEvent]) -> bool:
    """Every earlier follow is legal from these hands, no other hand could
    have beaten a throw that stood, and the posted failed throw fails, with
    the recorded forced cards, against the hands of its time."""
    if events and first_violation(events, hands, rnd.ordering) is not None:
        return False
    if throws and first_throw_violation(throws, hands, rnd.ordering) is not None:
        return False
    refusal = observe_refusal(rnd) if rnd.ordering is not None else None
    return refusal is None or refusal_consistent(rnd, hands, refusal)


@dataclass(frozen=True)
class _Problem:
    """What a world must satisfy: the unseen cards, the cards evidence
    places, where each card may go, and the history every world is tested
    against."""
    played: list[Counter[str]]
    pool: Counter[str]
    held: tuple[list[Counter[str]], list[Counter[str]]]
    places: _Places
    events: list[FollowEvent]
    throws: list[ThrowEvent]


def _problem(rnd: Round, view: Mapping[str, Any]) -> _Problem:
    """The constraints ``view`` puts on a world for the round ``rnd``
    restored from it; ``Unreconstructable`` when the evidence cannot fit."""
    rv = view["round"]
    you = view["you"]
    played = _played_by(view)
    buried = _known_buried(view)
    pool = Counter(make_deck()) - Counter(rv["hand"]) - sum(played, Counter()) - Counter(buried or [])
    shown, back = _held(view, played)
    # Only the banker can put a declared card in a visible burial.
    # Returned cards must still be in hand, even if also declared.
    if buried is not None and rnd.banker is not None:
        shown[rnd.banker] -= Counter(buried)
    if (shown[you] | back[you]) - Counter(rv["hand"]):
        raise Unreconstructable("public cards missing from the viewing seat")
    shown[you] = back[you] = Counter()
    shown = [shown[s] - back[s] for s in range(4)]
    held = (shown, back)
    events = follow_events(rnd, you) if rnd.ordering is not None else []
    places = _places(rnd, view, pool=pool, events=events)
    _check_held(held, pool, places)
    return _Problem(played=played, pool=pool, held=held, places=places, events=events,
                    throws=throw_events(rnd) if rnd.ordering is not None else [])


def _deal_hidden(rnd: Round, view: Mapping[str, Any], rng: random.Random) -> None:
    """Deal the unseen cards so that every public fact holds: hand sizes,
    shown cards still held, suits a seat has shown out of, every earlier
    follow legal and every throw that stood unbeatable."""
    rv = view["round"]
    you = view["you"]
    problem = _problem(rnd, view)
    places = problem.places
    items = _items(problem.pool, problem.held, places, ordering=rnd.ordering)
    slack = _slack(items, [*places.need, places.rest])
    if slack is None:
        raise Unreconstructable("unseen cards cannot fit the available places")
    for _ in range(MAX_DRAWS):
        # Every shuffle starts in the same card order with all reservations intact.
        out = _draw_once(items.copy(), slack.copy(), places, rnd=rnd, rng=rng)
        if out is None:
            continue
        hands = [list(rv["hand"]) if s == you else out[s] for s in range(4)]
        if not _history_fits(rnd, hands, events=problem.events, throws=problem.throws):
            continue
        rnd.hands = hands
        if _place_kitty(rnd, view, rest=out[REST], played=problem.played):
            return
    raise Unreconstructable(f"no world fits the view in {MAX_DRAWS} draws")


def _place_kitty(rnd: Round, view: Mapping[str, Any], *, rest: list[str],
                 played: list[Counter[str]]) -> bool:
    """Can the sampled hands come from a deal with these calls and trump?"""
    rv = view["round"]
    rnd._deal_pos = rv["deal"]["dealt"]
    if rnd.phase in ("deal", "declare"):
        rnd.deck = _round_robin(rnd.hands, rest)
        rnd.kitty = rnd.deck[DEAL_CARDS:]
        return True
    banker = rnd.banker
    assert banker is not None
    if rnd.phase != "bury":
        buried = _known_buried(view)
        rnd.buried = buried if buried is not None else rest
    dealt = [Counter(rnd.hands[s]) + played[s] for s in range(4)]
    dealt[banker].update(rnd.buried)
    # The banker may bury a declared card, but had to hold it before pickup.
    # Successive calls can show the same copy again.
    shown: Counter[str] = Counter()
    for call in rnd.declarations:
        if call["seat"] == banker:
            shown |= Counter(call["cards"])
    spare = dealt[banker] - shown
    if rv["kitty"] is not None:
        kitty = list(rv["kitty"])
    else:
        # Keep the burial as the stand-in where it fits, replacing only
        # cards needed in the original hand or for the public flip.
        keep = Counter(rnd.buried) & spare
        kitty = [*keep.elements(), *(spare - keep).elements()]
    if not rnd.declarations:
        # The public suit came from the first non-joker. Kitty order is hidden
        # even from the banker in the sorted view.
        flip = next((c for c in kitty if card_suit(c) == rnd.trump_suit), None)
        if flip is None or rnd.trump_suit is None:
            return False
        kitty.remove(flip)
        kitty.insert(0, flip)
    rnd.kitty = kitty[:KITTY_SIZE]
    if len(rnd.kitty) != KITTY_SIZE or not Counter(rnd.kitty) <= spare:
        return False
    dealt[banker] -= Counter(rnd.kitty)
    rnd.deck = _round_robin([list(c.elements()) for c in dealt], list(rnd.kitty))
    return True


def view_to_round(view: Mapping[str, Any], rng: random.Random) -> Round:
    """An engine round consistent with ``view``: the seat's own cards and
    every public fact as shown, every unseen card dealt at random (other
    hands, the kitty and undealt deck, a burial the seat did not see).

    Cards a seat showed (a declaration, a failed throw's returned cards) and
    has not played stay with it, or for the banker possibly in its burial;
    a seat that showed out of a suit gets none of it; every earlier follow
    stays legal, every throw that stood stays unbeatable, and the posted
    failed throw still fails with its recorded forced cards, from the hands
    the world gives. Draws are retried
    up to ``MAX_DRAWS`` times; ``Unreconstructable`` is raised when none
    fits."""
    rv = view["round"]
    rnd = Round(rv["trump_rank"], rv["banker"], rng)
    # Keep the exact Round type for search while identifying the same public
    # history across fresh draws of the unseen cards.
    vars(rnd)["refusal_round_key"] = (view["game_id"], view["match"]["round_no"], view["you"])
    _restore_public(rnd, view)
    _deal_hidden(rnd, view, rng)
    return rnd
