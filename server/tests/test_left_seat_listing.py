"""A seat its person left by choice mid-game is the bot's in every listing
of who sits where (``server.listed_seat``): the next ``round_start`` record,
which spectating, replays and the room-log readers take their players from,
and the queue's open-table view. The seat stays reserved to the leaver, and
the live table's own state keeps the leaver's name beside ``left``."""
from __future__ import annotations

import json
from contextlib import ExitStack

from tests.test_matchmaking import accounts_on, keypair, otenv  # noqa: F401
from tests.test_server_ws import _drain, _four_humans, _start_game, client, clock  # noqa: F401


def test_a_left_seat_lists_under_its_bots_name_and_a_present_or_dropped_one_under_its_own():
    from shengji.api import server as srv

    left = srv.Seat(name="james", connected=False, left_by_choice=True)
    assert srv.listed_seat(left, 2) == ("Bot 2", True)
    left.bot_name = "Bot 1"                       # the bot it took the seat from
    assert srv.listed_seat(left, 2) == ("Bot 1", True)
    # taken back by its person: theirs again
    left.connected = True
    assert srv.listed_seat(left, 2) == ("james", False)
    # a drop is not a leave: the seat keeps its person's name while held
    assert srv.listed_seat(srv.Seat(name="amy", connected=False), 1) == ("amy", False)
    assert srv.listed_seat(srv.Seat(name="Bot 3", is_bot=True), 3) == ("Bot 3", True)


def test_a_seat_left_mid_game_is_the_bots_in_the_round_log_and_the_open_table_view(request):
    from shengji.api import server as srv

    tc = request.getfixturevalue("client")

    with tc.websocket_connect("/ws") as a:
        code, room = _start_game(tc, a, to_play=True)
        with tc.websocket_connect("/ws") as b:
            want = next(i for i, sd in enumerate(room.seats) if sd.is_bot)
            b.send_json({"type": "table_join", "expect": "room", "code": code, "name": "james", "seat": want})
            _drain(b, "state")
            b.send_json({"type": "table_leave"})
            _drain(b, "left")
        seat = room.seats[want]
        assert seat.left_by_choice and not seat.is_bot and seat.name == "james"

        # the next round's start record lists the seat as its bot
        srv._log_round_start(room)
        records = [json.loads(line) for line in
                   (srv.LOG_DIR / f"{code}.jsonl").read_text().splitlines()]
        players = [r for r in records if r["e"] == "round_start"][-1]["players"]
        assert players[want] == {"seat": want, "name": f"Bot {want}", "is_bot": True}
        assert players[0]["is_bot"] is False and players[0]["name"] == room.seats[0].name

        # the queue's view of the open table: no person named "james" sits there
        room.allow_joiners = True
        [table] = [t for t in srv.open_tables() if t["code"] == code]
        view = table["seats"][want]
        assert view["name"] == f"Bot {want}" and view["bot"] is True
        assert sum(1 for s in table["seats"] if not s["bot"] and not s["open"]) == 1

        # the live table keeps its "Bot (james left)" label, and the seat its reservation
        st = srv.state_for(room, 0)
        live = next(p for p in st["players"] if p["seat"] == want)
        assert live["left"] is True and live["name"] == "james"
        assert srv._reserved(room, want)


def test_code_replacement_does_not_inherit_a_dropped_newcomers_queue_bar(request, monkeypatch):
    from unittest.mock import Mock

    from shengji.api import server as srv

    tc = request.getfixturevalue("client")
    now = request.getfixturevalue("clock")
    bar = Mock()
    monkeypatch.setattr(srv.MATCHMAKER, "left_open_table", bar)
    with tc.websocket_connect("/ws") as host, ExitStack() as sockets:
        code, room, _, peers = _four_humans(tc, host, sockets)
        # An open-table join leaves its round on the seat across a disconnect.
        seat = room.seats[1]
        seat.joined_round = room.game.round_no
        peers[0].close()
        now["v"] += srv.TAKEOVER_AFTER + 1
        with tc.websocket_connect("/ws?device=" + "d" * 22) as replacement:
            replacement.send_json({"type": "table_join", "expect": "room", "code": code,
                                   "seat": 1, "name": "newbie"})
            state = _drain(replacement, "state")
            assert state["you"] == 1
            assert seat.queue_id is not None
            assert state["took_seat"] == {"name": "amy", "is_bot": False}
            replacement.send_json({"type": "table_leave"})
            _drain(replacement, "left")
            bar.assert_not_called()
            assert seat.left_by_choice and not seat.is_bot


def test_code_claim_opens_declaration_but_token_resume_keeps_own_pass(request, monkeypatch):
    import random

    from shengji.api import server as srv
    from tests.test_server_ws import _next_where, _room_with_bots

    tc = request.getfixturevalue("client")
    monkeypatch.setattr(srv, "live_deck_rng", lambda: random.Random(91))
    monkeypatch.setenv("SHENGJI_BOT", "heuristic")
    monkeypatch.setattr(srv, "DECLARE_GRACE", 30)
    with tc.websocket_connect("/ws") as host:
        code = _room_with_bots(host)
        room = srv.rooms[code]
        _next_where(host, "state", lambda st: st["phase"] == "declare" and 1 in st["passed"])
        deadline = room.declare_until
        with tc.websocket_connect("/ws") as player:
            player.send_json({"type": "table_join", "code": code, "seat": 1, "name": "mei"})
            first = _drain(player, "state")
            assert first["you"] == 1 and first["phase"] == "declare"
            assert set(first["passed"]) == {2, 3}
            assert room.declare_until == deadline
            token = room.seats[1].token
            player.send_json({"type": "pass_declare"})
            _next_where(player, "state", lambda st: 1 in st["passed"])
        with tc.websocket_connect("/ws") as resumed:
            resumed.send_json({"type": "table_join", "code": code, "token": token, "name": "mei"})
            state = _drain(resumed, "state")
            assert state["you"] == 1 and 1 in state["passed"]


def test_open_table_claim_does_not_inherit_the_bot_pass(request):
    import asyncio

    from tests.test_matchmaking import OpenRoom, _newcomer_joins, _user

    srv, store, env = request.getfixturevalue("otenv")
    host, _ = _user(store, "host")
    new, _ = _user(store, "new")

    async def scenario():
        room = OpenRoom(srv, [host, "bot", "bot", "bot"]).room
        rnd = room.game.start_round()
        room.index_round()
        while rnd.phase == "deal":
            seat, idx, code = rnd.deal_next()
            room.ids[seat][idx] = code
        for seat in (1, 2, 3):
            rnd.pass_declare(seat)
        await _newcomer_joins(env, new, 2, "Mei")
        assert room.seats[2].user_id == new
        assert set(srv.state_for(room, 2)["passed"]) == {1, 3}

    asyncio.run(scenario())
