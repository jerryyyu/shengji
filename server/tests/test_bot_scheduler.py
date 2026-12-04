"""Concurrency, pacing, and stale-commit contracts for production bot turns."""
from __future__ import annotations

import asyncio
import copy
import random
import threading
from types import SimpleNamespace

import pytest

from shengji.api import server as srv
from shengji.ai.heuristic import HeuristicBot
from shengji.ai.registry import make_bot
from shengji.engine.game import Game


def _room() -> SimpleNamespace:
    return SimpleNamespace(
        code="TEST",
        lock=asyncio.Lock(),
        seats=[SimpleNamespace(is_bot=True)],
        closing=False,
        round=SimpleNamespace(phase="play"),
        records=[],
        log_event=lambda kind, **data: None,
    )


def _snapshot(seat: int = 0) -> srv._BotTurnSnapshot:
    return srv._BotTurnSnapshot(
        game_token=SimpleNamespace(),
        round_token=SimpleNamespace(),
        round_copy=SimpleNamespace(),
        bot_copy=SimpleNamespace(policy_name="test-policy"),
        seat=seat,
        phase="play",
        mode="bot",
        owner_left_at=None,
        play_cursor=None,
    )


def _decision(snapshot: srv._BotTurnSnapshot) -> srv._BotTurnDecision:
    return srv._BotTurnDecision(snapshot=snapshot, cards=["SA"])


class _StatefulBot(HeuristicBot):
    policy_name = "stateful-scheduler-witness"

    def __init__(self):
        self.rng = random.Random(737_019)
        self.play_calls = 0

    def decide_play(self, rnd, seat):
        self.play_calls += 1
        self.rng.random()
        return super().decide_play(rnd, seat)


def _real_room(seed: int = 91) -> srv.Room:
    room = srv.Room(code="REAL")
    room.game = Game(random.Random(seed))
    rnd = room.game.start_round()
    helper = HeuristicBot()
    while rnd.phase != "play":
        if rnd.phase == "deal":
            rnd.deal_next()
        elif rnd.phase == "declare":
            rnd.finalize_declare()
        elif rnd.phase == "bury":
            rnd.bury(rnd.banker, helper.decide_bury(rnd, rnd.banker))
    room.seats = [srv.Seat(name=f"Bot {seat}", is_bot=True)
                  for seat in range(4)]
    room.bot = _StatefulBot()
    room.ids = [{index * 4 + seat: card
                 for index, card in enumerate(rnd.hands[seat])}
                for seat in range(4)]
    room._kitty_given = True
    room.log_event = lambda kind, **data: None
    return room


def _declare_room():
    room = srv.Room(code="DECL")
    room.game = Game(random.Random(91))
    rnd = room.game.start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    room.seats = [srv.Seat(name=f"Bot {seat}", is_bot=True) for seat in range(4)]
    room.records = []
    room.log_event = lambda kind, **data: room.records.append((kind, data))
    return room


def test_cheap_declare_gate_precedes_copy_and_model_admission(monkeypatch):
    class CheapBot(HeuristicBot):
        value_declare = True
        calls = 0

        def declare_gate(self, rnd, seat, final=False):
            return None, False

        def __deepcopy__(self, memo):
            pytest.fail("cheap declaration must not copy its bot")

        def decide_declare(self, rnd, seat, final=False):
            self.calls += 1
            return None

    async def forbidden_admission(*args):
        pytest.fail("cheap declaration must not wait for the shared permit")

    monkeypatch.setattr(srv, "run_model_search", forbidden_admission)
    room = _declare_room()
    room.bot = bot = CheapBot()
    assert asyncio.run(srv._bot_declares(room, [0], final=True))
    assert room.bot is bot and bot.calls == 1


@pytest.mark.parametrize("change", [None, "claim", "round", "declare", "hand", "bot"])
def test_declare_worker_is_off_loop_and_discards_stale_state(change):
    async def scenario():
        room = _declare_room()
        entered, release = threading.Event(), threading.Event()

        class SlowBot(HeuristicBot):
            value_declare = True
            calls = 0

            def decide_declare(self, rnd, seat, final=False):
                entered.set()
                assert release.wait(3)
                self.calls += 1
                self.last_declare_record = {"played": "PASS"}
                return None

        room.bot = original = SlowBot()
        task = asyncio.create_task(srv._bot_declares(room, [0], final=True))
        assert await asyncio.to_thread(entered.wait, 2)
        try:
            # Acquiring this while the CPU worker is blocked proves that neither
            # the event loop nor the room lock is occupied by declaration search.
            async with asyncio.timeout(1):
                async with room.lock:
                    if change == "claim":
                        room.seats[0].is_bot = False
                    elif change == "round":
                        room.game.start_round()
                    elif change == "declare":
                        for seat in range(4):
                            options = room.round.declare_options(seat)
                            if options:
                                room.round.declare(seat, options[0])
                                break
                        assert room.round.declaration is not None
                    elif change == "hand":
                        room.round.hands[0].reverse()
                    elif change == "bot":
                        room.bot = HeuristicBot()
        finally:
            release.set()
        await task
        assert original.calls == 0
        records = [data for kind, data in room.records if kind == "declare_decision"]
        assert len(records) == (1 if change is None else 0)
        if change is None:
            assert room.bot.calls == 1
        elif change != "bot":
            assert room.bot is original

    asyncio.run(scenario())


def test_declare_cancellation_drains_worker_without_commit():
    async def scenario():
        room = _declare_room()
        entered, release = threading.Event(), threading.Event()

        class SlowBot(HeuristicBot):
            value_declare = True

            def decide_declare(self, rnd, seat, final=False):
                entered.set()
                assert release.wait(3)
                return None

        room.bot = original = SlowBot()
        task = asyncio.create_task(srv._bot_declares(room, [0], final=True))
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert room.bot is original
        assert not any(kind == "declare_decision" for kind, _ in room.records)

    asyncio.run(scenario())


@pytest.mark.parametrize("budget", [None, 1e-12])
def test_real_value_declare_flows_through_server_and_logs_fallback(budget):
    from test_pv_value_declare import served

    room = _declare_room()
    room.bot = served(value_declare=True, value_declare_worlds=2, budget=budget)
    seat = next(s for s in range(4) if room.round.declare_options(s))
    direct = copy.deepcopy(room.bot)
    expected = direct.decide_declare(copy.deepcopy(room.round), seat, final=True)
    asyncio.run(srv._bot_declares(room, [seat], final=True))
    record = next(data["record"] for kind, data in room.records if kind == "declare_decision")
    assert record["fallback_reason"] == ("hard_budget" if budget else None)
    assert room.round.declaration == (None if not expected else {
        "seat": seat, "cards": expected,
        "strength": room.round._declaration_strength(expected),
    })


@pytest.mark.parametrize("value_declare", [False, True])
def test_run_deal_reaches_bury_with_declare_path(monkeypatch, value_declare):
    from test_pv_value_declare import served

    room = _declare_room()
    room.game.start_round()
    room.ids = [{}, {}, {}, {}]
    room.bot = (served(value_declare=True, value_declare_worlds=2)
                if value_declare else HeuristicBot())

    async def broadcast(_):
        pass

    async def forbidden(*args, **kwargs):
        pytest.fail("flag-off declaration used model admission")

    monkeypatch.setattr(srv, "broadcast", broadcast)
    monkeypatch.setattr(srv, "kick_bots", lambda _: None)
    monkeypatch.setattr(srv, "DEAL_DELAY", 0)
    if not value_declare:
        monkeypatch.setattr(srv, "run_model_search", forbidden)
    asyncio.run(srv.run_deal(room))
    assert room.round.phase == "bury"
    assert any(kind == "declare_decision" for kind, _ in room.records) == value_declare


def _paced_deal(monkeypatch, searches, *, during_search=None, human=None):
    """Run the real deal on a virtual clock; ``searches`` maps a dealt-card
    count to the seconds a gated bot declare search takes there;
    ``during_search`` runs inside each search, on the live round: when it returns true the search returns a
    declaration (the copy's first option). Returns each card frame's gap
    after the one before it (by dealt-card count), the pause before the
    final declare pass, each bot declare decision's (dealt count, declarer
    it saw), and the room."""
    clock = [0.0]

    def dealt(rnd):
        return sum(len(hand) for hand in rnd.hands)

    class SearchingBot(HeuristicBot):
        value_declare = True

        def declare_gate(self, rnd, seat, final=False):
            # the search starts when the gate admits it (the copy keeps this)
            self.admitted_at = clock[0]
            return None, not final and dealt(rnd) in searches

        def decide_declare(self, rnd, seat, final=False):
            if not final:
                decisions.append((dealt(rnd), rnd.declaration and rnd.declaration["seat"]))
                if during_search is not None and during_search(room.round):
                    return rnd.declare_options(seat)[0] if rnd.declare_options(seat) else None
                # it ends `searches[n]` after it started, however the deal's
                # own pause advanced the clock meanwhile
                end = self.admitted_at + searches.get(dealt(rnd), 0.0)
                clock[0] = max(clock[0], end)
            return None

    room = _declare_room()
    room.game.start_round()
    room.ids = [{}, {}, {}, {}]
    room.bot = SearchingBot()
    if human is not None:
        room.seats[human] = srv.Seat(name="Human", is_bot=False)
    decisions = []
    frames = []
    final_at = []
    real_sleep = asyncio.sleep
    real_declares = srv._bot_declares

    class Asyncio:
        def __getattr__(self, name):
            return getattr(asyncio, name)

        def get_event_loop(self):
            return SimpleNamespace(time=lambda: clock[0])

        async def sleep(self, seconds):
            clock[0] += seconds
            await real_sleep(0)

        async def to_thread(self, func, *args, **kwargs):
            # The virtual deal and simulated worker share one clock. Yield
            # for the worker to overlap the deal without depending on when
            # the OS schedules a real executor thread.
            await real_sleep(0)
            return func(*args, **kwargs)

    async def broadcast(r):
        if r.round.phase in ("deal", "declare"):
            frames.append((dealt(r.round), clock[0]))

    async def declares(r, seats, final=False):
        if final and not final_at:
            final_at.append(clock[0])
        return await real_declares(r, seats, final=final)

    monkeypatch.setattr(srv, "asyncio", Asyncio())
    monkeypatch.setattr(srv, "broadcast", broadcast)
    monkeypatch.setattr(srv, "_bot_declares", declares)
    monkeypatch.setattr(srv, "kick_bots", lambda _: None)
    asyncio.run(srv.run_deal(room))
    assert room.round.phase == "bury"
    # each card's own frame: a declaration in its gap may publish again
    deal = [frame for i, frame in enumerate(frames) if i == 0 or frame[0] != frames[i - 1][0]][:100]
    assert [n for n, _ in deal] == list(range(1, 101))
    gaps = {n: round(t - deal[i - 1][1], 6) for i, (n, t) in enumerate(deal) if i}
    return gaps, final_at[0] - deal[-1][1], decisions, room


def test_a_short_declare_search_runs_inside_the_card_gap(monkeypatch):
    """A search shorter than DEAL_DELAY leaves every published frame exactly
    DEAL_DELAY after the one before it: no stall, no bunched pair."""
    gaps, before_final, _, _ = _paced_deal(monkeypatch, {3: 0.1, 40: 0.15})
    assert set(gaps.values()) == {srv.DEAL_DELAY}
    # the last card keeps its full gap before the final declare pass
    assert before_final == pytest.approx(srv.DEAL_DELAY)


@pytest.mark.parametrize("async_declares", [False, True])
def test_a_slow_declare_search_delays_one_frame_and_the_pace_resumes(monkeypatch, async_declares):
    """Card 50 shows on time; with flag off its search overruns the gap so card 51
    shows as soon as the search ends; with ASYNC_DEAL_DECLARES on, card 51 stays at
    DEAL_DELAY without stalling."""
    monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", async_declares)
    gaps, _, _, _ = _paced_deal(monkeypatch, {50: 0.3})
    assert gaps[50] == pytest.approx(srv.DEAL_DELAY)
    expected_51 = srv.DEAL_DELAY if async_declares else 0.3
    assert gaps[51] == pytest.approx(expected_51)
    assert all(gap == pytest.approx(srv.DEAL_DELAY) for n, gap in gaps.items() if n != 51)


@pytest.mark.parametrize("async_declares", [False, True])
def test_a_human_declaration_during_a_bot_search_is_ordered_first(monkeypatch, async_declares):
    """The card shows, then the bots search it. A human declaration made while
    a bot searches lands first: the bot's now stale declaration is dropped,
    and its next decision sees the human's."""
    monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", async_declares)

    class Every(dict):
        def __contains__(self, n):
            return True

        def get(self, n, default=None):
            return 0.05

    declared_at = []

    def during_search(live):
        if not declared_at and live.declaration is None and live.declare_options(0):
            live.declare(0, live.declare_options(0)[0])
            declared_at.append(sum(len(hand) for hand in live.hands))
            return True
        return False

    gaps, _, decisions, room = _paced_deal(monkeypatch, Every(), during_search=during_search, human=0)
    assert declared_at
    assert [d for k, d in room.records if k == "declare" and d.get("bot")] == []
    assert room.round.declaration["seat"] == 0
    later = [seen for n, seen in decisions if n > declared_at[0]]
    assert later and all(seen == 0 for seen in later)
    assert set(gaps.values()) == {srv.DEAL_DELAY}


def _blocking_deal_room(at_card, legal=False):
    """A deal whose bot search on card ``at_card`` blocks until released and
    then returns a declaration; returns (room, entered, release, frames,
    decided), ``decided`` holding the round of every declare decision.

    With ``legal`` the card ``at_card`` is a trump-rank card and the search
    returns that seat's real option, so only the lifecycle guards, not
    ``IllegalPlay``, can keep the declaration from committing."""
    entered, release = threading.Event(), threading.Event()
    decided = []

    def dealt(rnd):
        return sum(len(hand) for hand in rnd.hands)

    class BlockingBot(HeuristicBot):
        value_declare = True

        def declare_gate(self, rnd, seat, final=False):
            return None, not final and dealt(rnd) == at_card

        def decide_declare(self, rnd, seat, final=False):
            decided.append(room.round)
            if not final and dealt(rnd) == at_card:
                options = rnd.declare_options(seat) if legal else None
                entered.set()
                assert release.wait(5)
                return list(options[0]) if legal else ["C2"]
            return None

    room = _declare_room()
    rnd = room.game.start_round()
    if legal:
        code = f"H{rnd.trump_rank}"
        j = next(i for i, c in enumerate(rnd.deck) if c == code)
        rnd.deck[at_card - 1], rnd.deck[j] = rnd.deck[j], rnd.deck[at_card - 1]
    room.ids = [{}, {}, {}, {}]
    room.bot = BlockingBot()
    frames = []
    return room, entered, release, frames, decided


def _patch_deal(monkeypatch, frames):
    async def broadcast(r):
        frames.append((r.round, sum(len(hand) for hand in r.round.hands)))

    monkeypatch.setattr(srv, "broadcast", broadcast)
    monkeypatch.setattr(srv, "kick_bots", lambda _: None)
    monkeypatch.setattr(srv, "DEAL_DELAY", 0.001)


def test_cancelling_the_deal_during_a_bot_search_stops_it(monkeypatch):
    """Cancelled while a bot searches a card whose seat has just changed
    hands, the deal stops at once: no further frame, no declaration."""
    room, entered, release, frames, _ = _blocking_deal_room(2)
    _patch_deal(monkeypatch, frames)

    async def scenario():
        task = asyncio.create_task(srv.run_deal(room))
        assert await asyncio.to_thread(entered.wait, 5)
        async with room.lock:
            for s in range(4):
                room.seats[s] = srv.Seat(name=f"Bot {s}", is_bot=True)
        await asyncio.sleep(0.05)
        shown = len(frames)
        task.cancel()
        asyncio.get_running_loop().call_later(0.05, release.set)
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.05)
        assert len(frames) == shown        # no card after the cancellation
        assert room.round.declaration is None

    asyncio.run(scenario())


def test_a_replaced_round_sees_nothing_of_the_old_deal(monkeypatch):
    """A round replaced while the old deal's bot searches gets no decision,
    declaration, card or frame from the old deal."""
    room, entered, release, frames, decided = _blocking_deal_room(2)
    _patch_deal(monkeypatch, frames)

    async def scenario():
        task = asyncio.create_task(srv.run_deal(room))
        assert await asyncio.to_thread(entered.wait, 5)
        await asyncio.sleep(0.05)
        old = room.round
        async with room.lock:
            replacement = room.game.start_round()
            room.ids = [{}, {}, {}, {}]
        assert room.round is replacement and replacement is not old
        records = len(room.records)
        release.set()
        await task
        await asyncio.sleep(0.05)
        # the old deal neither dealt, declared nor published in the new round
        assert sum(len(hand) for hand in replacement.hands) == 0
        assert replacement.declaration is None
        assert [k for k, _ in room.records[records:] if k in ("declare", "declare_decision")] == []
        assert all(rnd is old for rnd, _ in frames)
        assert all(rnd is old for rnd in decided)

    asyncio.run(scenario())


def _seated_deal(monkeypatch, bot, arrange=None):
    """Run the real deal with a connected human at seat 0 and ``bot`` in the
    other seats; returns the state frames sent to the human, and every time
    a new card was about to be dealt while the human's last frame did not
    show the live declaration and the human's real declare options."""
    room = _declare_room()
    rnd = room.game.start_round()
    if arrange is not None:
        arrange(rnd)
    room.index_round()
    room.seats[0] = srv.Seat(name="Human", is_bot=False)
    room.seats[0].connected = True
    room.bot = bot
    sent = []
    stale = []

    def enqueue(seat, payload):
        if seat is room.seats[0] and payload.get("type") == "state":
            sent.append(payload)

    def shown_matches_live():
        if not sent:
            return True
        last, live = sent[-1], rnd.declaration
        decl = last["current_declaration"]
        options = [room.ids_for_codes(0, option) for option in rnd.declare_options(0)]
        return ((decl is None) == (live is None)
                and (live is None or (decl["seat"], len(decl["cards"])) == (live["seat"], len(live["cards"])))
                and sorted(map(sorted, last["declare_options"])) == sorted(map(sorted, options)))

    real_deal_next = rnd.deal_next

    def deal_next():
        if not shown_matches_live():
            stale.append(sum(len(hand) for hand in rnd.hands))
        return real_deal_next()

    rnd.deal_next = deal_next
    monkeypatch.setattr(srv, "enqueue", enqueue)
    monkeypatch.setattr(srv, "_send_table_frame", lambda *a: None)
    monkeypatch.setattr(srv, "kick_bots", lambda _: None)
    monkeypatch.setattr(srv, "DEAL_DELAY", 0.0)
    monkeypatch.setattr(srv, "DECLARE_GRACE", 0.01)
    monkeypatch.setattr(srv, "DECLARE_EXTEND", 0.01)
    asyncio.run(srv.run_deal(room))
    assert room.round.phase == "bury"
    return sent, stale


def _declarations_shown(sent):
    seen = []
    for frame in sent:
        decl = frame["current_declaration"]
        key = None if decl is None else (decl["seat"], tuple(sorted(decl["cards"])))
        if not seen or seen[-1] != key:
            seen.append(key)
    return [key for key in seen if key is not None]


@pytest.mark.parametrize("async_declares", [False, True])
@pytest.mark.parametrize("gated", [False, True])
def test_a_bot_declaration_reaches_the_seated_player_before_the_next_card(monkeypatch, gated, async_declares):
    """The human's last frame always shows the live declaration and its real
    options before the deal moves on, so an advertised option is valid."""
    monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", async_declares)

    class DeclaringBot(HeuristicBot):
        value_declare = gated

        def declare_gate(self, rnd, seat, final=False):
            return None, True

        def decide_declare(self, rnd, seat, final=False):
            options = rnd.declare_options(seat)
            return options[0] if options and not final and rnd.declaration is None else None

    sent, stale = _seated_deal(monkeypatch, DeclaringBot())
    assert _declarations_shown(sent), "the bot declared"
    assert stale == []


def test_a_final_pass_overcall_follows_the_last_card_declaration_to_the_player(monkeypatch):
    """Seat 3 declares a single on the last card; seat 1 overcalls with a
    pair in the final pass. The human receives both, in order."""
    def arrange(rnd):
        rank = rnd.trump_rank
        deck = rnd.deck
        twos = [i for i, c in enumerate(deck) if c[1:] == rank and c[0] in "SHDC"]
        # no stray trump-rank single lets anyone else's options change
        filler = [i for i, c in enumerate(deck) if c[1:] != rank and c not in ("BJ", "LJ")]
        for i in twos:
            j = filler.pop()
            deck[i], deck[j] = deck[j], deck[i]
        for pos, code in ((99, f"D{rank}"), (1, f"S{rank}"), (5, f"S{rank}")):
            j = next(i for i, c in enumerate(deck) if c == code and i not in (1, 5, 99))
            deck[pos], deck[j] = deck[j], deck[pos]

    class ScriptedBot(HeuristicBot):
        def decide_declare(self, rnd, seat, final=False):
            rank = rnd.trump_rank
            dealt = sum(len(hand) for hand in rnd.hands)
            if seat == 3 and not final and dealt == 100:
                return [f"D{rank}"]
            if seat == 1 and final and rnd.declaration and rnd.declaration["seat"] == 3:
                return [f"S{rank}", f"S{rank}"]
            return None

    sent, _ = _seated_deal(monkeypatch, ScriptedBot(), arrange)
    shown = _declarations_shown(sent)
    assert [(seat, len(cards)) for seat, cards in shown] == [(3, 1), (1, 2)]


def test_run_deal_retries_stale_final_response_before_finalizing(monkeypatch):
    room = _declare_room()
    calls = []

    async def declares(r, seats, final=False):
        assert r.round.phase == "declare"
        assert final
        calls.append(1)
        return len(calls) > 1

    async def broadcast(_):
        pass

    monkeypatch.setattr(srv, "_bot_declares", declares)
    monkeypatch.setattr(srv, "broadcast", broadcast)
    monkeypatch.setattr(srv, "kick_bots", lambda _: None)
    asyncio.run(srv.run_deal(room))
    assert len(calls) == 2
    assert room.round.phase == "bury"


def test_declare_response_search_does_not_consume_new_human_grace(monkeypatch):
    room = _declare_room()
    room.seats[3].is_bot = False
    room.seats[3].connected = True
    clock = [0.0]
    calls = []

    async def declares(r, seats, final=False):
        calls.append(1)
        if len(calls) == 2:
            clock[0] += 100  # old deadline expires while search runs
            r.round.declaration = dict(r.round.declaration)
        return True

    async def sleep(_):
        if len(calls) == 1:
            seat = next(s for s in range(4) if room.round.declare_options(s))
            room.round.declare(seat, room.round.declare_options(seat)[0])
        else:
            # The server must yield a human response opportunity rather than
            # finalize against the deadline that expired inside search.
            assert room.round.phase == "declare"
            room.round.passed.add(3)
        clock[0] += 0.25

    async def broadcast(_):
        pass

    monkeypatch.setattr(srv, "_bot_declares", declares)
    monkeypatch.setattr(srv.asyncio, "get_event_loop", lambda: SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(srv.asyncio, "sleep", sleep)
    monkeypatch.setattr(srv, "broadcast", broadcast)
    monkeypatch.setattr(srv, "kick_bots", lambda _: None)
    asyncio.run(srv.run_deal(room))
    assert len(calls) == 3
    assert room.round.phase == "bury"


def _prepare_real(room: srv.Room, *, mode: str = "bot") \
        -> srv._PreparedBotTurn:
    seat = room.round.turn
    snapshot = srv._snapshot_bot_turn(room, seat, mode)
    assert snapshot is not None
    decision = srv._compute_bot_turn(snapshot)
    return srv._PreparedBotTurn(
        decision=decision,
        compute_seconds=0.1,
        pacing_seconds=0.6,
        turn_seconds=0.7,
    )


@pytest.mark.parametrize(
    ("policy_name", "bot_seed"),
    (("mc", 1), ("mc-s0-report-lcb", 3)),
)
def test_speculative_decision_matches_direct_path(policy_name, bot_seed):
    """Snapshot isolation must not change the policy's chosen action.

    Both named seeds are mutation witnesses: advancing only the snapshot RNG by
    one draw changes the selected play.  The test therefore fails if snapshot,
    compute, or future isolation code silently perturbs production RNG state.
    """
    room = _real_room()
    room.bot = make_bot(policy_name, seed=bot_seed)
    seat = room.round.turn
    direct_bot = copy.deepcopy(room.bot)
    direct_cards = list(
        direct_bot.decide_play(copy.deepcopy(room.round), seat))

    snapshot = srv._snapshot_bot_turn(room, seat, "bot")
    assert snapshot is not None
    speculative_cards = srv._compute_bot_turn(snapshot).cards

    assert speculative_cards == direct_cards

    perturbed = srv._snapshot_bot_turn(room, seat, "bot")
    assert perturbed is not None
    perturbed.bot_copy.rng.random()
    assert srv._compute_bot_turn(perturbed).cards != direct_cards


def test_bot_search_is_offloaded_and_event_loop_runs(monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def blocking_search(snapshot):
        started.set()
        assert release.wait(timeout=2)
        return _decision(snapshot)

    monkeypatch.setattr(srv, "_compute_bot_turn", blocking_search)

    async def scenario():
        task = asyncio.create_task(
            srv._compute_bot_turn_off_loop(_snapshot()))
        while not started.is_set():
            await asyncio.sleep(0)

        # This coroutine running while the worker is blocked is the invariant;
        # no host-speed wall-clock threshold is involved.
        event_loop_progressed = False

        async def probe():
            nonlocal event_loop_progressed
            event_loop_progressed = True

        await probe()
        assert event_loop_progressed
        assert not task.done()
        release.set()
        assert (await task).cards == ["SA"]

    asyncio.run(scenario())


def test_cancelled_search_waits_for_bounded_worker(monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def blocking_search(snapshot):
        started.set()
        assert release.wait(timeout=2)
        return _decision(snapshot)

    monkeypatch.setattr(srv, "_compute_bot_turn", blocking_search)

    async def scenario():
        task = asyncio.create_task(
            srv._compute_bot_turn_off_loop(_snapshot()))
        while not started.is_set():
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done(), "cancellation orphaned a CPU search"
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def test_compute_and_pacing_overlap_by_accounting(monkeypatch):
    clock = {"value": 100.0}
    slept = []
    snapshot = _snapshot()

    async def compute(_snapshot_):
        assert _snapshot_ is snapshot
        clock["value"] += 0.08
        return _decision(snapshot)

    async def sleep(seconds):
        slept.append(seconds)
        clock["value"] += seconds

    monkeypatch.setattr(srv, "_snapshot_bot_turn", lambda *_args: snapshot)
    monkeypatch.setattr(srv, "_compute_bot_turn_off_loop", compute)
    monkeypatch.setattr(srv.time, "perf_counter", lambda: clock["value"])
    monkeypatch.setattr(srv.asyncio, "sleep", sleep)

    prepared = asyncio.run(srv._paced_bot_step(
        _room(), 0, turn_started=100.0, minimum_turn_seconds=0.12))

    assert prepared is not None
    assert prepared.compute_seconds == pytest.approx(0.08)
    assert prepared.pacing_seconds == pytest.approx(0.04)
    assert prepared.turn_seconds == pytest.approx(0.12)
    assert slept == pytest.approx([0.04])


def test_slow_compute_adds_no_unconditional_delay(monkeypatch):
    clock = {"value": 200.0}
    slept = []
    snapshot = _snapshot()

    async def compute(_snapshot_):
        clock["value"] += 0.08
        return _decision(_snapshot_)

    async def sleep(seconds):
        slept.append(seconds)
        clock["value"] += seconds

    monkeypatch.setattr(srv, "_snapshot_bot_turn", lambda *_args: snapshot)
    monkeypatch.setattr(srv, "_compute_bot_turn_off_loop", compute)
    monkeypatch.setattr(srv.time, "perf_counter", lambda: clock["value"])
    monkeypatch.setattr(srv.asyncio, "sleep", sleep)

    prepared = asyncio.run(srv._paced_bot_step(
        _room(), 0, turn_started=200.0, minimum_turn_seconds=0.04))

    assert prepared is not None
    assert prepared.compute_seconds == pytest.approx(0.08)
    assert prepared.pacing_seconds == 0.0
    assert prepared.turn_seconds == pytest.approx(0.08)
    assert slept == []


def test_two_rooms_search_concurrently_without_timing_threshold(monkeypatch):
    both_workers = threading.Barrier(2)

    def rendezvous(snapshot):
        both_workers.wait(timeout=2)
        return _decision(snapshot)

    monkeypatch.setattr(srv, "_compute_bot_turn", rendezvous)

    async def scenario():
        return await asyncio.gather(
            srv._compute_bot_turn_off_loop(_snapshot(0)),
            srv._compute_bot_turn_off_loop(_snapshot(1)),
        )

    results = asyncio.run(scenario())
    assert [result.snapshot.seat for result in results] == [0, 1]


def test_timing_record_names_isolation_and_stale_discard():
    room = _room()
    records = []
    room.log_event = lambda kind, **data: records.append((kind, data))
    prepared = srv._PreparedBotTurn(
        decision=_decision(_snapshot()),
        compute_seconds=0.2,
        pacing_seconds=0.5,
        turn_seconds=0.7,
    )

    srv._log_bot_timing(room, prepared, acted=False)

    kind, record = records[-1]
    assert kind == "bot_timing"
    assert record["event_loop_offloaded"] is True
    assert record["snapshot_isolated"] is True
    assert record["acted"] is False
    assert record["stale_discarded"] is True


def test_unchanged_snapshot_commits_cloned_bot_and_action():
    room = _real_room()
    live_bot = room.bot
    live_rng = live_bot.rng.getstate()
    seat = room.round.turn
    before = len(room.round.hands[seat])
    prepared = _prepare_real(room)

    assert live_bot.play_calls == 0
    assert live_bot.rng.getstate() == live_rng
    assert srv._commit_bot_turn(room, prepared) is True
    assert room.bot is prepared.decision.snapshot.bot_copy
    assert room.bot is not live_bot
    assert room.bot.play_calls == 1
    assert len(room.round.hands[seat]) < before


@pytest.mark.parametrize('same_prepared', [True, False])
def test_winning_fourth_follow_cannot_commit_again_as_next_lead(same_prepared):
    import pickle
    from shengji.engine.round import Trick

    room = _real_room()
    rnd = room.round
    rnd.hands = [['S3', 'C3'], ['S4', 'C4'], ['S5', 'C5'], ['SA', 'SA']]
    rnd.turn = 0
    rnd.trick = Trick(leader=0)
    room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
    for seat, card in enumerate(('S3', 'S4', 'S5')):
        rnd.play(seat, [card])
    prepared = _prepare_real(room)
    stale = prepared if same_prepared else _prepare_real(room)
    assert prepared.decision.cards == ['SA']
    assert srv._commit_bot_turn(room, prepared)
    assert rnd.turn == 3 and not rnd.trick.plays and rnd.hands[3] == ['SA']
    after = pickle.dumps(rnd)
    bot = room.bot
    rng = bot.rng.getstate()
    assert srv._commit_bot_turn(room, stale) is False
    assert pickle.dumps(rnd) == after
    assert room.bot is bot and bot.rng.getstate() == rng
    fresh = _prepare_real(room)
    assert fresh.decision.snapshot.play_cursor != prepared.decision.snapshot.play_cursor
    assert srv._commit_bot_turn(room, fresh)
    assert room.bot.play_calls == 2 and rnd.hands[3] == []


def test_claimed_bot_seat_discards_action_rng_and_counters():
    room = _real_room()
    seat = room.round.turn
    live_bot = room.bot
    live_rng = live_bot.rng.getstate()
    hand = list(room.round.hands[seat])
    prepared = _prepare_real(room)

    room.seats[seat].is_bot = False
    room.seats[seat].connected = True

    assert srv._commit_bot_turn(room, prepared) is False
    assert room.bot is live_bot
    assert live_bot.play_calls == 0
    assert live_bot.rng.getstate() == live_rng
    assert room.round.turn == seat
    assert room.round.hands[seat] == hand


def test_reconnected_takeover_discards_speculative_action(monkeypatch):
    room = _real_room()
    seat = room.round.turn
    owner = room.seats[seat]
    owner.is_bot = False
    owner.connected = False
    owner.left_at = 100.0
    monkeypatch.setattr(srv, "now", lambda: 200.0)
    prepared = _prepare_real(room, mode="takeover")
    live_bot = room.bot
    hand = list(room.round.hands[seat])

    owner.connected = True
    owner.left_at = None

    assert srv._commit_bot_turn(room, prepared) is False
    assert room.bot is live_bot
    assert room.round.turn == seat
    assert room.round.hands[seat] == hand


@pytest.mark.parametrize("stale_change", ["turn", "round"])
def test_changed_turn_or_round_discards_snapshot(stale_change):
    room = _real_room()
    prepared = _prepare_real(room)
    live_bot = room.bot
    original_round = room.round

    if stale_change == "turn":
        room.round.turn = (room.round.turn + 1) % 4
    else:
        room.game.start_round()

    assert srv._commit_bot_turn(room, prepared) is False
    assert room.bot is live_bot
    if stale_change == "round":
        assert room.round is not original_round


def test_review_away_manual_play_between_actor_selection_and_snapshot(monkeypatch):
    """The away player plays its own card after the pump picked that seat but
    before the pump took its snapshot: the pump finds no turn to search, and
    goes on to the live turn, so the next bot still moves."""
    room = _real_room()
    seat = room.round.turn
    next_bot = (seat + 1) % 4
    other_human = (seat + 2) % 4
    room.move_timer = True
    room.seats[seat].is_bot = False
    room.seats[seat].connected = True
    room.seats[seat].away = True
    room.seats[other_human].is_bot = False
    room.seats[other_human].connected = True
    monkeypatch.setattr(srv, "BOT_DELAY", 0)
    card = next(iter(room.ids[seat]))
    next_count = len(room.round.hands[next_bot])

    async def take_turn():
        async with room.lock:
            await srv.handle_action(room, seat, {"type": "play", "card_ids": [card]})
            await srv.broadcast(room)
            srv.kick_bots(room)

    async def scenario():
        async with room.lock:
            srv.kick_bots(room)
            peer = asyncio.create_task(take_turn())
            await asyncio.sleep(0)
        await asyncio.wait_for(peer, 5)
        await asyncio.wait_for(room.bot_task, 5)

    asyncio.run(scenario())
    assert len(room.round.hands[next_bot]) < next_count


def test_async_mid_deal_slow_search_does_not_delay_card_frames(monkeypatch):
    """Under ASYNC_DEAL_DECLARES, a slow mid-deal declare search runs in the background:
    later cards keep dealing without stalling, and the bot commits its declaration once
    the search completes if the table declaration is still unchanged."""
    async def scenario():
        room = _declare_room()
        room.game.start_round()
        room.ids = [{}, {}, {}, {}]
        entered, release = threading.Event(), threading.Event()
        frames = []

        class SlowMidDealBot(HeuristicBot):
            value_declare = True

            def declare_gate(self, rnd, seat, final=False):
                if final:
                    return None, False
                dealt = sum(len(h) for h in rnd.hands)
                return None, dealt >= 12 and bool(rnd.declare_options(seat)) and rnd.declaration is None

            def decide_declare(self, rnd, seat, final=False):
                if final:
                    return None
                opts = rnd.declare_options(seat)
                if not opts:
                    return None
                entered.set()
                assert release.wait(5)
                self.last_declare_record = {"played": " ".join(opts[0]), "final": False}
                return list(opts[0])

        room.bot = SlowMidDealBot()

        async def broadcast(r):
            frames.append((sum(len(h) for h in r.round.hands), r.round.declaration is not None))
            # Release the slow search only AFTER at least 4 more cards have been dealt!
            if entered.is_set() and not release.is_set():
                dealt_now = sum(len(h) for h in r.round.hands)
                if dealt_now >= 20:
                    release.set()

        monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", True)
        monkeypatch.setattr(srv, "broadcast", broadcast)
        monkeypatch.setattr(srv, "kick_bots", lambda _: None)
        monkeypatch.setattr(srv, "DEAL_DELAY", 0.001)
        await asyncio.wait_for(srv.run_deal(room), 5)

        assert entered.is_set() and release.is_set()
        assert room.round.phase == "bury"
        # Cards kept dealing while the bot searched, and the bot still committed its declaration!
        assert any(kind == "declare" and data.get("bot") for kind, data in room.records)
        assert any(kind == "declare_decision" and data.get("bot") for kind, data in room.records)
        # The declaration landed on its own frame after card 20 (proving zero deal stall).
        assert any(dealt >= 20 and has_decl for dealt, has_decl in frames)

    asyncio.run(scenario())


def test_async_mid_deal_coalesces_overlapping_cards_for_same_seat(monkeypatch):
    """While seat s has an in-flight mid-deal declare, later cards dealt to seat s
    coalesce instead of spawning duplicate overlapping model searches."""
    async def scenario():
        room = _declare_room()
        room.game.start_round()
        room.ids = [{}, {}, {}, {}]
        entered, release = threading.Event(), threading.Event()
        calls_by_seat = {s: 0 for s in range(4)}

        class SlowPerSeatBot(HeuristicBot):
            value_declare = True

            def declare_gate(self, rnd, seat, final=False):
                return None, (not final) and seat == 0 and len(rnd.hands[0]) >= 3

            def decide_declare(self, rnd, seat, final=False):
                if final or not self.declare_gate(rnd, seat, final)[1]:
                    return None
                calls_by_seat[seat] += 1
                entered.set()
                assert release.wait(5)
                return None

        room.bot = SlowPerSeatBot()

        calls_while_blocked = [0]

        async def broadcast(r):
            if entered.is_set() and not release.is_set() and len(r.round.hands[0]) >= 10:
                calls_while_blocked[0] = calls_by_seat[0]
                release.set()

        monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", True)
        monkeypatch.setattr(srv, "broadcast", broadcast)
        monkeypatch.setattr(srv, "kick_bots", lambda _: None)
        monkeypatch.setattr(srv, "DEAL_DELAY", 0.001)
        await asyncio.wait_for(srv.run_deal(room), 5)

        assert entered.is_set() and release.is_set()
        # Cards 3..10 dealt to seat 0 coalesced into exactly 1 running search while blocked.
        assert calls_while_blocked[0] == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("interference", ["human_overcall", "seat_claim"])
def test_async_mid_deal_discards_stale_declaration_on_overcall_or_claim(monkeypatch, interference):
    """Lifecycle #3 & #6: a human declaration or seat claim during an in-flight async
    mid-deal bot declare discards the stale bot declaration and commits nothing."""
    async def scenario():
        room = _declare_room()
        room.game.start_round()
        room.ids = [{}, {}, {}, {}]
        room.seats[1] = srv.Seat(name="Human", is_bot=False)
        entered, release = threading.Event(), threading.Event()
        target_seat = [None]

        class BlockingDeclareBot(HeuristicBot):
            value_declare = True

            def declare_gate(self, rnd, seat, final=False):
                if final or target_seat[0] is not None:
                    return None, False
                opts = rnd.declare_options(seat)
                return None, bool(opts) and seat != 1

            def decide_declare(self, rnd, seat, final=False):
                if final or not self.declare_gate(rnd, seat, final)[1]:
                    return None
                target_seat[0] = seat
                opts = rnd.declare_options(seat)
                entered.set()
                assert release.wait(5)
                self.last_declare_record = {"played": " ".join(opts[0]), "final": False}
                return list(opts[0])

        room.bot = BlockingDeclareBot()
        interfered = [False]

        async def broadcast(r):
            if entered.is_set() and not interfered[0]:
                if interference == "seat_claim":
                    r.seats[target_seat[0]].is_bot = False
                    interfered[0] = True
                    release.set()
                else:
                    for other in range(4):
                        if other == target_seat[0]:
                            continue
                        opts = r.round.declare_options(other)
                        if opts and r.round.declaration is None:
                            r.seats[other].is_bot = False
                            r.round.declare(other, opts[0])
                            r.log_event("declare", seat=other, cards=opts[0], bot=False)
                            interfered[0] = True
                            release.set()
                            break

        monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", True)
        monkeypatch.setattr(srv, "broadcast", broadcast)
        monkeypatch.setattr(srv, "kick_bots", lambda _: None)
        monkeypatch.setattr(srv, "DEAL_DELAY", 0.001)
        await asyncio.wait_for(srv.run_deal(room), 5)

        assert entered.is_set() and interfered[0]
        assert not any(kind == "declare" and data.get("bot") for kind, data in room.records)
        assert not any(kind == "declare_decision" and data.get("bot") for kind, data in room.records)

    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["cancel", "replace_round"])
def test_async_mid_deal_cancellation_and_round_replace_drain_workers(monkeypatch, mode):
    """Lifecycle #1 & #2: cancelling run_deal or replacing room.round while an async
    mid-deal declare is running drains the worker thread, commits nothing, and sends
    no later frames for the old round."""
    async def scenario():
        room, entered, release, frames, _ = _blocking_deal_room(at_card=12, legal=True)
        _patch_deal(monkeypatch, frames)
        monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", True)
        old_round = room.round

        deal_task = asyncio.create_task(srv.run_deal(room))
        assert await asyncio.to_thread(entered.wait, 3)

        if mode == "cancel":
            deal_task.cancel()
            await asyncio.sleep(0)
            # Worker thread is still blocked; run_deal must NOT exit until worker drains.
            assert not deal_task.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(deal_task, 5)
        else:
            async with room.lock:
                room.game.start_round()
            release.set()
            await asyncio.wait_for(deal_task, 5)

        assert old_round.declaration is None
        assert not any(kind == "declare" and data.get("bot") for kind, data in room.records)
        assert not any(kind == "declare_decision" for kind, _ in room.records)

    asyncio.run(scenario())


def test_async_mid_deal_cancel_during_natural_end_of_deal_drain_aborts_cleanly(monkeypatch):
    """Lifecycle #1: cancelling run_deal AFTER it enters the natural end-of-deal
    drain shields child cleanup, cancels/drains the worker, re-raises CancelledError,
    and never proceeds to the final declaration pass or emits a post-cancel frame."""
    async def scenario():
        room = _declare_room()
        room.game.start_round()
        room.ids = [{}, {}, {}, {}]
        # Arrange deck so card 100 (index 99, seat 3) is a trump-rank card giving an option.
        rnd = room.round
        rank = rnd.trump_rank
        j = next(i for i, c in enumerate(rnd.deck) if c == f"H{rank}" and i < 100)
        rnd.deck[99], rnd.deck[j] = rnd.deck[j], rnd.deck[99]

        entered, release = threading.Event(), threading.Event()
        final_called = []
        frames = []

        class LastCardBlockingBot(HeuristicBot):
            value_declare = True

            def declare_gate(self, r, seat, final=False):
                if final:
                    return None, True
                return None, sum(len(h) for h in r.hands) == 100 and bool(r.declare_options(seat))

            def decide_declare(self, r, seat, final=False):
                if final:
                    final_called.append(seat)
                    opts = r.declare_options(seat)
                    return list(opts[0]) if opts else None
                if sum(len(h) for h in r.hands) == 100:
                    entered.set()
                    assert release.wait(5)
                    opts = r.declare_options(seat)
                    return list(opts[0]) if opts else None
                return None

        room.bot = LastCardBlockingBot()
        all_dealt = asyncio.Event()

        async def broadcast(r):
            frames.append((sum(len(h) for h in r.round.hands), r.round.phase, r.round.declaration))
            if r.round.phase == "declare":
                all_dealt.set()

        monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", True)
        monkeypatch.setattr(srv, "broadcast", broadcast)
        monkeypatch.setattr(srv, "kick_bots", lambda _: None)
        monkeypatch.setattr(srv, "DEAL_DELAY", 0.0)
        monkeypatch.setattr(srv, "DECLARE_GRACE", 0.0)

        deal_task = asyncio.create_task(srv.run_deal(room))
        await asyncio.wait_for(all_dealt.wait(), 5)
        assert await asyncio.to_thread(entered.wait, 5)
        # Let run_deal exit the deal loop and enter the natural end-of-deal drain.
        for _ in range(5):
            await asyncio.sleep(0)
        assert not deal_task.done()
        frames_at_cancel = len(frames)

        deal_task.cancel()
        await asyncio.sleep(0)
        assert not deal_task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(deal_task, 5)

        assert final_called == []
        assert len(frames) == frames_at_cancel
        assert rnd.declaration is None

    asyncio.run(scenario())


def test_async_mid_deal_last_card_search_commits_before_final_pass(monkeypatch):
    """A gated search spawned on card 100 completes and commits before run_deal
    enters the authoritative final=True pass instead of being cancelled at deal end."""
    async def scenario():
        room = _declare_room()
        room.game.start_round()
        room.ids = [{}, {}, {}, {}]
        rnd = room.round
        rank = rnd.trump_rank
        j = next(i for i, c in enumerate(rnd.deck) if c == f"S{rank}" and i < 100)
        rnd.deck[99], rnd.deck[j] = rnd.deck[j], rnd.deck[99]

        entered, release = threading.Event(), threading.Event()
        seen_in_final = []

        class LastCardDeclaringBot(HeuristicBot):
            value_declare = True

            def declare_gate(self, r, seat, final=False):
                if final:
                    return None, True
                return None, sum(len(h) for h in r.hands) == 100 and bool(r.declare_options(seat))

            def decide_declare(self, r, seat, final=False):
                if final:
                    seen_in_final.append(None if r.declaration is None else list(r.declaration["cards"]))
                    return None
                if sum(len(h) for h in r.hands) == 100:
                    entered.set()
                    assert release.wait(5)
                    self.last_declare_record = {"played": f"S{rank}", "final": False}
                    return [f"S{rank}"]
                return None

        room.bot = LastCardDeclaringBot()
        monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", True)
        monkeypatch.setattr(srv, "broadcast", _noop_async)
        monkeypatch.setattr(srv, "kick_bots", lambda _: None)
        monkeypatch.setattr(srv, "DEAL_DELAY", 0.0)
        monkeypatch.setattr(srv, "DECLARE_GRACE", 0.0)

        deal_task = asyncio.create_task(srv.run_deal(room))
        assert await asyncio.to_thread(entered.wait, 5)
        for _ in range(5):
            await asyncio.sleep(0)
        assert not deal_task.done()
        release.set()
        await asyncio.wait_for(deal_task, 5)

        assert rnd.declaration is not None
        assert rnd.declaration["cards"] == [f"S{rank}"]
        assert seen_in_final and all(cards == [f"S{rank}"] for cards in seen_in_final)

    asyncio.run(scenario())


def test_async_mid_deal_coalesced_pair_card_is_evaluated_and_declared(monkeypatch):
    """When a pair-completing card arrives for a seat while its earlier mid-deal
    search is running, the seat's dirty flag triggers one fresh evaluation when
    the running search finishes, so the pair is declared mid-deal."""
    async def scenario():
        room = _declare_room()
        room.game.start_round()
        room.ids = [{}, {}, {}, {}]
        rnd = room.round
        rank = rnd.trump_rank
        pair_code = f"H{rank}"
        # Put first H<rank> at seat 0's 2nd card (index 4) and second H<rank> at seat 0's 3rd card (index 8).
        pair_positions = [i for i, c in enumerate(rnd.deck) if c == pair_code]
        assert len(pair_positions) == 2
        for target, src in zip((4, 8), pair_positions, strict=True):
            if src != target:
                rnd.deck[target], rnd.deck[src] = rnd.deck[src], rnd.deck[target]

        entered_first, release_first = threading.Event(), threading.Event()
        mid_deal_declared = []
        declared_at_hand_size = []

        class PairCoalesceBot(HeuristicBot):
            value_declare = True

            def declare_gate(self, r, seat, final=False):
                if final:
                    return None, False
                return None, seat == 0 and bool(r.declare_options(0)) and r.declaration is None

            def decide_declare(self, r, seat, final=False):
                if final or seat != 0:
                    return None
                opts = r.declare_options(0)
                if not opts or r.declaration is not None:
                    return None
                pairs = [o for o in opts if len(o) == 2]
                if not pairs:
                    entered_first.set()
                    assert release_first.wait(5)
                    return None
                mid_deal_declared.append(list(pairs[0]))
                declared_at_hand_size.append(len(r.hands[0]))
                self.last_declare_record = {"played": " ".join(pairs[0]), "final": False}
                return list(pairs[0])

        room.bot = PairCoalesceBot()

        async def broadcast(r):
            # Release seat 0's first search right after seat 0 receives its 3rd card
            # (index 8, completing the pair) so dirty re-eval runs before seat 0's 4th card.
            if entered_first.is_set() and not release_first.is_set() and len(r.round.hands[0]) >= 3:
                release_first.set()

        monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", True)
        monkeypatch.setattr(srv, "broadcast", broadcast)
        monkeypatch.setattr(srv, "kick_bots", lambda _: None)
        monkeypatch.setattr(srv, "DEAL_DELAY", 0.02)
        monkeypatch.setattr(srv, "DECLARE_GRACE", 0.0)
        await asyncio.wait_for(srv.run_deal(room), 5)

        assert entered_first.is_set() and release_first.is_set()
        assert mid_deal_declared == [[pair_code, pair_code]]
        assert declared_at_hand_size == [3]
        assert rnd.declaration is not None
        assert rnd.declaration["cards"] == [pair_code, pair_code]

    asyncio.run(scenario())


def test_async_mid_deal_stale_discard_reevaluates_against_the_new_declaration(monkeypatch):
    """A search whose result is discarded because a human declared meanwhile
    runs once more on the live round, before that seat's next card, so the bot
    decides against the human's declaration as the inline path would."""
    async def scenario():
        room = _declare_room()
        rnd = room.game.start_round()
        room.ids = [{}, {}, {}, {}]
        room.seats[1] = srv.Seat(name="Human", is_bot=False)
        code = f"H{rnd.trump_rank}"
        j = next(i for i, c in enumerate(rnd.deck) if c == code)
        rnd.deck[1], rnd.deck[j] = rnd.deck[j], rnd.deck[1]
        hand_size = 3
        entered, release = threading.Event(), threading.Event()
        seen_at_hand_size = []

        class StaleBot(HeuristicBot):
            value_declare = True

            def declare_gate(self, r, seat, final=False):
                return None, not final and seat == 0 and len(r.hands[0]) == hand_size

            def decide_declare(self, r, seat, final=False):
                if final or seat != 0 or len(r.hands[0]) != hand_size:
                    return None
                seen_at_hand_size.append(r.declaration and r.declaration["seat"])
                if not entered.is_set():
                    entered.set()
                    assert release.wait(5)
                return None

        room.bot = StaleBot()

        async def broadcast(r):
            if entered.is_set() and not release.is_set():
                assert len(r.round.hands[0]) == hand_size
                r.round.declare(1, r.round.declare_options(1)[0])
                release.set()

        monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", True)
        monkeypatch.setattr(srv, "broadcast", broadcast)
        monkeypatch.setattr(srv, "kick_bots", lambda _: None)
        monkeypatch.setattr(srv, "DEAL_DELAY", 0.01)
        monkeypatch.setattr(srv, "DECLARE_GRACE", 0.0)
        await asyncio.wait_for(srv.run_deal(room), 5)

        assert release.is_set()
        assert seen_at_hand_size == [None, 1]

    asyncio.run(scenario())


@pytest.mark.parametrize("async_declares", [False, True])
def test_the_declare_countdown_never_restarts_upward_after_the_deal(monkeypatch, async_declares):
    """Flag off, the last card already counts down from DECLARE_GRACE. Flag on,
    the last card and every frame while the end-of-deal searches drain show no
    countdown; it starts once, after the drain and the final bot pass, and only
    runs down from there. A legal last-card search still commits first."""
    async def scenario():
        room = _declare_room()
        rnd = room.game.start_round()
        room.ids = [{}, {}, {}, {}]
        code = f"S{rnd.trump_rank}"
        j = next(i for i, c in enumerate(rnd.deck) if c == code and i < 100)
        rnd.deck[99], rnd.deck[j] = rnd.deck[j], rnd.deck[99]
        entered, release = threading.Event(), threading.Event()
        final_started = []

        class LastCardBot(HeuristicBot):
            value_declare = True

            def declare_gate(self, r, seat, final=False):
                if final:
                    return None, False
                return None, sum(len(h) for h in r.hands) == 100 and bool(r.declare_options(seat))

            def decide_declare(self, r, seat, final=False):
                if final:
                    final_started.append(True)
                    return None
                if sum(len(h) for h in r.hands) == 100 and r.declare_options(seat):
                    entered.set()
                    assert release.wait(5)
                    return [code]
                return None

        room.bot = LastCardBot()
        frames = []

        async def broadcast(r):
            frames.append((sum(len(h) for h in r.round.hands), r.round.phase,
                           srv._declare_deadline(r, r.round.phase), bool(final_started),
                           r.round.declaration and list(r.round.declaration["cards"])))

        monkeypatch.setattr(srv, "ASYNC_DEAL_DECLARES", async_declares)
        monkeypatch.setattr(srv, "broadcast", broadcast)
        monkeypatch.setattr(srv, "kick_bots", lambda _: None)
        monkeypatch.setattr(srv, "DEAL_DELAY", 0.0)
        monkeypatch.setattr(srv, "DECLARE_GRACE", 0.6)
        task = asyncio.create_task(srv.run_deal(room))
        assert await asyncio.to_thread(entered.wait, 5)
        await asyncio.sleep(0.25)          # the drain waits on the search
        release.set()
        await asyncio.wait_for(task, 5)

        assert rnd.declaration is not None and rnd.declaration["cards"] == [code]
        last_card = [f for f in frames if f[0] == 100]
        running = [f[2] for f in frames if f[2] is not None]
        if not async_declares:
            assert last_card[0][2] == pytest.approx(srv.DECLARE_GRACE)
            return
        assert last_card[0][2] is None
        first = next(i for i, f in enumerate(frames) if f[2] is not None)
        # nothing counts down on the last card, while the drain waits, or at the commit
        assert all(f[2] is None for f in frames[:first])
        assert any(f[4] == [code] for f in frames[:first])
        assert frames[first][3] and frames[first][2] == pytest.approx(srv.DECLARE_GRACE)
        assert running == sorted(running, reverse=True)

    asyncio.run(scenario())


async def _noop_async(_room):
    return None
