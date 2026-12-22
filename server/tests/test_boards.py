"""The table boards (``shengji.api.boards``): their one switch, the choice
stored on the account, what owning one takes, purchase and refund, and that
no message about a table, a seat or another player ever carries one."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

from shengji.api import boards, telemetry
from tests.test_accounts import (  # noqa: F401
    V1_SCHEMA, _claims, _columns, _session_cookie, accounts_on, accounts_sqlite, keypair)
from tests.test_purchases import _notification, _txn, chain, shop  # noqa: F401
from tests.test_server_ws import _drain, client  # noqa: F401

NEWYEAR = "com.jerryyu.shengji.board.newyear"
REGISTRY = Path(__file__).resolve().parents[2] / "web" / "src" / "boards" / "registry.ts"


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("BOARDS_ACCESS", "1")


def _put(client, session, **body):  # noqa: F811
    return client.put("/api/me/look", json=body, headers=session)


def _buy(client, session, chain, **over):  # noqa: F811
    return client.post("/api/store/verify", json={"jws": chain.sign(_txn(productId=NEWYEAR, **over)),
                                                  "storefront": "USA"}, headers=session)


def test_the_web_registry_lists_the_same_boards_and_products():
    text = REGISTRY.read_text()
    assert dict(re.findall(r'\{ id: "([a-z]+)", sale: "([a-z]+)", names: ', text)) == boards.BOARDS
    assert f"`{boards.PRODUCT_PREFIX}${{b.id}}`" in text
    assert {b: f"com.jerryyu.shengji.board.{b}" for b in ("newyear", "market", "koi")} == boards.BOARD_PRODUCTS
    assert frozenset(boards.BOARDS) == telemetry.BOARD_IDS


def test_with_the_switch_off_nothing_says_boards_exist(accounts_on, client, shop, chain, monkeypatch):  # noqa: F811
    monkeypatch.delenv("BOARDS_ACCESS", raising=False)
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    monkeypatch.setenv("STORE_COMP_ACCOUNTS", "1")
    me = client.get("/api/me", headers=shop).json()
    assert "board" not in me and me["features"] == {"collection": True, "store": True}
    assert not any(".board." in p for p in me["products"])      # no gift of one either
    assert "boards" not in client.get("/api/auth/config").json()
    assert _put(client, shop, board="classic").status_code == 404
    monkeypatch.delenv("STORE_COMP_ACCOUNTS")
    refused = _buy(client, shop, chain)
    # not a permanent refusal: a purchase stays with the App Store until the switch is on
    assert (refused.status_code, refused.json()["detail"]) == (400, "unknown_product")
    assert accounts_on.STORE.owned_products(1) == frozenset()


def test_turning_the_switch_off_hides_a_bought_board_and_on_again_brings_it_back(
        accounts_on, client, shop, chain, on, monkeypatch):  # noqa: F811
    assert _buy(client, shop, chain).status_code == 200
    assert client.post("/api/store/verify", json={"jws": chain.sign(_txn(
        transactionId="7", originalTransactionId="7"))}, headers=shop).status_code == 200      # and a companion
    shown = _put(client, shop, board="newyear").json()
    assert shown["board"] == "newyear" and NEWYEAR in shown["purchased_on"]
    monkeypatch.delenv("BOARDS_ACCESS")
    hidden = client.get("/api/me", headers=shop)
    assert "board" not in hidden.text and NEWYEAR not in hidden.text
    assert hidden.json()["products"] == list(hidden.json()["purchased_on"]) == ["com.jerryyu.shengji.companion.lamb"]
    # any other answer that carries the account says as little
    assert "board" not in client.put("/api/me/look", json={"companions": "off"}, headers=shop).text
    assert NEWYEAR in accounts_on.STORE.owned_products(1) and accounts_on.STORE.user(1)["board"] == "newyear"
    monkeypatch.setenv("BOARDS_ACCESS", "1")
    back = client.get("/api/me", headers=shop).json()
    assert (back["board"], back["purchased_on"]) == ("newyear", shown["purchased_on"])


def test_the_switch_lists_accounts_or_turns_on_for_all(accounts_on, monkeypatch):  # noqa: F811
    a = accounts_on
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    monkeypatch.setenv("BOARDS_ACCESS", "2, x,")
    assert [a.boards_for(u) for u in (1, 2, None)] == [False, True, False]
    assert not boards.boards_enabled()
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    assert a.boards_for(1) and boards.boards_enabled() and not a.boards_for(None)
    # never for an account the Collection is off for
    monkeypatch.delenv("COLLECTION_ENABLED")
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "2")
    assert not a.boards_for(1) and a.boards_for(2)


def test_guests_are_told_only_once_the_boards_are_on_for_everyone(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    monkeypatch.setenv("BOARDS_ACCESS", "1")
    assert "boards" not in client.get("/api/auth/config").json()
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    assert client.get("/api/auth/config").json()["boards"] is True


def test_a_choice_is_checked_and_stored(accounts_on, client, shop, on):  # noqa: F811
    me = client.get("/api/me", headers=shop).json()
    assert me["board"] == "classic" and me["features"]["boards"] is True
    assert client.put("/api/me/look", json={"board": "classic"}).status_code == 401
    for bad in ("goat", "", "teahouse"):        # unknown, empty, coming soon
        assert _put(client, shop, board=bad).status_code == 400
    assert _put(client, shop, board="newyear").status_code == 403
    assert accounts_on.STORE.user(1)["board"] is None
    kept = _put(client, shop, board="classic").json()
    assert kept["board"] == "classic" and kept["look"] == me["look"]
    # a refused board stores nothing of the look sent with it
    assert _put(client, shop, board="newyear", look="tractor/green").status_code == 403
    assert client.get("/api/me", headers=shop).json()["look"] == me["look"]


def test_buy_use_refund_and_reversal(accounts_on, client, shop, chain, on):  # noqa: F811
    assert NEWYEAR in _buy(client, shop, chain).json()["products"]
    assert _put(client, shop, board="newyear").json()["board"] == "newyear"
    assert _put(client, shop, board="market").status_code == 403       # one product, one board
    look = accounts_on.account_look(1)
    refunded = _txn(productId=NEWYEAR, revocationDate=int(time.time() * 1000), revocationReason=0)
    assert client.post("/api/store/notify", json=_notification(chain, "REFUND", refunded)).status_code == 200
    me = client.get("/api/me", headers=shop).json()
    assert me["board"] == "classic" and NEWYEAR not in me["products"]
    assert accounts_on.STORE.user(1)["board"] is None
    assert accounts_on.account_look(1) == look                          # the companion stays
    back = _notification(chain, "REFUND_REVERSED", _txn(productId=NEWYEAR))
    assert client.post("/api/store/notify", json=back).status_code == 200
    assert _put(client, shop, board="newyear").json()["board"] == "newyear"


def test_a_restore_on_a_new_account_brings_the_board(accounts_on, client, shop, chain, on):  # noqa: F811
    assert _buy(client, shop, chain).status_code == 200
    store = accounts_on.STORE
    other = store.upsert_user(_claims(sub="s2", email="b@example.com", name="B"))["id"]
    assert store.delete_user(1)
    txn = {"product_id": NEWYEAR, "original_transaction_id": "2000000111", "transaction_id": "2000000111",
           "environment": "Sandbox", "storefront": "USA", "purchased_at": 1.0}
    assert store.claim_entitlement(other, txn) == "granted"
    assert boards.shown_board("newyear", store.owned_products(other)) == "newyear"


def test_a_gift_account_owns_every_sold_board(accounts_on, client, shop, on, monkeypatch):  # noqa: F811
    monkeypatch.setenv("STORE_COMP_ACCOUNTS", "1")
    me = client.get("/api/me", headers=shop).json()
    assert set(boards.BOARD_PRODUCTS.values()) <= set(me["products"]) and me["products"] == me["gifts"]
    assert _put(client, shop, board="koi").json()["board"] == "koi"


@pytest.mark.parametrize("stored", ["newyear", "teahouse", "a-later-board", None, 3])
def test_a_stored_board_not_owned_or_not_offered_draws_classic(stored):
    assert boards.shown_board(stored, frozenset()) == "classic"


def test_no_other_player_is_ever_sent_a_board(accounts_on, client, shop, on, monkeypatch):  # noqa: F811
    from shengji.api import ratings
    from shengji.api import server as srv

    monkeypatch.setenv("STORE_COMP_ACCOUNTS", "1")
    assert _put(client, shop, board="koi").status_code == 200

    def silent(payload) -> None:
        text = json.dumps(payload, default=str)
        assert '"board"' not in text and "koi" not in text, text

    with client.websocket_connect("/ws", headers=shop) as own:
        own.send_json({"type": "create_room"})
        room = _drain(own, "room")
        silent(room)
        silent(_drain(own, "state"))
        silent(srv.room_table_frame(srv.rooms[room["room"]], 0))
    row = accounts_on.STORE.user(1)
    assert "koi" not in accounts_on.shown_look(row, accounts_on.STORE.owned_products(1))
    silent(ratings.leaderboard(accounts_on.STORE, "all", 1)["me"])


def test_the_migration_adds_the_column_once_and_chooses_nothing(accounts_on, tmp_path):  # noqa: F811
    path = tmp_path / "old" / "accounts.sqlite3"
    path.parent.mkdir()
    with accounts_sqlite(path) as db:
        db.executescript(V1_SCHEMA)
    store = accounts_on.Store(path)
    assert store.schema_version() == len(accounts_on.SCHEMA)
    assert store.user(1)["board"] is None
    with accounts_sqlite(path) as db:
        db.row_factory = accounts_on.sqlite3.Row
        accounts_on._migrate_v16(db)
    assert _columns(path, "users").count("board") == 1


def test_a_round_of_widget_taps_keeps_only_its_counts():
    event = {"e": "board_round", "t": 5, "board": "newyear", "top": 2, "right": 3, "floor": 0, "left": 900, "room": "ABCD"}
    assert telemetry.clean_event(event) == {
        "e": "board_round", "t": 5, "board": "newyear", "top": 2, "right": 3, "floor": 0}
    assert telemetry.clean_event({"e": "board_round", "board": "goat", "right": 1}) is None
    for tap in ("board_use", "board_tile"):
        assert telemetry.clean_event({"e": "tap", "id": tap}) is not None
