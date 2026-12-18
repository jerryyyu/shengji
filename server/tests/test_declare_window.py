"""Server declaration replies when the last call changes during a sweep."""
import asyncio
import random

import pytest

from shengji.ai.heuristic import HeuristicBot
from shengji.api import server as srv
from shengji.engine.game import Game


@pytest.mark.parametrize("gated", [False, True])
@pytest.mark.parametrize("connected", [False, True])
def test_final_bot_call_reopens_earlier_seats_before_trump(monkeypatch, gated, connected):
    room = srv.Room(code="DECL")
    room.game = Game(random.Random(91))
    rnd = room.game.start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    room.seats = [srv.Seat(name=f"Bot {seat}", is_bot=True) for seat in range(4)]
    room.log_event = lambda *args, **kwargs: None
    rank = rnd.trump_rank
    # A late single invites an earlier pair, then a later joker counter.
    for source in (2, 3):
        hand = rnd.hands[source]
        i = hand.index("S" + rank)
        j = rnd.hands[0].index("D" + rank) if source == 2 else next(
            j for j, c in enumerate(rnd.hands[0]) if c != "S" + rank)
        hand[i], rnd.hands[0][j] = rnd.hands[0][j], hand[i]
    assert "D" + rank in rnd.hands[2] and rnd.hands[1].count("BJ") == 2

    # The joker holder acts before the pair holder, so the pair itself
    # needs a further response even after the human has passed.
    rnd.hands[0], rnd.hands[1] = rnd.hands[1], rnd.hands[0]
    calls = []

    class CounterBot(HeuristicBot):
        value_declare = gated

        def decide_declare(self, rnd, seat, final=False):
            assert final
            strength = rnd.declaration["strength"] if rnd.declaration else 0
            calls.append((seat, strength))
            return {(2, 0): ["D" + rank], (1, 1): ["S" + rank] * 2, (0, 2): ["BJ"] * 2}.get((seat, strength))

    room.bot = CounterBot()
    room.seats[3].is_bot = False
    room.seats[3].connected = connected
    passes = []

    async def broadcast(r):
        if rnd.phase == "declare" and rnd.declaration:
            passes.append((rnd.declaration["strength"], set(rnd.passed)))
            if connected:
                rnd.pass_declare(3)

    monkeypatch.setattr(srv, "broadcast", broadcast)
    monkeypatch.setattr(srv, "kick_bots", lambda _: None)
    asyncio.run(srv.run_deal(room))
    assert [(d["seat"], d["strength"]) for d in rnd.declarations] == [(2, 1), (1, 2), (0, 4)]
    assert not any(strength == 1 and 0 in passed for strength, passed in passes)
    assert calls == [(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (0, 2)]
    assert rnd.phase == "bury"


def test_rejected_final_answer_does_not_restart_sweep(monkeypatch):
    room = srv.Room(code="DECL")
    room.game = Game(random.Random(91))
    rnd = room.game.start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    room.seats = [srv.Seat(name=f"Bot {seat}", is_bot=True) for seat in range(4)]
    room.log_event = lambda *args, **kwargs: None
    rnd.declare(0, ["D2"])
    assert rnd.hands[1].count("BJ") == 2
    calls = []

    class InvalidBot(HeuristicBot):
        value_declare = True

        def decide_declare(self, rnd, seat, final=False):
            assert final
            calls.append(seat)
            assert calls.count(seat) == 1
            return ["BJ"] if seat == 1 else None

    async def broadcast(room):
        pass

    room.bot = InvalidBot()
    monkeypatch.setattr(srv, "broadcast", broadcast)
    monkeypatch.setattr(srv, "kick_bots", lambda _: None)
    asyncio.run(srv.run_deal(room))
    assert 1 in calls
    assert rnd.phase == "bury"
    assert [d["seat"] for d in rnd.declarations] == [0]


def test_delayed_pass_only_answers_the_call_on_screen():
    room = srv.Room(code="PASS")
    room.game = Game(random.Random(91))
    rnd = room.game.start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    room.seats = [srv.Seat(name=str(i)) for i in range(4)]
    rnd.declare(0, ["D2"])

    def send(seat, **fields):
        asyncio.run(srv.handle_action(room, seat, {"type": "pass_declare", **fields}))

    send(1, seen_call="")
    assert not rnd.passed
    send(2, seen_call="D2")
    send(3)
    assert rnd.passed == {2, 3}
    rnd.declare(1, ["BJ", "BJ"])
    send(2, seen_call="D2")
    assert not rnd.passed
    send(2, seen_call="BJ BJ")
    assert rnd.passed == {2}


@pytest.mark.parametrize("actor", ["human", "inline", "gated"])
def test_first_counter_frame_includes_reply_time(monkeypatch, actor):
    room = srv.Room(code="LATE")
    room.game = Game(random.Random(91))
    rnd = room.game.start_round()
    while rnd.phase == "deal":
        seat, idx, code = rnd.deal_next()
        room.ids[seat][idx] = code
    room.seats = [srv.Seat(name=str(i)) for i in range(4)]
    room.log_event = lambda *args, **kwargs: None
    frames = []

    class Caller(HeuristicBot):
        value_declare = actor == "gated"

        def decide_declare(self, rnd, seat, final=False):
            return ["D2"]

    room.seats[1].connected = True
    monkeypatch.setattr(srv, "enqueue", lambda seat, frame: frames.append(frame))
    monkeypatch.setattr(srv, "_send_table_frame", lambda *args: None)

    async def scenario():
        room.declare_until = asyncio.get_running_loop().time() + 0.2
        if actor == "human":
            card = next(i for i, code in room.ids[0].items() if code == "D2")
            await srv.handle_action(room, 0, {"type": "declare", "card_ids": [card]})
            await srv.broadcast(room)
        else:
            room.seats[0].is_bot = True
            room.bot = Caller()
            await srv._bot_declares(room, [0], final=True)

    asyncio.run(scenario())
    assert frames[0]["current_declaration"]["cards"] == ["D2"]
    assert frames[0]["declare_deadline"] == pytest.approx(srv.DECLARE_EXTEND, abs=0.1)
