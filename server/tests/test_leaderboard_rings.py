"""The leaderboard's ``ring`` (``rings.worn``): the board round each player's
picture, sent by the table's rule and read, with the row, against what the
account owns now."""
from __future__ import annotations

import time

import pytest

from shengji.api import boards
from tests.test_accounts import accounts_on, keypair  # noqa: F401
from tests.test_boards import IPHONE, _entitlement
from tests.test_ratings import _seed, env  # noqa: F401
from tests.test_server_ws import client  # noqa: F401

KOI, WINTER, NEWYEAR = (boards.BOARD_PRODUCTS[b] for b in ("koi", "parlour", "newyear"))


@pytest.fixture
def board(env, monkeypatch):  # noqa: F811
    """Ann (Koi Garden), Bea (Winter Pines), Cat (New Year, not covered), Dan
    (Koi Garden chosen, not owned), Eve (Classic) and Fay (Night Market, not
    shown on the board); the leaderboard's body as each asks for it."""
    _srv, store, http = env
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    names = ("ann", "bea", "cat", "dan", "eve", "fay")
    ids = _seed(store, time.time(), [(n, n.title(), 2000 - 10 * i, 3, 1, 3600, n != "fay") for i, n in enumerate(names)])
    monkeypatch.setenv("BOARDS_ACCESS", ",".join(str(ids[n]) for n in names if n != "cat"))
    for who, chosen, product in (("ann", "koi", KOI), ("bea", "parlour", WINTER), ("cat", "newyear", NEWYEAR),
                                 ("dan", "koi", None), ("eve", "classic", None), ("fay", "market", boards.BOARD_PRODUCTS["market"])):
        store.set_board(ids[who], chosen)
        if product:
            store.claim_entitlement(ids[who], _entitlement(product, original=who))
    cookies = {n: {"cookie": f"sj_session={store.create_session(u)}"} for n, u in ids.items()}

    def get(viewer: str | None, period: str = "all", *, agent: str = "Safari"):
        http.cookies.clear()
        response = http.get(f"/api/leaderboard?period={period}",
                            headers={"user-agent": agent, **cookies.get(viewer or "", {})})
        assert response.status_code == 200
        return response

    return get, store, ids


def _rings(response) -> dict[str, str]:
    return {r["name"]: r["ring"] for r in response.json()["players"] if "ring" in r}


@pytest.mark.parametrize("period", ["all", "week"])
def test_a_covered_viewer_is_sent_the_ring_of_each_covered_player_who_owns_their_board(board, period):
    get, _store, _ids = board
    assert not boards.seen_rings                  # a server just started has met nobody
    assert _rings(get("ann", period)) == {"Ann": "koi", "Bea": "parlour"}
    assert _rings(get("eve", period)) == {"Ann": "koi", "Bea": "parlour"}


def test_a_viewer_the_switch_does_not_cover_is_sent_none_whoever_asked_before(board):
    get, _store, _ids = board
    for viewer in ("cat", None):
        before = get(viewer)
        assert _rings(get("ann"))
        after = get(viewer)
        assert before.content == after.content and b'"ring"' not in after.content


def test_your_own_row_has_yours_though_others_are_not_shown_it(board):
    get, _store, _ids = board
    mine = get("fay").json()
    assert mine["me"]["ring"] == "market" and "Fay" not in [r["name"] for r in mine["players"]]
    assert "market" not in get("ann").text


@pytest.mark.parametrize("access", [None, "", "classic"])
def test_with_the_switch_off_no_byte_changes_and_nothing_more_is_read(board, monkeypatch, access):
    get, store, ids = board
    if access is None:
        monkeypatch.delenv("BOARDS_ACCESS")
    else:
        monkeypatch.setenv("BOARDS_ACCESS", access)
    monkeypatch.setattr(store, "owned_by", None)     # a read of who owns what would fail
    viewers = (None, "ann", "cat", "fay")
    chosen = [get(v).content for v in viewers]
    for user in ids.values():
        store.set_board(user, "classic")
    assert chosen == [get(v).content for v in viewers]
    assert not any(b'"ring"' in body for body in chosen)


def test_at_launch_everyone_is_sent_every_ring_guests_too(board, monkeypatch):
    get, _store, _ids = board
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    everyone = {"Ann": "koi", "Bea": "parlour", "Cat": "newyear"}
    assert [_rings(get(v)) for v in (None, "cat", "ann")] == [everyone] * 3
    assert "ring" not in get(None).json()["anchor"]           # the bots' own entry


def test_a_refund_or_another_board_takes_the_ring_at_the_next_read(board):
    get, store, ids = board
    store.revoke_entitlement(_entitlement(KOI, original="ann"), 2.0, 2.0, None, None)
    assert _rings(get("bea")) == {"Bea": "parlour"}           # though Koi Garden is still the stored choice
    store.set_board(ids["bea"], "classic")
    assert _rings(get("bea")) == {}


def test_a_row_says_nothing_of_the_board_but_the_ring(board):
    get, _store, _ids = board
    seen, plain = (next(r for r in get(v).json()["players"] if r["name"] == "Ann") for v in ("bea", None))
    assert seen == {**plain, "ring": "koi"}


@pytest.mark.parametrize("period", ["all", "week"])
def test_first_leaderboard_read_recognizes_the_app_before_me(board, monkeypatch, period):
    get, _, ids = board
    monkeypatch.setenv("BOARDS_ACCESS", f"{ids['ann']},app:1.0.7")
    monkeypatch.setattr(boards, "app_accounts", set())
    assert not _rings(get(None, period, agent=IPHONE + "1.0.7"))
    assert not _rings(get("bea", period, agent=IPHONE + "1.0.5"))
    expected = {"Ann": "koi", "Bea": "parlour"}
    assert _rings(get("bea", period, agent=IPHONE + "1.0.7")) == expected
    assert _rings(get("bea", period)) == expected
    assert not _rings(get("cat", period))
