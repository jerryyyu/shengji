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
from pathlib import Path

import pytest

from shengji.ai.belief_numpy import decision_inputs
from shengji.ai.refusal import RefusalLedger, observe_refusal, refusal_consistent
from shengji.engine.legal import validate_lead

from shengji.ai.history_legality import (first_throw_violation, first_violation, follow_events,
                                         history_legal, throw_events)
from shengji.engine.cards import make_deck
from shengji.engine.game import Game
from shengji.engine.round import Round, actual_play_after
from shengji.harvest.legal import enumerate_legal
from shengji.ladder import view as ladder_view
from shengji.ladder.actions import autoplay
from shengji.ladder.model_worker import rebuild
from shengji.ladder.view import (DEAL_CARDS, LadderSeat, Strikes, Unreconstructable, seat_view,
                                 view_to_round)
from shengji.rl.encode import CARD_INDEX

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


def _replay_deal(world: Round) -> None:
    """Deal the reconstructed deck through the engine, including the public calls."""
    if world.ordering is None:
        return
    replay = Round(world.trump_rank, None if world.first_round else world.banker, random.Random(0))
    replay.deck = list(world.deck)
    replay.kitty = replay.deck[DEAL_CARDS:]
    assert replay.kitty == world.kitty
    while replay.phase == "deal":
        replay.deal_next()
    for call in world.declarations:
        replay.declare(call["seat"], call["cards"])
    replay.finalize_declare()
    assert replay.trump_suit == world.trump_suit
    assert replay.banker is not None and replay.banker == world.banker
    if world.buried:
        replay.bury(replay.banker, world.buried)
    # Replaying just the forced cards would accept a world where the throw stood.
    refusal = observe_refusal(world)
    if world.notice and world.notice["kind"] == "failed_throw":
        assert refusal is not None
    for index, trick in enumerate([*world.history, world.trick]):
        if trick is None:
            continue
        for play in trick.plays:
            if refusal is not None and index == refusal.trick_index and play.seat == refusal.seat:
                replay.play(play.seat, list(refusal.attempted))
            else:
                replay.play(play.seat, list(play.cards))
    assert observe_refusal(replay) == refusal
    assert list(map(Counter, replay.hands)) == list(map(Counter, world.hands))


def test_buried_declaration_was_in_the_original_hand():
    table = _shown_pair_buried(12)
    for seat in range(4):
        _replay_deal(rebuild(seat_view(table, seat), 0))


def test_no_call_replays_the_public_trump_flip_before_and_after_bury():
    table = StubTable(Game(rng=random.Random(0)))
    rnd = table.game.start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.finalize_declare()
    for seat in range(4):
        _replay_deal(rebuild(seat_view(table, seat), 0))
    suit = rnd.trump_suit
    assert suit is not None
    rnd.bury(0, [c for c in rnd.hands[0] if not c.startswith(suit)][:8])
    for seat in range(4):
        _replay_deal(rebuild(seat_view(table, seat), 0))


def test_the_round_rebuilt_from_a_view_shows_that_view():
    rng = random.Random(17)
    rebuilt = 0
    for _label, table in _all_states():
        for you in range(4):
            view = seat_view(table, you)
            for _ in range(3):
                rnd = view_to_round(view, rng)
                assert _deck_of(rnd) == Counter(make_deck())
                assert rnd._deal_pos == view["round"]["deal"]["dealt"]
                _replay_deal(rnd)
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


# ------------------------------------------------------------ evidence
def _held_now(rnd: Round, world: Round, seat: int, banker_burial: bool) -> bool:
    """Is every card ``seat`` showed and has not played with it in ``world``
    (or, for the banker while its burial is hidden, in the burial)?"""
    shown = Counter()
    for d in rnd.declarations:
        if d["seat"] == seat:
            shown |= Counter(d["cards"])
    played = Counter(c for t in [*rnd.history, *([rnd.trick] if rnd.trick else [])]
                     for p in t.plays if p.seat == seat for c in p.cards)
    room = Counter(world.hands[seat]) + (Counter(world.buried) if banker_burial else Counter())
    return not (shown - played) - room


def _rebuilds_fit(rnd: Round, view: dict, world: Round) -> None:
    you = view["you"]
    if rnd.ordering is not None:
        assert history_legal(world, you, world.hands)
        assert first_throw_violation(throw_events(world), world.hands, world.ordering) is None
        for ev in follow_events(rnd, you):
            suit = rnd.ordering.eff_suit(ev.lead[0])
            if sum(rnd.ordering.eff_suit(c) == suit for c in ev.cards) < len(ev.lead):
                assert all(rnd.ordering.eff_suit(c) != suit for c in world.hands[ev.seat])
    for s in range(4):
        if s != you:
            burial = rnd.phase in ("play", "round_end") and s == rnd.banker
            assert _held_now(rnd, world, s, burial), s
    refusal = observe_refusal(rnd)
    if refusal is not None:
        assert refusal_consistent(rnd, rnd.hands, refusal)
        assert observe_refusal(world) == refusal
        assert refusal_consistent(world, world.hands, refusal)
    notice = rnd.notice
    if notice is not None and notice["seat"] != you:
        back = Counter(notice["attempted"]) - Counter(notice["forced"])
        true_back = back & Counter(rnd.hands[notice["seat"]])
        assert not true_back - Counter(world.hands[notice["seat"]])


def test_the_rebuilt_world_keeps_every_public_fact():
    """Shown cards stay with their seat, a seat that showed out of a suit
    holds none of it, and every earlier follow is legal from the hands the
    world gives; the true deal meets the same tests."""
    rng = random.Random(23)
    for _label, table in _all_states():
        rnd = table.game.round
        for you in range(4):
            view = seat_view(table, you)
            _rebuilds_fit(rnd, view, rnd)
            for _ in range(3):
                _rebuilds_fit(rnd, view, view_to_round(view, rng))


def _state(label: str) -> StubTable:
    return next(t for name, t in _all_states() if name == label)


def test_a_follow_on_record_binds_the_rebuilt_hands():
    table = _state("101/r1/play49")
    rnd = table.game.round
    world = view_to_round(seat_view(table, 0), random.Random(17))
    assert first_violation(follow_events(rnd, 0), rnd.hands, rnd.ordering) is None
    assert first_violation(follow_events(world, 0), world.hands, world.ordering) is None


def _lead_check(rnd: Round, hands: list[list[str]]) -> tuple[list[str], str | None]:
    """``validate_lead`` on the posted throw, from ``hands`` with the
    current trick's plays put back."""
    then = [list(h) for h in hands]
    for p in rnd.trick.plays:
        then[p.seat] += p.cards
    seat = rnd.notice["seat"]
    return validate_lead(list(rnd.notice["attempted"]), then[seat],
                         [then[s] for s in range(4) if s != seat], rnd.ordering)


def _past_throw_notice():
    table = _state("101/r1/play1")
    rnd = table.game.round
    seat = rnd.turn
    before = seat_view(table, seat)
    while rnd.notice is not None or rnd.turn != seat:
        rnd.play(rnd.turn, list(autoplay(rnd, rnd.turn, "play").cards))
        table.rev += 1
    return before, seat_view(table, seat), seat_view(table, (seat + 1) % 4)


def test_house_belief_keeps_seen_throw_when_hidden_cards_are_redrawn():
    before, view, neighbor = _past_throw_notice()
    seat = view["you"]
    ledger = RefusalLedger()
    first = rebuild(before, 3)
    refusal, = ledger.observe(first)
    later = rebuild(view, 12)
    assert first.deck != later.deck and later.notice is None
    assert type(later) is Round
    pins = decision_inputs(later, seat, ledger.observe(later))["K"]
    unseen = decision_inputs(later, seat, [])["K"]
    holder = (refusal.seat - seat) % 4 - 1
    for card in ("D8", "DK"):
        assert pins[CARD_INDEX[card], holder] == 1
        assert unseen[CARD_INDEX[card], holder] == 0
    assert ledger.refusals == [refusal]

    # Keep the identical history so on_record alone cannot mask a missing reset.
    for other in (dict(view, game_id="another"), dict(view, match={**view["match"], "round_no": 2}),
                  neighbor):
        assert copy.deepcopy(ledger).observe(rebuild(other, 12)) == []


def test_worker_scores_worlds_with_the_cards_returned_by_an_earlier_throw():
    from shengji.ladder.model_worker import _Bots
    from test_world_history_legal import served

    before, later, _ = _past_throw_notice()
    scored = []

    def build(policy, seed):
        bot = served(seed=seed, worlds=4, refusal_constraints=True, world_history_legal=True,
                     world_history_draw=True)
        bot.policy_name = policy
        score = bot.scores

        def capture(rnd, seat, actions, worlds):
            scored.append([set(hands[2]) for hands, _ in worlds])
            return score(rnd, seat, actions, worlds)

        bot.scores = capture
        return bot

    bots = _Bots(build, {"test": "test"})
    for seq, (view, seed) in enumerate([(before, 3), (later, 12), (dict(later, game_id="fresh"), 12)]):
        reply = bots.answer((seq, "test", view["game_id"], view["you"], "play", view, seed))
        assert reply[1] == "ok", reply
    # Only the cached seat saw the failed throw. The same later view alone cannot pin both cards.
    _, remembered, fresh = scored
    assert len(remembered) == len(fresh) == 4
    assert all({"D8", "DK"} <= hand for hand in remembered)
    assert any(not {"D8", "DK"} <= hand for hand in fresh)


def test_a_posted_failed_throw_still_fails_in_the_rebuilt_world():
    table = _state("101/r1/play49")
    rnd = table.game.round
    notice = rnd.notice
    assert notice is not None and notice["forced"] == ["HQ"]
    assert Counter(notice["attempted"]) == Counter(["HK", "HK", "HQ"])
    assert rnd.trick.plays[0].seat == notice["seat"]
    forced, message = _lead_check(rnd, rnd.hands)
    assert forced == ["HQ"] and message is not None
    view = seat_view(table, 0)
    for draw in [3, *range(40)]:
        world = view_to_round(view, random.Random(draw))
        _replay_deal(world)
        forced, message = _lead_check(world, world.hands)
        assert Counter(forced) == Counter(["HQ"]) and message is not None, draw


def test_a_failed_throw_leaves_its_returned_cards_with_the_thrower():
    table = _state("101/r1/play1")
    rnd = table.game.round
    notice = rnd.notice
    assert notice is not None
    back = Counter(notice["attempted"]) - Counter(notice["forced"])
    assert back
    for you in (s for s in range(4) if s != notice["seat"]):
        for draw in range(20):
            world = view_to_round(seat_view(table, you), random.Random(draw))
            assert not back - Counter(world.hands[notice["seat"]])


def _shown_pair_buried(tricks: int) -> StubTable:
    """Seat 0 declares a pair of 2s, wins the deal, buries that pair and
    six more cards, and the round is autoplayed for ``tricks`` tricks."""
    game = Game(rng=random.Random(0))
    table = StubTable(game)
    rnd = game.start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.declare(0, ["S2", "S2"])
    rnd.finalize_declare()
    assert rnd.banker == 0
    rest = [c for c in rnd.hands[0] if c != "S2"]
    rnd.bury(0, ["S2", "S2", *rest[:6]])
    while len(rnd.history) < tricks:
        seat = rnd.turn
        rnd.play(seat, list(autoplay(rnd, seat, "play").cards))
    if rnd.phase == "round_end":
        game.finish_round()
    return table


@pytest.mark.parametrize("tricks", [0, 12, 24, 25])
def test_a_shown_pair_the_banker_buried_rebuilds_for_an_opponent(tricks):
    table = _shown_pair_buried(tricks)
    rnd = table.game.round
    for you in (1, 2, 3):
        view = seat_view(table, you)
        for draw in range(20):
            world = view_to_round(view, random.Random(draw))
            assert _wire(seat_view(_twin(table, world), you)) == _wire(view)
            _rebuilds_fit(rnd, view, world)
            if tricks == 25:
                assert Counter(world.buried)["S2"] == 2


def _twin(table: StubTable, world: Round) -> StubTable:
    twin = copy.copy(table)
    twin.game = copy.copy(table.game)
    twin.game.round = world
    return twin


@pytest.mark.parametrize("you", [0, 1])
def test_worker_refuses_a_declared_pair_split_across_seats(you):
    table = StubTable(Game(rng=random.Random(0)))
    rnd = table.game.start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.declare(0, ["S2", "S2"])
    view = seat_view(table, you)
    hand = view["round"]["hand"]
    if you == 0:
        hand[hand.index("S2")] = rnd.hands[1][0]
    else:
        hand[0] = "S2"
    with pytest.raises(Unreconstructable):
        rebuild(view, 0)


def test_a_view_that_contradicts_itself_is_refused():
    table = _state("101/r1/play49")
    view = seat_view(table, 0)
    counts = view["round"]["hand_counts"]
    seat = 1
    unseen = Counter(make_deck()) - Counter(view["round"]["hand"]) - Counter(
        c for t in [*view["round"]["tricks"], view["round"]["trick"] or {"plays": []}]
        for p in t["plays"] for c in p["cards"])
    cards = list(unseen.elements())[: counts[seat] + 1]
    bad = copy.deepcopy(view)
    bad["round"]["declarations"].append({"seat": seat, "cards": cards, "strength": 1})
    with pytest.raises(Unreconstructable):
        view_to_round(bad, random.Random(0))


# ------------------------------------------------------------ the true deal
CAPTURED = Path(__file__).parent / "fixtures" / "ladder_unreconstructable_views.json"


def _restored(view: dict) -> Round:
    rv = view["round"]
    rnd = Round(rv["trump_rank"], rv["banker"], random.Random(0))
    ladder_view._restore_public(rnd, view)
    return rnd


def _breaks(view: dict, hands: list[list[str]], buried: list[str]) -> list[str]:
    """Every constraint ``view_to_round`` puts on a play-phase world that
    ``hands`` (with ``buried`` as the burial) breaks."""
    rnd = _restored(view)
    problem = ladder_view._problem(rnd, view)
    places, (shown, back) = problem.places, problem.held
    you = view["you"]
    burial = Counter(buried) if places.burial_of is not None else Counter()
    broken = []
    if sum((Counter(hands[s]) for s in range(4) if s != you), Counter()) + burial != problem.pool:
        broken.append("the unseen cards")
    eff = rnd.ordering.eff_suit
    for s in (s for s in range(4) if s != you):
        hand = Counter(hands[s])
        broken += [f"seat {s} holds {c}, void" for c in hand if eff(c) in places.voids[s]]
        broken += [f"seat {s} holds {c}, forbidden" for c in hand if c in places.forbidden[s]]
        broken += [f"seat {s} holds a pair {c}" for c, n in hand.items() if n > 1 and eff(c) in places.no_pair[s]]
        if back[s] - hand:
            broken.append(f"seat {s} lacks returned cards")
        if shown[s] - hand - (burial if s == places.burial_of else Counter()):
            broken.append(f"seat {s} lacks shown cards")
    if not ladder_view._history_fits(rnd, hands, events=problem.events, throws=problem.throws):
        broken.append("the history")
    return broken


def _every_play(seed: int, rounds: int) -> Iterator[StubTable]:
    """A table at every play decision of random-legal games, burials and
    declarations, late tricks included."""
    rng = random.Random(seed)
    table = StubTable(Game(rng=random.Random(seed + 1), start_level=rng.choice("25JA")))
    game = table.game
    while game.round_no < rounds and not game.game_over:
        rnd = game.start_round()
        while rnd.phase == "deal":
            seat, _idx, _code = rnd.deal_next()
            options = rnd.declare_options(seat)
            if options and rng.random() < 0.3:
                rnd.declare(seat, rng.choice(options))
        rnd.finalize_declare()
        assert rnd.banker is not None
        rnd.bury(rnd.banker, list(autoplay(rnd, rnd.banker, "bury").cards)
                 if rng.random() < 0.5 else rng.sample(rnd.hands[rnd.banker], 8))
        while rnd.phase == "play":
            yield table
            seat = rnd.turn
            rnd.play(seat, list(rng.choice(enumerate_legal(rnd, seat, cap=256).actions)))
            table.rev += 1
        game.finish_round()


def test_the_true_deal_meets_every_constraint_and_every_view_rebuilds():
    """At every play decision of many random games, the true deal breaks no
    constraint the rebuild draws under, for every seat's view, and the seat
    to play gets a world on its first seed."""
    rng = random.Random(41)
    views = 0
    for seed in range(8):
        for table in _every_play(500 + seed, rounds=2):
            rnd = table.game.round
            for you in range(4):
                view = seat_view(table, you)
                assert _breaks(view, rnd.hands, rnd.buried) == [], (seed, table.rev, you)
                views += 1
            view_to_round(seat_view(table, rnd.turn), random.Random(rng.getrandbits(32)))
    assert views > 4000


def _captured() -> list[dict]:
    return json.loads(CAPTURED.read_text())["views"]


@pytest.mark.parametrize("case", _captured(), ids=lambda c: c["label"])
def test_a_view_the_rejection_draw_missed_rebuilds_on_every_seed(case):
    """Late-play views on which every one of the old draw's 400 tries died
    (a throw that stood, a follow's pair obligation, a hidden burial with
    most suits shown out): the true deal fits them, and every seed now
    rebuilds a world that fits them too."""
    view = case["view"]
    assert _breaks(view, case["true_hands"], case["true_buried"]) == []
    for draw in range(30):
        world = view_to_round(view, random.Random(draw))
        _replay_deal(world)
        assert _breaks(view, world.hands, world.buried) == [], draw
