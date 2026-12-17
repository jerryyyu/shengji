"""The ladder seat view (``shengji.ladder.view``) and the round rebuilt from it.

The boundary test is the safety property the ladder rests on: at seeded
states in every phase, every card a seat cannot see (the other hands, the
undealt deck, the kitty before the banker takes it, a burial the seat did
not make) is re-dealt at random many times, and the seat's view must not
change by one byte. A view that read any hidden card would differ in some
re-deal. Each view is also checked never to name a card the seat cannot
see, and ``view_to_round`` is checked to rebuild a round whose view is the
one it was built from.
"""
from __future__ import annotations

import copy
import json
import random
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from shengji.engine.cards import make_deck
from shengji.engine.game import Game
from shengji.engine.round import Round, actual_play_after
from shengji.harvest.legal import enumerate_legal
from shengji.ladder.actions import autoplay
from shengji.ladder.view import DEAL_CARDS, LadderSeat, Strikes, seat_view, view_to_round

REDEALS = 200
DEAL_POINTS = frozenset({3, 22, 47, 71, 99})
SEATS = tuple(LadderSeat(bot_id=f"b_{s:012x}", name=f"bot{s}", house=s == 3) for s in range(4))
CODES = frozenset(make_deck())


@dataclass
class StubTable:
    game: Game
    game_id: str = "g_0123456789abcdef"
    rev: int = 0
    status: str = "active"
    engine: str = "0123abcd"
    seats: tuple[LadderSeat, ...] = SEATS
    struck: dict[int, Strikes] = field(default_factory=dict)

    def deadline_ms(self, seat: int) -> int | None:
        return 30_000 if seat % 2 == 0 else None

    def strikes(self, seat: int) -> Strikes:
        return self.struck.get(seat, Strikes())


def _states(seed: int, *, start: str = "2", games_to_win: int | None = None,
            rounds: int = 2) -> Iterator[tuple[str, StubTable]]:
    """Seeded tables played with random declarations, burials and legal
    plays, yielded at points in every phase. The table is live: a consumer
    must leave it as it found it."""
    rng = random.Random(seed)
    table = StubTable(Game(rng=random.Random(seed + 1), start_level=start,
                           games_to_win=games_to_win))
    game = table.game
    while game.round_no < rounds and not game.game_over:
        rnd = game.start_round()
        tag = f"{seed}/r{game.round_no}"
        while rnd.phase == "deal":
            seat, idx, _code = rnd.deal_next()
            table.rev += 1
            if idx in DEAL_POINTS:
                yield f"{tag}/deal{idx}", table
            options = rnd.declare_options(seat)
            if options and rng.random() < 0.3:
                rnd.declare(seat, rng.choice(options))
                yield f"{tag}/declared{idx}", table
        yield f"{tag}/window", table
        for seat in rng.sample(range(4), 2):
            rnd.pass_declare(seat)
        yield f"{tag}/passed", table
        rnd.finalize_declare()
        yield f"{tag}/bury", table
        assert rnd.banker is not None
        rnd.bury(rnd.banker, list(autoplay(rnd, rnd.banker, "bury").cards)
                 if rng.random() < 0.5 else rng.sample(rnd.hands[rnd.banker], 8))
        yield f"{tag}/buried", table
        yield from _play(tag, table, rng)


def _play(tag: str, table: StubTable, rng: random.Random) -> Iterator[tuple[str, StubTable]]:
    game, rnd = table.game, table.game.round
    assert rnd is not None
    plays = 0
    while rnd.phase == "play":
        seat = rnd.turn
        assert seat is not None
        legal = enumerate_legal(rnd, seat, cap=256)
        rnd.play(seat, list(rng.choice(legal.actions)))
        plays += 1
        table.rev += 1
        if rnd.phase == "round_end":
            game.finish_round()
            yield f"{tag}/end", table
        elif plays % 11 == 0 or (rnd.notice is not None and len(rnd.trick.plays) == 1):
            yield f"{tag}/play{plays}", table


def _all_states() -> Iterator[tuple[str, StubTable]]:
    yield from _states(101, rounds=2)
    yield from _states(202, start="J", rounds=2)
    yield from _states(303, start="A", games_to_win=1, rounds=30)


def _wire(view: dict) -> str:
    return json.dumps(view, sort_keys=True, separators=(",", ":"))


# ------------------------------------------------------------ re-dealing
def _round_robin(dealt: list[list[str]], tail: list[str]) -> list[str]:
    n = sum(len(h) for h in dealt)
    return [dealt[i % 4][i // 4] for i in range(n)] + tail


def _redeal(rnd: Round, you: int, rng: random.Random) -> None:
    """Deal every card ``you`` cannot see afresh, each place keeping its
    count: the other hands, the undealt deck (with the kitty in it), the
    kitty in the final window, and the burial while play goes on."""
    others = [s for s in range(4) if s != you]
    banker_burial = rnd.phase == "play" and rnd.banker != you
    pool = [c for s in others for c in rnd.hands[s]]
    if rnd.phase == "deal":
        pool += rnd.deck[sum(len(h) for h in rnd.hands):]
    elif rnd.phase == "declare":
        pool += rnd.kitty
    elif banker_burial:
        pool += rnd.buried
    rng.shuffle(pool)
    for s in others:
        n = len(rnd.hands[s])
        rnd.hands[s], pool = pool[:n], pool[n:]
    if rnd.phase == "deal":
        dealt = [list(h) for h in rnd.hands]
        rnd.deck = _round_robin(dealt, pool)
        rnd.kitty = rnd.deck[DEAL_CARDS:]
    elif rnd.phase == "declare":
        rnd.kitty = pool
    elif rnd.phase == "bury" and rnd.banker != you:
        assert rnd.banker is not None
        rnd.kitty = rnd.hands[rnd.banker][-8:]
    elif banker_burial:
        rnd.buried = pool


def _snapshot(rnd: Round) -> tuple:
    return ([list(h) for h in rnd.hands], list(rnd.deck), list(rnd.kitty), list(rnd.buried))


def _restore(rnd: Round, snap: tuple) -> None:
    hands, deck, kitty, buried = snap
    rnd.hands, rnd.deck, rnd.kitty, rnd.buried = hands, deck, kitty, buried


# ------------------------------------------------------------ visibility
def _codes_in(value: object) -> Iterator[str]:
    if isinstance(value, str):
        if value in CODES:
            yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            if k not in ("name", "bot_id", "game_id", "engine", "kind"):
                yield from _codes_in(v)
    elif isinstance(value, list):
        for v in value:
            yield from _codes_in(v)


def _visible(game: Game, you: int) -> set[str]:
    """Every card code ``you`` may know of: its own cards, every card
    played or shown, the kitty while it buries it, its burial, and the
    burial everyone sees at the round's end."""
    rnd = game.round
    assert rnd is not None
    seen = set(rnd.hands[you])
    for t in [*rnd.history, *([rnd.trick] if rnd.trick else [])]:
        for p in t.plays:
            seen.update(p.cards)
    for d in rnd.declarations:
        seen.update(d["cards"])
    if rnd.banker == you:
        seen.update(rnd.buried)
    if rnd.notice:
        seen.update(rnd.notice["attempted"])
    if game.result is not None:
        seen.update(game.result.kitty_cards)
    return seen


def _check_private_fields(view: dict, game: Game, you: int) -> None:
    rnd = game.round
    assert rnd is not None
    rv = view["round"]
    assert Counter(rv["hand"]) == Counter(rnd.hands[you])
    assert rv["hand_counts"] == [len(h) for h in rnd.hands]
    banker = rnd.banker == you
    assert (rv["kitty"] is not None) == (banker and rnd.phase == "bury")
    if rv["kitty"] is not None:
        assert Counter(rv["kitty"]) == Counter(rnd.kitty)
    assert (rv["buried"] is not None) == (banker and rnd.phase in ("play", "round_end"))
    decision = view["decision"]
    if decision and decision["type"] == "play":
        hand = Counter(rnd.hands[you])
        assert all(not Counter(a) - hand for a in decision["legal"]["actions"])
    leaked = set(_codes_in(view)) - _visible(game, you)
    assert not leaked, f"seat {you} sees {sorted(leaked)}"


def test_no_seat_view_reads_a_card_the_seat_cannot_see():
    rng = random.Random(9)
    states = 0
    phases: Counter[str] = Counter()
    for _label, table in _all_states():
        rnd = table.game.round
        assert rnd is not None
        states += 1
        for you in range(4):
            view = seat_view(table, you)
            phases[view["phase"]] += 1
            _check_private_fields(view, table.game, you)
            want = _wire(view)
            snap = _snapshot(rnd)
            for _ in range(REDEALS):
                _redeal(rnd, you, rng)
                assert _wire(seat_view(table, you)) == want
                _restore(rnd, snap)
    assert set(phases) == {"declare", "bury", "play", "round_end", "over"}
    assert states >= 60, states
    print(f"boundary: {states} states x 4 seats x {REDEALS} re-deals")


def test_the_redeal_moves_hidden_cards():
    """A re-deal that left every hidden card in place would prove nothing."""
    rng = random.Random(4)
    moved = Counter()
    for label, table in _states(101, rounds=1):
        rnd = table.game.round
        snap = _snapshot(rnd)
        _redeal(rnd, 0, rng)
        changed = _snapshot(rnd) != snap
        if any(label.endswith(p) for p in ("/deal22", "/window", "/bury", "/buried")):
            assert changed, label
        moved[changed] += 1
        _restore(rnd, snap)
    assert moved[True] > moved[False]


# ------------------------------------------------------------ rebuild
def _deck_of(rnd: Round) -> Counter[str]:
    """Every card the rebuilt round places, once each."""
    played = [c for t in [*rnd.history, *([rnd.trick] if rnd.trick else [])] for p in t.plays
              for c in p.cards]
    if rnd.phase == "deal":
        return Counter(rnd.deck)
    held = Counter(c for h in rnd.hands for c in h) + Counter(played)
    if rnd.phase == "declare":
        return held + Counter(rnd.kitty)
    return held + Counter(rnd.buried)


def _continue(rnd: Round, view: dict) -> None:
    """The rebuilt round plays on: the seat's decision is accepted."""
    decision = view["decision"]
    you = view["you"]
    if decision is None:
        return
    action = autoplay(rnd, you, decision["type"])
    if decision["type"] == "declare":
        if rnd.phase == "declare":
            rnd.pass_declare(you)
        return
    if decision["type"] == "bury":
        rnd.bury(you, list(action.cards))
        return
    prev = rnd.last_trick
    rnd.play(you, list(action.cards))
    assert actual_play_after(rnd, you, prev)


def test_the_round_rebuilt_from_a_view_shows_that_view():
    rng = random.Random(17)
    rebuilt = 0
    for _label, table in _all_states():
        for you in range(4):
            view = seat_view(table, you)
            for _ in range(3):
                rnd = view_to_round(view, rng)
                assert _deck_of(rnd) == Counter(make_deck())
                twin = copy.copy(table)
                twin.game = copy.copy(table.game)
                twin.game.round = rnd
                assert _wire(seat_view(twin, you)) == _wire(view)
                _continue(rnd, view)
                rebuilt += 1
    assert rebuilt > 700


def test_a_declared_card_stays_with_the_seat_that_showed_it():
    rng = random.Random(5)
    checked = 0
    for _label, table in _all_states():
        rnd0 = table.game.round
        if rnd0.phase not in ("deal", "declare") or not rnd0.declarations:
            continue
        for you in range(4):
            rnd = view_to_round(seat_view(table, you), rng)
            for d in rnd0.declarations:
                assert not Counter(d["cards"]) - Counter(rnd.hands[d["seat"]])
            checked += 1
    assert checked


# ------------------------------------------------------------ shape
TOP = {"spec", "game_id", "rev", "status", "engine", "you", "seats", "match", "phase",
       "round", "decision", "strikes"}
ROUND = {"trump_rank", "banker", "trump", "deal", "declarations", "passed", "turn", "hand",
         "hand_counts", "kitty", "buried", "trick", "tricks", "attacker_points", "notice",
         "last_result"}
DECISION = {"declare": {"type", "deadline_ms", "options"},
            "bury": {"type", "deadline_ms", "bury_count"},
            "play": {"type", "deadline_ms", "legal"}}
RESULT = {"attacker_points", "kitty_points", "kitty_cards", "winner_team", "level_change",
          "next_banker", "new_levels", "game_over", "games_won", "point_scored"}


def _is_codes(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(c, str) and c in CODES for c in value)


def _check_trick(t: dict) -> None:
    assert set(t) in ({"leader", "plays"}, {"leader", "plays", "winner", "points"})
    for p in t["plays"]:
        assert set(p) == {"seat", "cards", "shape"} and _is_codes(p["cards"])
        assert p["shape"] in ("single", "pair", "tractor", "throw")


def _check_round(rv: dict) -> None:
    assert set(rv) == ROUND
    assert set(rv["deal"]) == {"dealt", "final"} and 0 < rv["deal"]["dealt"] <= DEAL_CARDS
    assert rv["trump"] is None or set(rv["trump"]) == {"suit", "rank", "declarer"}
    assert rv["trump"] is None or rv["trump"]["suit"] in ("S", "H", "D", "C", "NT")
    for d in rv["declarations"]:
        assert set(d) == {"seat", "cards", "strength"} and d["strength"] in (1, 2, 3, 4)
    assert _is_codes(rv["hand"]) and len(rv["hand_counts"]) == 4
    assert rv["kitty"] is None or (_is_codes(rv["kitty"]) and len(rv["kitty"]) == 8)
    assert rv["buried"] is None or (_is_codes(rv["buried"]) and len(rv["buried"]) == 8)
    for t in [*rv["tricks"], *([rv["trick"]] if rv["trick"] else [])]:
        _check_trick(t)
    assert rv["last_result"] is None or set(rv["last_result"]) == RESULT


def _check_decision(decision: dict | None) -> None:
    if decision is None:
        return
    assert set(decision) == DECISION[decision["type"]]
    assert decision["deadline_ms"] is None or isinstance(decision["deadline_ms"], int)
    if decision["type"] == "declare":
        assert all(_is_codes(o) and len(o) in (1, 2) for o in decision["options"])
    elif decision["type"] == "bury":
        assert decision["bury_count"] == 8
    else:
        legal = decision["legal"]
        assert set(legal) == {"kind", "actions", "count", "complete"}
        assert legal["kind"] in ("lead", "follow") and legal["actions"]
        assert all(_is_codes(a) for a in legal["actions"]) and len(legal["actions"]) <= 256


def test_every_view_has_the_spec_shape():
    kinds: Counter[str | None] = Counter()
    for _label, table in _all_states():
        for you in range(4):
            view = seat_view(table, you)
            assert json.loads(json.dumps(view)) == view
            assert set(view) == TOP and view["spec"] == "0.1" and view["you"] == you
            assert [s["seat"] for s in view["seats"]] == [0, 1, 2, 3]
            assert all(set(s) == {"seat", "bot_id", "name", "team", "house"} for s in view["seats"])
            assert set(view["match"]) == {"round_no", "levels", "games_won"}
            assert set(view["strikes"]) == {"in_row", "match", "limit_in_row"}
            assert view["phase"] in ("declare", "bury", "play", "round_end", "over")
            _check_round(view["round"])
            _check_decision(view["decision"])
            kinds[view["decision"] and view["decision"]["type"]] += 1
    assert set(kinds) == {None, "declare", "bury", "play"}


def test_who_is_asked_to_decide():
    def deciders(table: StubTable) -> dict[int, str]:
        return {s: v["decision"]["type"] for s in range(4)
                if (v := seat_view(table, s))["decision"] is not None}

    checks: dict[str, Callable[[Round, dict[int, str]], bool]] = {
        "deal": lambda rnd, d: all(bool(rnd.declare_options(s)) == (s in d) for s in range(4)),
        "declare": lambda rnd, d: set(d) == set(range(4)) - rnd.passed,
        "bury": lambda rnd, d: d == {rnd.banker: "bury"},
        "play": lambda rnd, d: d == {rnd.turn: "play"},
        "round_end": lambda _rnd, d: d == {},
    }
    for label, table in _all_states():
        rnd = table.game.round
        assert checks[rnd.phase](rnd, deciders(table)), label
