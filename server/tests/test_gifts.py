"""Winter Pines given to every account made before ``WINTER_GIFT_AT``
(``shengji.api.gifts``): who is given it and when, that nothing takes it back,
that it follows a linked account, that it is shown once, and that it is
never a purchase."""
from __future__ import annotations

import logging
import time
from contextlib import closing
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from shengji.api import accounts, boards, gifts
from tests.test_accounts import _claims, _session_cookie, accounts_on, accounts_sqlite, keypair  # noqa: F401
from tests.test_purchases import _notification, _txn, chain, shop  # noqa: F401
from tests.test_server_ws import _drain, client  # noqa: F401

WINTER = "com.jerryyu.shengji.board.winter"
AT = "2026-01-02T03:04:05Z"
T = 1767323045
LATER, T_LATER = "2026-03-01T00:00:00Z", 1772323200
FUTURE = "2099-01-01T00:00:00Z"
TXN = {"product_id": WINTER, "original_transaction_id": "9", "transaction_id": "9",
       "environment": "Sandbox", "storefront": "USA", "purchased_at": 1.0}


@pytest.fixture
def store(accounts_on, monkeypatch):  # noqa: F811
    monkeypatch.delenv("WINTER_GIFT_AT", raising=False)
    return accounts_on.STORE


def _made(store, at: float, sub: str = "s") -> int:
    return store.upsert_user(_claims(sub=sub, email=f"{sub}@example.com"), now=at)["id"]


def _again(store) -> accounts.Store:
    """The same database opened by another process."""
    return accounts.Store(store.path)


def _shown(store, user_id: int) -> bool:
    return store.gift_shown(store.user(user_id), gifts.gift_id(store.user(user_id), WINTER), now=7.0)


def _link(store, device: int, provider_sub: str) -> dict:
    return store.link_provider(device, "google", provider_sub, {}, confirm=True)


def _set_created(store, user_id: int, at: int) -> None:
    with accounts_sqlite(store.path) as db:
        db.execute("UPDATE users SET created_at = ? WHERE id = ?", (at, user_id))
        db.commit()


# ------------------------------------------------------------ who, and when
def test_accounts_made_before_the_moment_and_no_others(store, monkeypatch):
    ids = [_made(store, T + d, f"s{d}") for d in (-86400, -1, 0, 1)]
    ids.append(store.create_device_user("d" * 43, now=T - 1)["id"])
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert [WINTER in store.owned_products(i) for i in ids] == [True, True, False, False, True]
    assert store.owned_by(ids) == {ids[0]: {WINTER}, ids[1]: {WINTER}, ids[4]: {WINTER}}
    assert store.owned_products(ids[0], environments=()) == {WINTER}


@pytest.mark.parametrize("raw", [
    None, "", " ", FUTURE, "2026-01-02", "2026-01-02T03:04:05", "2026-01-02T03:04:05+00:00", "2026-1-2T03:04:05Z",
    " 2026-01-02T03:04:05Z", "2026-01-02 03:04:05Z", "2026-13-02T03:04:05Z", str(T), "1"])
def test_unset_malformed_or_still_to_come_gives_nothing(store, monkeypatch, raw):
    user = _made(store, 1000)
    if raw is not None:
        monkeypatch.setenv("WINTER_GIFT_AT", raw)
    assert store.owned_products(user) == frozenset() and store.given_products(user) == {}


# ---------------------------------------------------- opened before the moment
def test_the_gift_opened_early_reaches_everyone_made_before_the_moment(store, monkeypatch):
    now = int(time.time())
    moment = now + 3600
    at = datetime.fromtimestamp(moment, UTC).strftime(gifts.GIFT_FORMAT)
    old, new, late = (_made(store, t, f"e{t}") for t in (T, now, moment))
    monkeypatch.setenv("WINTER_GIFT_AT", at)
    monkeypatch.setenv("WINTER_GIFT_FROM", at)
    assert not any(WINTER in _again(store).owned_products(i) for i in (old, new, late))
    monkeypatch.setenv("WINTER_GIFT_FROM", AT)
    assert [WINTER in _again(store).owned_products(i) for i in (old, new, late)] == [True, True, False]
    # and the sale has not moved with it
    assert not gifts.on_sale({"created_at": now}) and not gifts.on_sale({"created_at": moment})
    monkeypatch.setattr(gifts.time, "time", lambda: moment + 1.0)
    assert gifts.on_sale({"created_at": moment}) and not gifts.on_sale({"created_at": now})


@pytest.mark.parametrize("opens, given", [("", False), ("christmas", False), (FUTURE, False), (AT, True)])
def test_the_opening_does_nothing_alone_or_malformed_and_never_delays(store, monkeypatch, opens, given):
    one = _made(store, T - 1)
    monkeypatch.setenv("WINTER_GIFT_FROM", opens)
    assert _again(store).owned_products(one) == frozenset()          # no moment, no gift
    monkeypatch.setenv("WINTER_GIFT_AT", "2098-01-01T00:00:00Z")
    assert (WINTER in _again(store).owned_products(one)) is given
    monkeypatch.setenv("WINTER_GIFT_AT", AT)                         # passed: given whatever the opening says
    assert WINTER in _again(store).owned_products(one)


def test_a_malformed_setting_is_logged_once(store, monkeypatch, caplog):
    monkeypatch.setenv("WINTER_GIFT_AT", "25 December")
    with caplog.at_level(logging.WARNING, logger="shengji.api.gifts"):
        for _ in range(3):
            assert not gifts.on_sale({"created_at": 1})
    assert len(caplog.records) == 1


def test_a_gift_outlives_the_setting(store, monkeypatch):
    early, between, late = (_made(store, t, f"s{t}") for t in (T - 1, T + 1, T_LATER))
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert WINTER in store.owned_products(early)
    monkeypatch.delenv("WINTER_GIFT_AT")
    for s in (store, _again(store)):
        assert [WINTER in s.owned_products(i) for i in (early, between, late)] == [True, False, False]
    monkeypatch.setenv("WINTER_GIFT_AT", FUTURE)
    assert WINTER in _again(store).owned_products(early)
    # moved earlier, it takes nothing back; moved later, it gives to those made since
    monkeypatch.setenv("WINTER_GIFT_AT", "2025-01-01T00:00:00Z")
    assert WINTER in store.owned_products(early)
    monkeypatch.setenv("WINTER_GIFT_AT", LATER)
    assert [WINTER in store.owned_products(i) for i in (early, between, late)] == [True, True, False]


def test_the_moment_passes_while_the_server_runs(store, monkeypatch):
    clock = [T - 0.5]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    user = _made(store, T - 100)
    assert store.owned_products(user) == frozenset()
    clock[0] = T
    assert store.owned_products(user) == {WINTER}
    # made in the last second before it, stored after it, however long after
    for n, late in enumerate((3, 86400)):
        clock[0] = T + late
        store.owned_products(user)
        straggler, newcomer = _made(store, T - 1, f"slow{n}"), _made(store, T + late, f"new{n}")
        assert store.owned_products(straggler) == {WINTER} and store.owned_products(newcomer) == frozenset()


def test_an_account_that_comes_back_a_year_later_is_given_it_then(store, monkeypatch):
    user = _made(store, T - 1)
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    monkeypatch.setattr(time, "time", lambda: T + 365 * 86400.0)
    assert store.owned_by([user]) == {user: {WINTER}} and store.given_products(user) == {WINTER: None}


def test_a_row_that_cannot_be_written_stops_nothing_and_is_tried_again(store, monkeypatch):
    user = _made(store, T - 1)
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    real = gifts.settle

    class Busy:
        """A connection whose writes find the database locked."""
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, *args):
            if sql.lstrip().startswith("INSERT"):
                raise accounts.sqlite3.OperationalError("database is locked")
            return self.conn.execute(sql, *args)

    monkeypatch.setattr(gifts, "settle", lambda conn, *a: real(Busy(conn), *a))
    assert store.owned_products(user) == frozenset() and not gifts.on_sale(store.user(user))
    monkeypatch.setattr(gifts, "settle", real)
    assert store.owned_products(user) == {WINTER}


def test_a_suspended_account_keeps_its_gift_and_a_deleted_one_leaves_none(store, monkeypatch):
    held, gone = _made(store, T - 1, "held"), _made(store, T - 1, "gone")
    store.set_suspended(held, True)
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert store.owned_products(gone) == {WINTER}
    assert store.delete_user(gone)
    assert store.given_products(gone) == {}
    # the same person again is an account made after the moment
    assert store.owned_products(_made(store, T + 9, "gone")) == frozenset()
    store.set_suspended(held, False)
    assert store.owned_products(held) == {WINTER}


# ------------------------------------------------------------ linked accounts
@pytest.mark.parametrize("device_at, target_at, kept", [
    (T - 5, T + 5, True), (T + 5, T - 5, True), (T - 5, T - 9, True), (T + 5, T + 9, False)])
@pytest.mark.parametrize("when", ["given, then linked", "linked, then given"])
def test_an_account_keeps_the_gift_either_of_the_two_had(store, monkeypatch, device_at, target_at, kept, when):
    device = store.create_device_user("d" * 43, now=device_at)["id"]
    target = _made(store, target_at, "google")
    if when == "given, then linked":
        monkeypatch.setenv("WINTER_GIFT_AT", AT)
    out = _link(store, device, "google")
    assert (out["outcome"], out["user"]["id"]) == ("merged", target)
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert (WINTER in store.owned_products(target)) is kept
    assert store.given_products(device) == {}
    monkeypatch.delenv("WINTER_GIFT_AT")
    assert (WINTER in _again(store).owned_products(target)) is kept


def test_a_link_into_an_account_already_looked_at_brings_the_gift(store, monkeypatch):
    """The older account is stored late and linked before anything read what it owns."""
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    target = _made(store, T + 5, "google")
    assert store.owned_products(target) == frozenset()
    device = store.create_device_user("d" * 43, now=T - 1)["id"]
    assert _link(store, device, "google")["outcome"] == "merged"
    later = _made(store, T + 9, "later")
    # written with the link: it needs neither another read nor the setting
    monkeypatch.delenv("WINTER_GIFT_AT")
    assert store.owned_products(target) == {WINTER} and store.owned_products(later) == frozenset()


def test_the_oldest_of_a_chain_of_linked_accounts_counts(store, monkeypatch):
    target = _made(store, T + 50, "google")
    for n, at in enumerate((T - 5, T + 20)):
        assert _link(store, store.create_device_user(f"{n}" * 43, now=at)["id"], "google")["outcome"] == "merged"
    assert store.user(target)["created_at"] == T + 50            # still when this account was made
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert store.owned_products(target) == {WINTER}


def test_a_device_account_that_signs_in_for_the_first_time_keeps_its_gift(store, monkeypatch):
    device = store.create_device_user("d" * 43, now=T - 1)["id"]
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert _link(store, device, "new")["outcome"] == "linked"
    assert store.owned_products(device) == {WINTER}


@pytest.mark.parametrize("seen_by", ["device", "target", None])
def test_a_gift_seen_on_either_linked_account_was_seen(store, monkeypatch, seen_by):
    pair = {"device": store.create_device_user("d" * 43, now=T - 5)["id"], "target": _made(store, T - 9, "google")}
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    if seen_by:
        assert _shown(store, pair[seen_by])
    _link(store, pair["device"], "google")
    assert store.given_products(pair["target"]) == {WINTER: 7.0 if seen_by else None}


# ------------------------------------------------------------ what the app is told
@pytest.fixture
def me(accounts_on, client, shop, monkeypatch):  # noqa: F811
    """Account 1, made before the moment and shown the boards; reads ``/api/me``."""
    monkeypatch.setenv("BOARDS_ACCESS", "1")
    monkeypatch.delenv("WINTER_GIFT_AT", raising=False)
    _set_created(accounts_on.STORE, 1, T - 1)
    return lambda session=shop: client.get("/api/me", headers=session).json()


def test_a_waiting_gift_is_owned_usable_and_shown_once_across_devices(
        accounts_on, client, shop, keypair, me, monkeypatch):  # noqa: F811
    before = me()
    assert "gift_waiting" not in before and WINTER not in before["products"]
    assert client.put("/api/me/look", json={"board": "parlour"}, headers=shop).status_code == 403
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    given = me()
    assert (given["gift_waiting"], given["products"], given["gifts"], given["purchased_on"]) == (
        "parlour", [WINTER], [WINTER], {})
    # those are the only fields that changed
    assert {k for k in given if given[k] != before.get(k)} == {"gift_waiting", "gift_id", "products", "gifts"}
    client.cookies.clear()
    other = {"cookie": _session_cookie(accounts_on, client, keypair[0])}
    client.cookies.clear()
    assert other != shop and me(other)["gift_waiting"] == "parlour"
    gift = {"gift": given["gift_id"]}
    assert client.post("/api/store/gift-seen", json=gift).status_code == 401
    monkeypatch.setattr(accounts_on.LIMITER, "limit", 0)       # it asks nothing of the sign-in limit
    answer = client.post("/api/store/gift-seen", json=gift, headers=shop)
    assert answer.status_code == 200 and "gift_waiting" not in answer.json()
    first = accounts_on.STORE.given_products(1)[WINTER]
    assert "gift_waiting" not in me(other) and me(other)["products"] == [WINTER]
    assert client.post("/api/store/gift-seen", json=gift, headers=other).json() == answer.json()
    assert accounts_on.STORE.given_products(1) == {WINTER: first}
    monkeypatch.delenv("WINTER_GIFT_AT")
    assert client.put("/api/me/look", json={"board": "parlour"}, headers=other).json()["board"] == "parlour"
    assert boards.seen_rings[1] == "parlour"


def test_a_word_about_another_accounts_gift_marks_nothing(accounts_on, client, shop, me, monkeypatch):  # noqa: F811
    """The page said Ann was shown hers after Kim signed in elsewhere: Kim's still waits, and so does Ann's word."""
    store = accounts_on.STORE
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    ann = _made(store, T - 9, "ann")
    assert store.owned_products(ann) == {WINTER}
    hers = gifts.gift_id(store.user(ann), WINTER)
    kims = me()["gift_id"]
    assert hers != kims
    for wrong in (hers, "", "x"):
        answer = client.post("/api/store/gift-seen", json={"gift": wrong}, headers=shop)
        assert (answer.status_code, answer.json()["detail"]) == (409, "other_gift")
    assert me()["gift_waiting"] == "parlour" and store.given_products(ann) == {WINTER: None}
    assert client.post("/api/store/gift-seen", headers=shop).status_code == 422
    assert client.post("/api/store/gift-seen", json={"gift": kims}, headers=shop).status_code == 200
    assert store.given_products(ann) == {WINTER: None}


def _buy(client, session, chain):  # noqa: F811
    return client.post("/api/store/verify", headers=session, json={
        "jws": chain.sign(_txn(productId=WINTER)), "storefront": "USA"})


def _refund(client, chain) -> int:  # noqa: F811
    txn = _txn(productId=WINTER, revocationDate=int(time.time() * 1000), revocationReason=0)
    return client.post("/api/store/notify", json=_notification(chain, "REFUND", txn)).status_code


def test_a_buyer_keeps_the_purchase_and_is_shown_no_gift(accounts_on, client, shop, chain, me, monkeypatch):  # noqa: F811
    assert _buy(client, shop, chain).status_code == 200
    assert client.put("/api/me/look", json={"board": "parlour"}, headers=shop).status_code == 200
    bought = client.get("/api/me", headers=shop).content
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert client.get("/api/me", headers=shop).content == bought
    assert set(me()["purchased_on"]) == {WINTER} and me()["gifts"] == []
    # refunded, it is still theirs as everyone's is: in use, its ring on, and nothing new to show
    assert _refund(client, chain) == 200
    after = me()
    assert (after["board"], after["products"], after["gifts"], after["purchased_on"]) == ("parlour", [WINTER], [WINTER], {})
    assert "gift_waiting" not in after and boards.seen_rings[1] == "parlour"
    with accounts_on.STORE._open() as conn:
        assert conn.execute("SELECT COUNT(*) FROM entitlements WHERE revoked_at IS NULL").fetchone()[0] == 0


@pytest.mark.parametrize("accepted, waits", [("Production", True), ("", True), ("Production,Sandbox", False)])
def test_only_a_purchase_that_counts_leaves_nothing_to_show(client, shop, chain, me, monkeypatch, accepted, waits):  # noqa: F811
    assert _buy(client, shop, chain).status_code == 200                 # in the Sandbox
    monkeypatch.setenv("STORE_ENVIRONMENTS", accepted)
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    told = me()
    assert (told.get("gift_waiting") == "parlour", told["gifts"] == [WINTER]) == (waits, waits)
    assert told["products"] == [WINTER] and (told["purchased_on"] == {}) is waits


def test_a_purchase_settled_after_the_gift_leaves_nothing_waiting(client, shop, chain, me, monkeypatch):  # noqa: F811
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert me()["gift_waiting"] == "parlour"
    assert "gift_waiting" not in _buy(client, shop, chain).json()
    assert set(me()["purchased_on"]) == {WINTER}


def test_a_refund_that_is_the_first_thing_after_the_moment_takes_nothing(
        accounts_on, client, shop, chain, me, monkeypatch):  # noqa: F811
    assert _buy(client, shop, chain).status_code == 200
    assert client.put("/api/me/look", json={"board": "parlour"}, headers=shop).status_code == 200
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert _refund(client, chain) == 200                 # before anything read what the account owns
    after = me()
    assert (after["board"], after["gifts"]) == ("parlour", [WINTER]) and "gift_waiting" not in after


def test_a_refund_of_winter_with_no_gift_takes_it_off(client, shop, chain, me):  # noqa: F811
    assert _buy(client, shop, chain).status_code == 200
    assert client.put("/api/me/look", json={"board": "parlour"}, headers=shop).status_code == 200
    assert _refund(client, chain) == 200
    assert (me()["board"], me()["products"]) == ("classic", []) and 1 not in boards.seen_rings


def test_a_gift_writes_no_purchase(store, monkeypatch):
    user = _made(store, T - 1)
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert store.owned_products(user) == {WINTER} and store.purchase_dates(user) == {}
    with store._open() as conn:
        assert conn.execute("SELECT COUNT(*) FROM entitlements").fetchone()[0] == 0


# ------------------------------------------------------------ the sale
def test_the_sale_opens_at_the_moment_with_no_restart(accounts_on, client, shop, chain, me, monkeypatch):  # noqa: F811
    store = accounts_on.STORE
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    _set_created(store, 1, T + 1)

    def held() -> bool:
        said = me().get("boards_soon")
        assert said in (None, ["parlour"])
        return said is not None

    assert held()                                   # unset
    for raw in ("soon", FUTURE):
        monkeypatch.setenv("WINTER_GIFT_AT", raw)
        assert held()
    real, clock = time.time, [T - 1.0]
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    monkeypatch.setattr(gifts, "time", SimpleNamespace(time=lambda: clock[0]))
    assert held()
    clock[0] = T
    assert not held() and time.time is real
    assert WINTER in _buy(client, shop, chain).json()["products"] and not held()


@pytest.mark.parametrize("switch", ["1", "2, 1", "1,app:1.0.7"])
def test_an_account_listed_by_id_can_buy_before_the_moment(client, shop, me, monkeypatch, switch):  # noqa: F811
    monkeypatch.setenv("BOARDS_ACCESS", switch)
    for raw in ("", FUTURE):
        monkeypatch.setenv("WINTER_GIFT_AT", raw)
        assert me()["features"]["boards"] is True and "boards_soon" not in me()


def test_the_new_app_shows_winter_as_coming_and_neither_free_nor_sold(client, shop, chain, me, monkeypatch):  # noqa: F811
    """``app:1.0.7`` shows the boards to an account on no list: with the gift unset, Winter alone is held back."""
    app = {"user-agent": "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 ShengjiApp/1.0.7"}
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    monkeypatch.setenv("BOARDS_ACCESS", "9,classic,app:1.0.7")
    monkeypatch.setattr(boards, "app_accounts", set())
    assert client.get("/api/auth/config", headers=app).json()["boards"] is True
    assert "boards" not in me()["features"] and "boards_soon" not in me()
    seen = me({**shop, **app})
    assert (seen["features"]["boards"], seen["boards_soon"], seen["products"]) == (True, ["parlour"], [])
    assert client.put("/api/me/look", json={"board": "parlour"}, headers={**shop, **app}).status_code == 403
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    given = me({**shop, **app})
    assert given["gift_waiting"] == "parlour" and "boards_soon" not in given
    assert client.put("/api/me/look", json={"board": "parlour"}, headers={**shop, **app}).json()["board"] == "parlour"
    # a server just started has met no app: the first word that it was shown is still taken
    boards.app_accounts.clear()
    gift = {"gift": given["gift_id"]}
    answer = client.post("/api/store/gift-seen", json=gift, headers={**shop, **app})
    assert answer.status_code == 200 and "gift_waiting" not in answer.json()
    boards.app_accounts.clear()
    assert client.post("/api/store/gift-seen", json={"gift": "x"}, headers=shop).status_code == 404


def test_only_an_account_listed_by_id_may_look_at_the_gift_early(client, shop, me, monkeypatch):  # noqa: F811
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    for switch, early in (("1", True), ("all", False), ("9,classic", False)):
        monkeypatch.setenv("BOARDS_ACCESS", switch)
        assert me().get("gift_preview") == ("parlour" if early else None)
    # looking early gives nothing and leaves nothing waiting
    monkeypatch.setenv("BOARDS_ACCESS", "1")
    assert me()["products"] == [] and "gift_waiting" not in me()


def test_a_charge_that_arrives_before_the_moment_is_granted(client, shop, chain, me, monkeypatch):  # noqa: F811
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    monkeypatch.setenv("WINTER_GIFT_AT", FUTURE)
    assert me()["boards_soon"] == ["parlour"]
    answer = _buy(client, shop, chain)
    assert answer.status_code == 200 and answer.json()["products"] == [WINTER] and "boards_soon" not in answer.json()
    assert client.put("/api/me/look", json={"board": "parlour"}, headers=shop).json()["board"] == "parlour"


# ------------------------------------------------------------ the switches as they are
def test_no_byte_changes_for_a_player_not_shown_the_boards(accounts_on, client, shop, monkeypatch):  # noqa: F811
    """The Collection and the store on for everyone, the boards for another
    account alone and Classic Felt's own widgets for all: whatever the
    setting, each answer to an account old enough for the gift is the same bytes."""
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    monkeypatch.setenv("BOARDS_ACCESS", "999, classic")
    monkeypatch.delenv("WINTER_GIFT_AT", raising=False)
    _set_created(accounts_on.STORE, 1, T - 1)
    # a table starts a round, saved a moment later: its count is not what is compared here
    monkeypatch.setattr(accounts.Store, "rounds_played", lambda _self, _user_id: 0)

    def seats() -> list:
        with client.websocket_connect("/ws", headers=shop) as ws:
            ws.send_json({"type": "create_room"})
            return _drain(ws, "room")["players"]

    def answers() -> list:
        accounts_on.LIMITER.reset()
        return [(r.status_code, r.content) for r in (
            client.get("/api/auth/config"), client.get("/api/me", headers=shop),
            client.put("/api/me/look", json={"look": "bun/taro"}, headers=shop),
            client.put("/api/me/look", json={"board": "parlour"}, headers=shop))]

    assert client.put("/api/me/look", json={"look": "bun/taro"}, headers=shop).status_code == 200
    table, plain = seats(), answers()
    assert [status for status, _ in plain] == [200, 200, 200, 404]
    assert not any(word in str([table, plain]) for word in ("winter", "parlour", "gift_waiting", "gift_id", "boards_soon"))
    for raw in (FUTURE, "soon", AT):
        monkeypatch.setenv("WINTER_GIFT_AT", raw)
        assert answers() == plain
    assert seats() == table
    assert accounts_on.STORE.given_products(1) == {WINTER: None}       # given all the same, unsaid
    assert client.post("/api/store/gift-seen", json={"gift": "x"}, headers=shop).status_code == 404
    assert accounts_on.STORE.given_products(1) == {WINTER: None}
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    assert client.get("/api/me", headers=shop).json()["gift_waiting"] == "parlour"


# ------------------------------------------------------------ the database
V16 = 16


@pytest.fixture
def v16(accounts_on, tmp_path, monkeypatch):  # noqa: F811
    """A copy made and used by the sixteen versions before the gift."""
    path = tmp_path / "v16" / "accounts.sqlite3"
    path.parent.mkdir()
    monkeypatch.delenv("WINTER_GIFT_AT", raising=False)
    with monkeypatch.context() as old:
        old.setattr(accounts_on, "SCHEMA", accounts_on.SCHEMA[:V16])
        old.setattr(gifts, "merge", lambda *_a: None)
        store = accounts_on.Store(path)
        _made(store, T - 1, "one")
        _made(store, T + 1, "two")
        store.create_session(1)
        store.set_board(1, "koi")
        assert store.claim_entitlement(2, {**TXN, "product_id": "com.jerryyu.shengji.board.koi"}) == "granted"
        assert store.schema_version() == V16
    return path


def _dump(path, *tables: str) -> dict:
    with accounts_sqlite(path) as db:
        return {t: db.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables}


def test_a_v16_database_gains_the_gift_and_loses_nothing(accounts_on, v16, monkeypatch):  # noqa: F811
    monkeypatch.setattr(accounts_on, "SCHEMA", accounts_on.SCHEMA[:V16 + 1])      # up to the gift, and no further
    kept = ("sessions", "entitlements", "look_uses", "play_days", "round_credits", "store_tokens")
    before = _dump(v16, "users", *kept)
    store = accounts_on.Store(v16)
    assert accounts_on.SCHEMA[V16] is gifts.migrate and store.schema_version() == V16 + 1
    after = _dump(v16, "users", *kept)
    assert after["users"] == [(*row, None) for row in before["users"]]       # one empty column, at the end
    assert {t: after[t] for t in kept} == {t: before[t] for t in kept}
    assert _dump(store.backup_path(V16), "users", *kept) == before
    # a file whose version was written back runs it again and keeps what was given
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert store.owned_products(1) == {WINTER}
    with accounts_sqlite(v16) as db:
        db.execute("UPDATE schema_version SET version = ?", (V16,))
        db.commit()
    monkeypatch.delenv("WINTER_GIFT_AT")
    assert accounts_on.Store(v16).owned_products(1) == {WINTER}


def test_the_previous_schema_uses_a_newer_file_and_the_gift_survives(accounts_on, v16, monkeypatch):  # noqa: F811
    """A rollback by image: code that knows sixteen versions, on a file at seventeen."""
    monkeypatch.setattr(accounts_on, "SCHEMA", accounts_on.SCHEMA[:V16 + 1])
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert _shown(accounts_on.Store(v16), 1)
    monkeypatch.delenv("WINTER_GIFT_AT")
    with monkeypatch.context() as old:
        old.setattr(accounts_on, "SCHEMA", accounts_on.SCHEMA[:V16])
        store = accounts_on.Store(v16)
        third = _made(store, T + 5, "three")
        _made(store, T + 6, "one")
        assert store.delete_user(2) and store.schema_version() == V16 + 1
    store = accounts_on.Store(v16)
    with closing(store._open()) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert store.given_products(1) == {WINTER: 7.0} and store.owned_products(third) == frozenset()


# ------------------------------------------------------------ offered early, for App Review
APP = "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 ShengjiApp/"


@pytest.fixture
def review(accounts_on, client, shop, monkeypatch):  # noqa: F811
    """The live switches, with account 1 made before the moment. Reads whether
    Winter Pines is held back (None: no board is shown) from a guest and from
    account 1, met in the app before, by ``agent``."""
    for name, value in (("COLLECTION_ENABLED", "1"), ("STORE_ENABLED", "1"), ("BOARDS_ACCESS", "9,classic,app:1.0.7")):
        monkeypatch.setenv(name, value)
    for name in ("WINTER_GIFT_AT", "WINTER_REVIEW"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(boards, "app_accounts", {1})
    _set_created(accounts_on.STORE, 1, T - 1)

    def held(agent: str) -> list[bool | None]:
        said = [client.get("/api/auth/config", headers={"user-agent": agent}).json(),
                client.get("/api/me", headers={**shop, "user-agent": agent}).json()]
        shown = [said[0].get("boards"), said[1]["features"].get("boards")]
        return [("boards_soon" in s) if on else None for s, on in zip(said, shown, strict=True)]
    return held


@pytest.mark.parametrize("gift_at", ["", "soon", FUTURE])
def test_the_review_setting_offers_winter_in_the_covered_apps_alone(review, monkeypatch, gift_at):
    monkeypatch.setenv("WINTER_GIFT_AT", gift_at)
    website, older = "Mozilla/5.0 (Macintosh)", APP + "1.0.5"
    before = [review(agent) for agent in (APP + "1.0.7", APP + "1.1", older, website)]
    assert before == [[True, True], [True, True], [None, True], [None, True]]
    for off in ("", "0", "true"):
        monkeypatch.setenv("WINTER_REVIEW", off)
        assert [review(agent) for agent in (APP + "1.0.7", APP + "1.1", older, website)] == before
    monkeypatch.setenv("WINTER_REVIEW", "1")
    assert [review(agent) for agent in (APP + "1.0.7", APP + "1.1", older, website)] == [
        [False, False], [False, False], [None, True], [None, True]]


def test_the_review_setting_changes_nothing_else_and_nothing_after_the_moment(
        accounts_on, client, shop, review, monkeypatch):  # noqa: F811
    app = {"user-agent": APP + "1.0.7"}

    def answers() -> list[bytes]:
        return [client.get(path, headers=headers).content for headers in ({**shop, **app}, shop, app, {})
                for path in ("/api/auth/config", "/api/me")]

    def said() -> dict:
        return client.get("/api/me", headers={**shop, **app}).json()

    held = said()
    monkeypatch.setenv("WINTER_REVIEW", "1")
    assert said() == {k: v for k, v in held.items() if k != "boards_soon"}      # nothing given, nothing waiting
    assert client.put("/api/me/look", json={"board": "parlour"}, headers={**shop, **app}).status_code == 403
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    for made in (T - 1, T + 1):                                   # one given it, and one sold it
        _set_created(accounts_on.STORE, 1, made)
        on = answers()
        monkeypatch.delenv("WINTER_REVIEW")
        assert answers() == on
        monkeypatch.setenv("WINTER_REVIEW", "1")


def test_one_bought_in_review_is_a_purchase_and_no_second_gift(accounts_on, client, shop, chain, review, monkeypatch):  # noqa: F811
    app = {**shop, "user-agent": APP + "1.0.7"}
    monkeypatch.setenv("WINTER_REVIEW", "1")
    bought = _buy(client, app, chain).json()
    assert (bought["products"], set(bought["purchased_on"]), bought["gifts"]) == ([WINTER], {WINTER}, [])
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    after = client.get("/api/me", headers=app).json()
    assert (after["products"], after["purchased_on"], after["gifts"]) == ([WINTER], bought["purchased_on"], [])
    assert not {"gift_waiting", "gift_id", "boards_soon"} & set(after)
    assert accounts_on.STORE.given_products(1)[WINTER] is not None       # written, and as already shown


@pytest.mark.parametrize("refunded", ["before", "after"])
def test_one_bought_in_review_and_refunded_is_still_given(client, shop, chain, review, monkeypatch, refunded):  # noqa: F811
    """Refunded before the moment it is gone, and the gift comes as to anyone;
    refunded after, the gift stays and there is nothing new to show."""
    app = {**shop, "user-agent": APP + "1.0.7"}
    monkeypatch.setenv("WINTER_REVIEW", "1")
    assert _buy(client, app, chain).status_code == 200
    if refunded == "before":
        assert _refund(client, chain) == 200
        assert client.get("/api/me", headers=app).json()["products"] == [] and review(APP + "1.0.7") == [False, False]
        monkeypatch.setenv("WINTER_GIFT_AT", AT)
    else:
        monkeypatch.setenv("WINTER_GIFT_AT", AT)
        assert client.get("/api/me", headers=app).json()["gifts"] == []
        assert _refund(client, chain) == 200
    told = client.get("/api/me", headers=app).json()
    assert (told["products"], told["gifts"], told["purchased_on"]) == ([WINTER], [WINTER], {})
    assert ("gift_waiting" in told) is (refunded == "before")
