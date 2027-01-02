"""The table boards (``shengji.api.boards``): their one switch, the choice
stored on the account, what owning one takes, purchase and refund, and that
a table is told of one only by its player's ring (``test_rings.py``)."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

from shengji.api import accounts, boards, telemetry
from tests.test_accounts import (  # noqa: F401
    _claims, _columns, _session_cookie, accounts_on, accounts_sqlite, keypair)
from tests.test_purchases import _notification, _txn, chain, shop  # noqa: F401
from tests.test_server_ws import _drain, client  # noqa: F401

NEWYEAR = "com.jerryyu.shengji.board.newyear"
WEB = Path(__file__).resolve().parents[2] / "web"
REGISTRY = WEB / "src" / "boards" / "registry.ts"
STOREKIT = WEB / "ios" / "App" / "App" / "Store.storekit"


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("BOARDS_ACCESS", "1")


def _put(client, session, **body):  # noqa: F811
    return client.put("/api/me/look", json=body, headers=session)


def _buy(client, session, chain, product=NEWYEAR, **over):  # noqa: F811
    return client.post("/api/store/verify", json={"jws": chain.sign(_txn(productId=product, **over)),
                                                  "storefront": "USA"}, headers=session)


def test_the_web_registry_lists_the_same_boards_and_products():
    text = REGISTRY.read_text()
    assert dict(re.findall(r'\{ id: "([a-z]+)", sale: "([a-z]+)", names: ', text)) == boards.BOARDS
    assert f"`{boards.PRODUCT_PREFIX}${{PRODUCT_NAMES[b.id] ?? b.id}}`" in text
    named = re.search(r"const PRODUCT_NAMES: .* = \{ (.+) \};", text)
    assert named and dict(re.findall(r'([a-z]+): "([a-z]+)"', named[1])) == boards.PRODUCT_NAMES
    assert {"parlour": "com.jerryyu.shengji.board.winter",
            **{b: f"com.jerryyu.shengji.board.{b}" for b in ("newyear", "market", "koi")}} == boards.BOARD_PRODUCTS
    assert frozenset(boards.BOARDS) == telemetry.BOARD_IDS


def test_the_apps_local_store_sells_what_the_server_does():
    """Xcode's StoreKit file, which the app buys from in a simulator: every
    product the server grants and no other, each inside the App Store's
    limits, and a board named as the Collection names it."""
    products = {p["productID"]: p for p in json.loads(STOREKIT.read_text())["products"]}
    assert set(products) == {*accounts.COMPANION_PRODUCTS.values(), *boards.BOARD_PRODUCTS.values()}
    assert len({p["internalID"] for p in products.values()}) == len(products)
    for p in products.values():
        assert (p["type"], p["familyShareable"]) == ("NonConsumable", False)
        assert all(len(x["displayName"]) <= 30 and len(x["description"]) <= 45 for x in p["localizations"])
    listed = {b: (en, zh, hant) for b, en, zh, hant in re.findall(
        r'\{ id: "([a-z]+)", .*?names: \{ en: "(.+?)", zh: "(.+?)", hant: "(.+?)" \}', REGISTRY.read_text())}
    for board, product in boards.BOARD_PRODUCTS.items():
        names = {x["locale"]: x["displayName"] for x in products[product]["localizations"]}
        assert (names["en_US"], names["zh_Hans"], names["zh_Hant"]) == listed[board]


@pytest.mark.parametrize("board", boards.BOARD_PRODUCTS)
def test_each_board_is_bought_put_in_use_and_refunded(board, accounts_on, client, shop, chain, on):  # noqa: F811
    product = boards.BOARD_PRODUCTS[board]
    assert _put(client, shop, board=board).status_code == 403
    assert product in _buy(client, shop, chain, product).json()["products"]
    assert _put(client, shop, board=board).json()["board"] == board
    refunded = _txn(productId=product, revocationDate=int(time.time() * 1000), revocationReason=0)
    assert client.post("/api/store/notify", json=_notification(chain, "REFUND", refunded)).status_code == 200
    me = client.get("/api/me", headers=shop).json()
    assert me["board"] == "classic" and product not in me["products"]
    assert accounts_on.STORE.owned_products(1) == frozenset()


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
    assert not {"boards", "classic"} & set(client.get("/api/auth/config").json())
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    assert client.get("/api/auth/config").json()["boards"] is True
    monkeypatch.setenv("BOARDS_ACCESS", "classic, 7")
    config = client.get("/api/auth/config").json()
    assert config["classic"] is True and "boards" not in config
    assert boards.boards_listed(7) and not boards.boards_listed(8)


@pytest.mark.parametrize("value, account, guest", [("", False, False), ("all", True, True), ("7, 1", True, False), ("7", False, False), ("None", False, False)])
def test_the_sounds_have_a_switch_of_their_own_and_show_nobody_a_board(
        accounts_on, client, shop, monkeypatch, value, account, guest):  # noqa: F811
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    monkeypatch.delenv("BOARDS_ACCESS", raising=False)
    monkeypatch.setenv("BOARD_SOUNDS", value)
    config, features = client.get("/api/auth/config").json(), client.get("/api/me", headers=shop).json()["features"]
    assert (features.get("sounds") is True, config.get("sounds") is True) == (account, guest)
    assert not {"boards", "classic"} & {*config, *features}


IPHONE = "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 ShengjiApp/"


@pytest.fixture
def in_the_new_app(monkeypatch):
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    monkeypatch.setenv("BOARDS_ACCESS", "9,classic,app:1.0.7")
    monkeypatch.setattr(boards, "app_accounts", set())


@pytest.mark.parametrize("agent, covered", [
    (IPHONE + "1.0.7", True), (IPHONE + "1.0.10", True), (IPHONE + "1.1", True), (IPHONE + "2.0.0", True),
    (IPHONE + "1.0.5", False), (IPHONE + "1.0", False), (IPHONE + "1.0.7beta", False), ("Mozilla/5.0 Safari", False), (None, False)])
def test_the_switch_covers_an_app_from_a_version_up(in_the_new_app, monkeypatch, agent, covered):
    assert boards.app_covered(agent) is covered
    boards.saw_app(5, agent)
    boards.saw_app(None, agent)
    assert boards.boards_listed(5) is covered and boards.boards_listed(9) and not boards.boards_listed(6)
    assert not boards.boards_enabled() and boards.classic_enabled()
    for off in ("", "9,classic", "app:", "app:x", "app:1"):
        monkeypatch.setenv("BOARDS_ACCESS", off)
        assert not boards.app_covered(agent) and not boards.boards_listed(5)


def test_a_reviewer_in_the_new_app_sees_and_buys_a_board_and_nobody_else_is_told(
        accounts_on, client, shop, chain, in_the_new_app):  # noqa: F811
    """App Review's way: a guest, then signed in, in the submitted version, with the account on no list."""
    new, old = ({"user-agent": IPHONE + v} for v in ("1.0.7", "1.0.5"))
    assert client.get("/api/auth/config", headers=new).json()["boards"] is True
    for other in (old, {}):
        assert "boards" not in client.get("/api/auth/config", headers=other).json()
        me = client.get("/api/me", headers={**shop, **other}).json()
        assert "board" not in me and "boards" not in me["features"]
    assert _buy(client, shop, chain).status_code == 400
    me = client.get("/api/me", headers={**shop, **new}).json()
    assert me["board"] == "classic" and me["features"]["boards"] is True and me["features"]["store"] is True
    assert NEWYEAR in _buy(client, {**shop, **new}, chain).json()["products"]
    assert _put(client, {**shop, **new}, board="newyear").json()["board"] == "newyear"


@pytest.mark.parametrize("board", ["newyear", "market", "koi"])
def test_board_purchase_and_equip_can_each_be_first_after_restart(
        accounts_on, client, shop, chain, in_the_new_app, board):  # noqa: F811
    app = {**shop, "user-agent": IPHONE + "1.0.7"}
    old = {**shop, "user-agent": IPHONE + "1.0.5"}
    product = boards.BOARD_PRODUCTS[board]
    assert client.get("/api/me", headers=app).json()["features"]["boards"]
    # The sheet can stay open while the server restarts.
    boards.app_accounts.clear()
    assert _buy(client, old, chain, product).status_code == 400
    bought = _buy(client, app, chain, product)
    assert bought.status_code == 200 and product in bought.json()["products"]
    boards.app_accounts.clear()
    assert _put(client, old, board=board).status_code == 404
    assert _put(client, app, board=board).json()["board"] == board


def test_a_socket_of_the_new_app_shows_its_account_the_boards_again_after_a_restart(
        accounts_on, client, shop, in_the_new_app):  # noqa: F811
    for agent, covered in (("1.0.5", False), ("1.0.7", True)):
        with client.websocket_connect("/ws?heartbeat=1", headers={**shop, "user-agent": IPHONE + agent}) as ws:
            ws.receive_json()
            ws.send_json({"type": "ping", "nonce": 1})
            while ws.receive_json()["type"] != "pong":
                pass
        assert accounts_on.boards_for(1) is covered


def test_winter_pines_is_coming_to_everyone_the_switch_does_not_list_by_id(
        accounts_on, client, shop, chain, in_the_new_app, monkeypatch):  # noqa: F811
    """Neither free nor for sale, in the app the switch covers and at ``all``; a charge that arrives still counts."""
    app = {**shop, "user-agent": IPHONE + "1.0.7"}
    assert "boards_soon" not in client.get("/api/me", headers=shop).text       # not shown the boards: told nothing
    for switch in ("9,classic,app:1.0.7", "all"):
        monkeypatch.setenv("BOARDS_ACCESS", switch)
        me = client.get("/api/me", headers=app).json()
        assert (me["features"]["boards"], me["boards_soon"], me["products"]) == (True, ["parlour"], [])
        assert _put(client, app, board="parlour").status_code == 403
    monkeypatch.setenv("BOARDS_ACCESS", "1,app:1.0.7")
    assert "boards_soon" not in client.get("/api/me", headers=app).json()
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    bought = _buy(client, app, chain, boards.BOARD_PRODUCTS["parlour"]).json()
    assert "boards_soon" not in bought and _put(client, app, board="parlour").json()["board"] == "parlour"


SHOWN_AS_COMING = "9,classic,app:1.0.7,soon:all"


def test_everyone_may_be_shown_the_boards_with_every_sold_one_as_coming(
        accounts_on, client, shop, chain, in_the_new_app, monkeypatch):  # noqa: F811
    everything = ["parlour", "newyear", "market", "koi"]
    new = {"user-agent": IPHONE + "1.0.7"}
    covered = client.get("/api/auth/config", headers=new).json()
    monkeypatch.setenv("BOARDS_ACCESS", SHOWN_AS_COMING)
    for other in ({}, {"user-agent": IPHONE + "1.0.5"}):
        config = client.get("/api/auth/config", headers=other).json()
        assert (config["boards"], config["boards_soon"]) == (True, everything)
        me = client.get("/api/me", headers={**shop, **other}).json()
        assert (me["board"], me["features"]["boards"], me["boards_soon"]) == ("classic", True, everything)
        assert "gift_preview" not in me and "boards_preview" not in me
    assert _put(client, shop, board="newyear").status_code == 403
    assert not {"teahouse", "moon", "inkwash"} & set(client.get("/api/me", headers=shop).text.replace('"', " ").split())
    # one Apple has charged for, or that was given, is owned all the same
    bought = _buy(client, shop, chain).json()
    assert NEWYEAR in bought["products"] and bought["boards_soon"] == ["parlour", "market", "koi"]
    # App Review's app, and an account listed by id, are answered as without it
    assert client.get("/api/auth/config", headers=new).json() == covered
    assert client.get("/api/me", headers={**shop, **new}).json()["boards_soon"] == ["parlour"]
    assert boards.held_back(9, (), held=True) == []


def test_the_winter_gift_reaches_an_account_shown_the_boards_as_coming(
        accounts_on, client, shop, in_the_new_app, monkeypatch):  # noqa: F811
    monkeypatch.setenv("BOARDS_ACCESS", SHOWN_AS_COMING)
    monkeypatch.setenv("WINTER_GIFT_AT", "2099-01-01T00:00:00Z")
    monkeypatch.setenv("WINTER_GIFT_FROM", "2026-01-02T03:04:05Z")
    old = {**shop, "user-agent": IPHONE + "1.0.5"}
    me = client.get("/api/me", headers=old).json()
    assert (me["gift_waiting"], me["boards_soon"]) == ("parlour", ["newyear", "market", "koi"])
    assert _put(client, old, board="parlour").json()["board"] == "parlour"
    # in the app under review, a new account is not offered Winter Pines before the sale's own moment
    new = client.get("/api/auth/config", headers={"user-agent": IPHONE + "1.0.7"}).json()
    assert new["boards_soon"] == ["parlour"]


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


BEING_MADE = ("teahouse", "moon", "inkwash")
# a companion's colour is called moon too, as part of a longer id
THEIR_NAMES = re.compile(r'"(?:teahouse|moon|inkwash)"|board\.(?:teahouse|moon|inkwash)|teahouse|moon rooftop|ink.?wash|boards_preview|茶|中秋|水墨', re.IGNORECASE)


@pytest.mark.parametrize("access", ["", "1", "1,classic,app:1.0.7", "app:1.0.7", "all", "inkwash", "inkwash:", "inkwash:2,1", "2:inkwash,1"])
@pytest.mark.parametrize("agent", ["Mozilla/5.0 Safari", "Mozilla/5.0 (iPhone) ShengjiApp/1.0.6", "Mozilla/5.0 (iPhone) ShengjiApp/1.0.7"])
def test_a_board_being_made_is_told_to_nobody_until_the_switch_gives_it(
        accounts_on, client, shop, monkeypatch, access, agent):  # noqa: F811
    """Every answer that speaks of boards, to a guest and an account, with one
    of the three stored as the account's choice and every sold board its own."""
    from shengji.api import rings

    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    monkeypatch.setenv("BOARDS_ACCESS", access)
    monkeypatch.setenv("STORE_COMP_ACCOUNTS", "1")
    monkeypatch.setattr(boards, "app_accounts", set())
    who = {**shop, "user-agent": agent}
    shown = access == "all" or "1" in access.split(",") or ("app:" in access and agent.endswith("1.0.7"))
    for board in BEING_MADE:
        accounts_on.STORE.set_board(1, board)
        me = client.get("/api/me", headers=who)
        assert me.json().get("board") == ("classic" if shown else None)
        refused = _put(client, who, board=board)
        assert refused.status_code == (400 if shown else 404)
        assert rings.account_ring(1) is None
        with client.websocket_connect("/ws", headers=who) as ws:
            ws.send_json({"type": "create_room"})
            frame = _drain(ws, "state")
        everything = [me, refused, client.get("/api/auth/config", headers={"user-agent": agent}), client.get("/api/leaderboard", headers=who)]
        text = "\n".join([*(r.text for r in everything), json.dumps(frame, default=str, ensure_ascii=False)])
        assert not THEIR_NAMES.search(text), text


def test_a_board_being_made_is_no_product(accounts_on, client, shop, chain, monkeypatch):  # noqa: F811
    """The products the server grants, the app asks Apple for and Xcode's
    store lists are the four boards on sale, whatever the switch says."""
    monkeypatch.setenv("BOARDS_ACCESS", "1,teahouse:1,moon:1,inkwash:1")
    assert not boards.RINGS & set(BEING_MADE)
    for board in BEING_MADE:
        assert boards.BOARDS[board] == "soon" and board not in boards.BOARD_PRODUCTS
        assert _buy(client, shop, chain, boards.PRODUCT_PREFIX + board).status_code != 200
        assert f"board.{board}" not in STOREKIT.read_text()


def test_the_switch_gives_one_account_one_board_being_made(accounts_on, client, shop, monkeypatch):  # noqa: F811
    monkeypatch.setenv("BOARDS_ACCESS", "all,inkwash:1,moon:2")
    assert boards.boards_enabled() and [boards.previews(u) for u in (1, 2, 3, None)] == [["inkwash"], ["moon"], [], []]
    me = client.get("/api/me", headers=shop).json()
    assert (me["boards_preview"], me["board"]) == (["inkwash"], "classic")
    assert [_put(client, shop, board=b).status_code for b in ("moon", "teahouse", "koi")] == [400, 400, 403]
    used = _put(client, shop, board="inkwash").json()
    assert (used["board"], used["products"]) == ("inkwash", me["products"])
    from shengji.api import rings
    assert rings.account_ring(1) is None                    # nobody at the table is told of it
    monkeypatch.setenv("BOARDS_ACCESS", "inkwash:1")        # gives a board, not the boards
    assert not {"board", "boards_preview"} & set(client.get("/api/me", headers=shop).json())
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    back = client.get("/api/me", headers=shop).json()
    assert back["board"] == "classic" and "boards_preview" not in back


def test_the_table_is_sent_a_boards_ring_and_nothing_else_of_it(accounts_on, client, shop, on, monkeypatch):  # noqa: F811
    from shengji.api import ratings
    from shengji.api import server as srv

    monkeypatch.setenv("STORE_COMP_ACCOUNTS", "1")
    assert _put(client, shop, board="koi").status_code == 200

    def silent(payload) -> None:
        text = json.dumps(payload, default=str)
        assert '"board"' not in text and "koi" not in text, text

    def only_a_ring(state) -> None:
        assert state["players"][0].pop("ring") == "koi"
        silent(state)

    with client.websocket_connect("/ws", headers=shop) as own:
        own.send_json({"type": "create_room"})
        room = _drain(own, "room")
        silent(room)
        only_a_ring(_drain(own, "state"))
        silent(srv.room_table_frame(srv.rooms[room["room"]], 0))
    row = accounts_on.STORE.user(1)
    assert "koi" not in accounts_on.shown_look(row, accounts_on.STORE.owned_products(1))
    silent(ratings.leaderboard(accounts_on.STORE, "all", 1)["me"])


V15 = 15


def _rows(path, *tables: str) -> dict[str, list]:
    with accounts_sqlite(path) as db:
        return {t: db.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall() for t in tables}


@pytest.fixture
def v15(accounts_on, tmp_path, monkeypatch):  # noqa: F811
    """A database made and used by the schema's first fifteen versions alone:
    two accounts, a look, a purchase and a session. The path."""
    path = tmp_path / "v15" / "accounts.sqlite3"
    path.parent.mkdir()
    with monkeypatch.context() as old:
        old.setattr(accounts_on, "SCHEMA", accounts_on.SCHEMA[:V15])
        store = accounts_on.Store(path)
        for sub in ("one", "two"):
            store.upsert_user(_claims(sub=sub, email=f"{sub}@example.com"))
        store.set_look(1, "bun", "taro", now=5.0)
        store.create_session(1)
        assert store.claim_entitlement(1, _entitlement(NEWYEAR)) == "granted"
        assert store.schema_version() == V15
    assert "board" not in _columns(path, "users")
    return path


def _entitlement(product: str, original: str = "9") -> dict:
    return {"product_id": product, "original_transaction_id": original, "transaction_id": original,
            "environment": "Sandbox", "storefront": "USA", "purchased_at": 1.0}


def test_a_v15_database_gains_the_board_and_loses_nothing(accounts_on, v15):  # noqa: F811
    a = accounts_on
    kept = ("sessions", "entitlements", "look_uses", "play_days", "round_credits", "store_tokens")
    before = _rows(v15, "users", *kept)
    store = a.Store(v15)
    assert a.SCHEMA[V15] is a._migrate_v16
    assert store.schema_version() == len(a.SCHEMA) > V15
    after = _rows(v15, "users", *kept)
    assert after["users"] == [(*row, None, None, 1000.0, 0) for row in before["users"]]    # new columns, at the end
    after["entitlements"] = [row[:-1] for row in after["entitlements"] if row[-1] is None]       # one more, there too
    assert {t: after[t] for t in kept} == {t: before[t] for t in kept}
    # the copy taken first is the database as it stood
    backup = store.backup_path(V15)
    assert _rows(backup, "users", *kept) == before and "board" not in _columns(backup, "users")
    with accounts_sqlite(backup) as db:
        assert db.execute("SELECT version FROM schema_version").fetchall() == [(V15,)]


def test_the_board_migration_reruns_and_keeps_a_choice(accounts_on, v15):  # noqa: F811
    a = accounts_on
    a.Store(v15).set_board(1, "newyear")
    # a file whose version was written back, as by a restore of that table alone
    with accounts_sqlite(v15) as db:
        db.execute("UPDATE schema_version SET version = ?", (V15,))
        db.commit()
    again = a.Store(v15)
    assert again.schema_version() == len(a.SCHEMA)
    assert _columns(v15, "users").count("board") == 1
    assert (again.user(1)["board"], again.user(2)["board"]) == ("newyear", None)


def test_the_previous_schema_opens_and_uses_a_newer_file_and_the_choice_survives(
        accounts_on, v15, monkeypatch):  # noqa: F811
    """A rollback by image: code that knows fifteen versions, on a file at sixteen."""
    a = accounts_on
    newer = len(a.SCHEMA)
    a.Store(v15).set_board(1, "newyear")
    with monkeypatch.context() as old:
        old.setattr(a, "SCHEMA", a.SCHEMA[:V15])
        store = a.Store(v15)
        assert store.schema_version() == newer                      # nothing runs, and nothing is written back
        third = store.upsert_user(_claims(sub="three", email="three@example.com"))["id"]
        store.upsert_user(_claims(sub="one", email="one@example.com"))
        store.set_look(1, "chick", "ink")
        assert store.claim_entitlement(third, _entitlement("com.jerryyu.shengji.companion.lamb", "10")) == "granted"
        assert store.delete_user(2)
    store = a.Store(v15)
    assert store.schema_version() == newer
    assert (store.user(1)["board"], store.user(1)["look_companion"]) == ("newyear", "chick")
    assert store.user(third)["board"] is None and store.user(2) is None


def test_a_round_of_widget_taps_keeps_only_its_counts():
    event = {"e": "board_round", "t": 5, "board": "newyear", "top": 2, "right": 3, "floor": 0, "left": 900, "room": "ABCD"}
    assert telemetry.clean_event(event) == {
        "e": "board_round", "t": 5, "board": "newyear", "top": 2, "right": 3, "floor": 0}
    assert telemetry.clean_event({"e": "board_round", "board": "goat", "right": 1}) is None
    for tap in ("board_use", "board_tile"):
        assert telemetry.clean_event({"e": "tap", "id": tap}) is not None
