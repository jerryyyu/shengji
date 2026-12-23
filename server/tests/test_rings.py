"""The ring a player's board puts round their picture (``boards.RINGS``): one
optional ``ring`` on their seat, in the game's ``state`` and the waiting
table's ``table`` frame, sent only to a viewer the boards' switch covers too.
With the switch off no frame changes by a byte."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from shengji.api import boards, rings
from tests.test_accounts import _claims, accounts_on, keypair  # noqa: F401
from tests.test_boards import _buy, _put
from tests.test_matchmaking import Env
from tests.test_purchases import _notification, _txn, chain, shop  # noqa: F401
from tests.test_ratings import Table
from tests.test_server_ws import _drain, client  # noqa: F401
from tests.test_spectate import Table as WatchedTable
from tests.test_spectate import _watch, feed  # noqa: F401

KOI = "com.jerryyu.shengji.board.koi"
WINTER = "com.jerryyu.shengji.board.winter"


@pytest.fixture
def covered(accounts_on, monkeypatch):  # noqa: F811
    """Accounts 1 (Koi Garden) and 2 (Winter Pines) are shown the boards; 3
    (New Year, kept from an earlier switch) is not."""
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    monkeypatch.setenv("BOARDS_ACCESS", "1,2")
    boards.seen_rings.update({1: "koi", 2: "parlour", 3: "newyear"})
    return accounts_on


def _table(seats):
    from shengji.api import server as srv

    t = Table(srv, seats)
    t.start_round(banker=0)
    return srv, t.room


def _rings(frame, seats="players"):
    return {p["seat"]: p["ring"] for p in frame[seats] if "ring" in p}


def _bytes(frame) -> str:
    # what a frame says of the clock is not the ring's
    return json.dumps({k: v for k, v in frame.items() if k not in ("turn_deadline", "declare_deadline")}, default=str)


def test_before_launch_a_ring_reaches_only_a_viewer_the_switch_covers(covered):
    srv, room = _table([1, 2, 3, None])
    seen = [_rings(srv.state_for(room, seat)) for seat in range(4)]
    # 3's board is not on for them, so nobody is told of it either
    assert seen == [{0: "koi", 1: "parlour"}, {0: "koi", 1: "parlour"}, {}, {}]


def test_at_launch_the_one_switch_shows_every_ring_to_everyone_guests_too(covered, monkeypatch):
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    srv, room = _table([1, 2, 3, None])
    everyone = {0: "koi", 1: "parlour", 2: "newyear"}
    assert [_rings(srv.state_for(room, seat)) for seat in range(4)] == [everyone] * 4


@pytest.mark.parametrize("access", [None, "", "classic", "1,2"])
def test_with_the_switch_off_or_not_covering_the_viewer_no_byte_changes(covered, monkeypatch, access):
    if access is None:
        monkeypatch.delenv("BOARDS_ACCESS")
    else:
        monkeypatch.setenv("BOARDS_ACCESS", access)
    # with accounts 1 and 2 covered, 3 and the guest still are not
    viewers = (2, 3) if access == "1,2" else range(4)
    srv, room = _table([1, 2, 3, None])

    def frames():
        return [_bytes(f) for seat in viewers for f in
                (srv.state_for(room, seat), srv.room_json(room, seat), srv.room_table_frame(room, seat))]

    with_rings = frames()
    boards.seen_rings.clear()
    assert with_rings == frames()
    assert all('"ring"' not in f for f in with_rings)


def test_a_waiting_table_sends_a_ring_by_the_same_rule(covered, monkeypatch):
    async def frames(viewers):
        env = Env()
        await env.join(1)
        await env.join(2)
        await env.join(3)
        (table,) = env.mm.tables.values()
        by_seat = dict(enumerate(table.seats))
        return {v: {by_seat[s]: r for s, r in _rings(env.mm.table_frame(table, v), "seats").items()} for v in viewers}

    assert asyncio.run(frames((1, 2, 3))) == {1: {1: "koi", 2: "parlour"}, 2: {1: "koi", 2: "parlour"}, 3: {}}
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    assert asyncio.run(frames((3,))) == {3: {1: "koi", 2: "parlour", 3: "newyear"}}
    monkeypatch.delenv("BOARDS_ACCESS")
    assert asyncio.run(frames((1, 2, 3))) == {1: {}, 2: {}, 3: {}}


def test_never_a_bots_nor_a_player_who_left_and_back_with_them(covered):
    srv, room = _table([1, 2, "bot", None])
    room.seats[2].user_id = 1                       # even were an account left on a bot's seat
    assert _rings(srv.state_for(room, 1)) == {0: "koi", 1: "parlour"}
    room.seats[0].left_by_choice = True
    assert _rings(srv.state_for(room, 1)) == {1: "parlour"}
    room.seats[0].left_by_choice = False
    room.seats[0].connected = False                 # dropped: the seat is still theirs
    assert _rings(srv.state_for(room, 1)) == {0: "koi", 1: "parlour"}


def test_a_seat_that_changes_hands_shows_its_new_holders_ring_and_sends_by_the_new_holder(covered):
    srv, room = _table([1, 2, None, None])
    assert _rings(srv.state_for(room, 2)) == {}
    room.seats[2] = srv.Seat(name="Mei", user_id=1, connected=True)
    room.seats[0] = srv.Seat(name="Guest", connected=True)
    assert _rings(srv.state_for(room, 2)) == {1: "parlour", 2: "koi"}
    assert _rings(srv.state_for(room, 0)) == {}


@pytest.mark.parametrize("newcomer, seen", [(None, {}), (3, {}), (2, {1: "parlour"})])
def test_a_newcomer_waiting_for_a_seat_sees_rings_as_themselves_not_as_the_player_who_left(
        covered, monkeypatch, newcomer, seen):
    srv, room = _table([1, 2, None, None])
    room.seats[0].left_by_choice = True
    pushed = []
    conn = SimpleNamespace(user_id=newcomer, push=pushed.append, closed=False)
    monkeypatch.setattr(srv, "_settle_joins", lambda _room: None)
    monkeypatch.setattr(srv, "enqueue", lambda *_a, **_k: None)
    monkeypatch.setitem(room.pending_joins, 0, srv.PendingJoin(uid=-9, name="Newcomer", conn=conn))
    asyncio.run(srv.broadcast(room))
    (frame,) = [m for m in pushed if m.get("joining_you")]
    assert _rings(frame) == seen


def test_a_socket_learns_a_bought_boards_ring_and_a_refund_or_another_board_takes_it(
        accounts_on, client, shop, chain, monkeypatch):  # noqa: F811
    monkeypatch.setenv("BOARDS_ACCESS", "1")
    assert _buy(client, shop, chain, KOI).status_code == 200
    assert _put(client, shop, board="koi").status_code == 200
    ring = rings.account_ring
    assert ring(1) == "koi"
    boards.seen_rings.clear()            # a server just started
    with client.websocket_connect("/ws", headers=shop) as own:
        own.send_json({"type": "create_room"})
        assert _rings(_drain(own, "state")) == {0: "koi"}
    _put(client, shop, board="classic")
    assert ring(1) is None
    assert _buy(client, shop, chain, WINTER, transactionId="5", originalTransactionId="5").status_code == 200
    _put(client, shop, board="parlour")
    assert ring(1) == "parlour"
    _put(client, shop, board="koi")
    monkeypatch.setenv("BOARDS_ACCESS", "2")
    assert ring(1) is None                          # the switch no longer covers them
    monkeypatch.setenv("BOARDS_ACCESS", "1")
    assert ring(1) == "koi"
    refund = _notification(chain, "REFUND", _txn(productId=KOI, revocationDate=1_760_000_000_000, revocationReason=0))
    assert client.post("/api/store/notify", json=refund).status_code == 200
    assert ring(1) is None


def test_a_board_not_owned_or_one_with_no_ring_gives_none(covered):
    for board in ("koi", "classic", "teahouse", "a-later-board", None):
        boards.seen_rings[1] = "koi"
        covered.remember_look({"id": 1, "board": board}, frozenset())
        assert rings.account_ring(1) is None, board
    covered.remember_look({"id": 1, "board": "koi"}, frozenset({KOI}))
    assert rings.account_ring(1) == "koi" and rings.account_ring(None) is None


def test_no_watcher_or_rerun_is_told_of_a_ring(covered, feed, monkeypatch):  # noqa: F811
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    srv, _spectate, http = feed
    table = WatchedTable(srv, ranked=True)
    table.room.seats[0].user_id = 1
    table.play_round()
    assert _rings(srv.state_for(table.room, 0)) == {0: "koi"}
    table.deal()
    doc = _watch(http).json()
    assert doc["events"] and '"ring"' not in json.dumps(doc) and "koi" not in json.dumps(doc)
