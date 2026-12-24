"""Restore moves a purchase off an old phone's own account (``claims``): once,
to one holder, never off an account with a sign-in, and never by itself."""
from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from shengji.api import claims, gifts
from tests.test_accounts import accounts_on, accounts_sqlite, keypair  # noqa: F401
from tests.test_device_accounts_link import APP, linking  # noqa: F401
from tests.test_device_buy import GRANTED, HELD, till  # noqa: F401
from tests.test_purchases import LAMB, PANDA, chain  # noqa: F401
from tests.test_server_ws import client  # noqa: F401

WINTER, KOI = gifts.GIFT_PRODUCT, "com.jerryyu.shengji.board.koi"
RECENT = (409, "moved_recently")
AT = "2026-01-02T03:04:05Z"


@pytest.fixture
def clock(till, monkeypatch):  # noqa: F811
    """Moves the claims' clock on; everything else keeps the real one."""
    ahead = [0.0]
    real = till.store.claim_entitlement
    monkeypatch.setattr(till.store, "claim_entitlement",
                        lambda who, txn, now=None, **more: real(who, txn, (now or time.time()) + ahead[0], **more))

    def forward(seconds: float) -> None:
        ahead[0] += seconds
    return forward


@pytest.fixture
def moved(till):  # noqa: F811
    """A purchase bought on phone ``a`` and restored on phone ``b``."""
    a, b = till.device(), till.device()
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    assert till.present(b.cookie, sale) == HELD             # handed over by itself, it stays
    assert till.present(b.cookie, sale, restore=True) == GRANTED
    return a, b, sale


def test_restore_on_a_new_phone_moves_it_once(till, moved):  # noqa: F811
    a, b, _sale = moved
    assert till.rows() == [("1", b.id)]
    assert (till.owns(a.cookie), till.owns(b.cookie)) == ([], [LAMB])


def test_the_new_holder_keeps_it_though_the_token_names_the_old(till, moved):  # noqa: F811
    a, b, sale = moved
    for body in ({}, {"restore": True}):                    # the App Store hands it over again, then a Restore
        assert till.present(b.cookie, sale, **body) == GRANTED
    assert till.present(a.cookie, sale) == HELD             # the old transaction replayed takes nothing back
    assert till.rows() == [("1", b.id)]


def test_it_moves_at_most_once_a_day(till, moved, clock):  # noqa: F811
    a, b, sale = moved
    assert till.present(a.cookie, sale, restore=True) == RECENT
    clock(claims.MOVE_EVERY - 60)
    assert till.present(a.cookie, sale, restore=True) == RECENT and till.rows() == [("1", b.id)]
    clock(120)
    assert till.present(a.cookie, sale, restore=True) == GRANTED
    assert till.present(b.cookie, sale, restore=True) == RECENT and till.rows() == [("1", a.id)]


def test_the_refusal_may_pass_later_so_the_app_keeps_the_transaction():
    from shengji.api import purchases

    assert "moved_recently" not in purchases.PERMANENT_REFUSALS


@pytest.mark.parametrize("bought_on", ["the signed-in account", "a phone that then signed in", "a phone merged into it"])
def test_nothing_is_taken_from_a_signed_in_account(till, bought_on):  # noqa: F811
    if bought_on != "a phone that then signed in":
        till.google("ann")
    a = till.google("ann") if bought_on == "the signed-in account" else till.device()
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    ann = a if bought_on == "the signed-in account" else till.google("ann", a.cookie, confirm=True)
    b, kim = till.device(), till.google("kim")
    for other in (b.cookie, kim.cookie):
        assert till.present(other, sale, restore=True) == HELD
    assert till.rows() == [("1", ann.id)] and till.owns(ann.cookie) == [LAMB]


def test_a_signed_in_player_restores_what_the_old_phone_had(till):  # noqa: F811
    a, ann = till.device(), till.google("ann")
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    assert till.present(ann.cookie, sale, restore=True) == GRANTED
    b = till.device()                                       # and there it is safe
    assert till.present(b.cookie, sale, restore=True) == HELD and till.rows() == [("1", ann.id)]


def test_an_approval_for_an_account_whose_phone_is_gone_is_restored_by_the_new_one(till):  # noqa: F811
    a, b = till.device(), till.device()
    asked = till.sale(a.cookie)                             # approved after the app was deleted, its secret lost
    assert till.present(b.cookie, asked, restore=True) == GRANTED
    assert till.rows() == [("1", b.id)] and till.owns(a.cookie) == []


def test_two_apple_ids_on_one_phone_restore_apart(till):  # noqa: F811
    a, b, c = till.device(), till.device(), till.device()
    one, two = till.sale(a.cookie, "1"), till.sale(a.cookie, "2")
    three = till.sale(a.cookie, "3", PANDA)
    for sale in (one, two, three):
        assert till.present(a.cookie, sale) == GRANTED
    assert till.present(b.cookie, one, restore=True) == GRANTED
    assert till.owns(a.cookie) == [LAMB, PANDA]             # the other Apple ID's is still there
    assert till.present(c.cookie, two, restore=True) == GRANTED
    assert till.rows() == [("1", b.id), ("2", c.id), ("3", a.id)] and till.owns(a.cookie) == [PANDA]


def test_a_refund_before_the_move_moves_nothing_and_one_after_it_finds_the_new_holder(till):  # noqa: F811
    a, b = till.device(), till.device()
    before, after = till.sale(a.cookie, "1"), till.sale(a.cookie, "2", PANDA)
    for sale in (before, after):
        assert till.present(a.cookie, sale) == GRANTED
    till.notify("REFUND", before, -3000)
    assert till.present(b.cookie, before, restore=True) == (409, "revoked") and till.rows()[0] == ("1", a.id)
    assert till.present(b.cookie, after, restore=True) == GRANTED
    till.client.cookies.clear()
    assert till.client.put("/api/me/look", headers={"cookie": b.cookie}, json={"look": "panda/ink"}).status_code == 200
    till.notify("REFUND", after, -2000)
    me = till.me(b.cookie)
    assert me["products"] == [] and not me["look"].startswith("panda") and till.owns(a.cookie) == []
    till.notify("REFUND_REVERSED", after, -1000)
    assert till.owns(b.cookie) == [PANDA] and till.owns(a.cookie) == []


def test_deleted_after_a_move_it_is_restored_at_once_by_whoever_asks(till, moved):  # noqa: F811
    _a, b, sale = moved
    till.client.cookies.clear()
    assert till.client.delete("/api/me", headers={"cookie": b.cookie}).status_code == 204
    c = till.device()
    # nobody holds it, though its token still names the first phone's account
    assert till.present(c.cookie, sale, restore=True) == GRANTED
    assert till.rows() == [("1", c.id)] and till.owns(c.cookie) == [LAMB]


def test_the_old_phone_opened_again_wears_nothing_it_no_longer_has(till, monkeypatch):  # noqa: F811
    from shengji.api import accounts, boards

    monkeypatch.setenv("BOARDS_ACCESS", "all")
    a, b = till.device(), till.device()
    lamb, koi = till.sale(a.cookie, "1"), till.sale(a.cookie, "2", KOI)
    for sale in (lamb, koi):
        assert till.present(a.cookie, sale) == GRANTED
    till.client.cookies.clear()
    assert till.client.put("/api/me/look", headers={"cookie": a.cookie}, json={"look": "lamb/ink", "board": "koi"}).status_code == 200
    assert boards.seen_rings[a.id] == "koi" and accounts.STORE.seen_looks[a.id] == "lamb/ink"
    for sale in (lamb, koi):
        assert till.present(b.cookie, sale, restore=True) == GRANTED
    assert a.id not in boards.seen_rings and not accounts.STORE.seen_looks[a.id].startswith("lamb")
    me = till.me(till.back(a.secret))
    assert (me["products"], me["board"], me["look"].partition("/")[0] in accounts.COMPANION_PRODUCTS) == ([], "classic", False)


def test_one_bought_twice_stays_in_use_when_one_of_them_moves(till):  # noqa: F811
    a, b = till.device(), till.device()
    one, two = till.sale(a.cookie, "1"), till.sale(a.cookie, "2")
    for sale in (one, two):
        assert till.present(a.cookie, sale) == GRANTED
    till.client.cookies.clear()
    assert till.client.put("/api/me/look", headers={"cookie": a.cookie}, json={"look": "lamb/ink"}).status_code == 200
    assert till.present(b.cookie, one, restore=True) == GRANTED
    assert till.me(a.cookie)["look"] == "lamb/ink" and till.owns(b.cookie) == [LAMB]


def test_two_claims_at_once_have_one_winner(till, monkeypatch):  # noqa: F811
    a = till.device()
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    others = [till.device() for _ in range(6)]
    from shengji.api import purchases

    monkeypatch.setattr(purchases, "APPLE_ROOTS", (till.chain.der(till.chain.root),))
    txn = purchases.transaction(purchases.verify_jws(till.chain.sign(sale)))
    start, said = threading.Barrier(len(others)), {}

    def restore(user_id: int) -> None:
        start.wait()
        said[user_id] = till.store.claim_entitlement(user_id, txn, asked=claims.Asked(till.store.store_token(user_id), restore=True))

    threads = [threading.Thread(target=restore, args=(o.id,)) for o in others]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(said.values()) == ["granted"] + ["moved_recently"] * 5
    assert till.rows() == [("1", next(u for u, s in said.items() if s == "granted"))]


def test_with_the_switch_off_nothing_moves(till, monkeypatch):  # noqa: F811
    a, ann = till.device(), till.google("ann")
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    monkeypatch.setenv("DEVICE_STORE", "use")
    assert till.present(ann.cookie, sale, restore=True) == HELD and till.rows() == [("1", a.id)]


def test_turned_off_after_a_move_the_new_phone_keeps_it(till, moved, monkeypatch):  # noqa: F811
    a, b, sale = moved
    monkeypatch.delenv("DEVICE_STORE")
    assert (till.owns(a.cookie), till.owns(b.cookie)) == ([], [LAMB])
    ann = till.google("ann", b.cookie)
    assert till.present(ann.cookie, sale) == GRANTED and till.owns(ann.cookie) == [LAMB]


def _txn_of(sale: dict[str, Any]) -> dict[str, Any]:
    return {"product_id": sale["productId"], "original_transaction_id": sale["originalTransactionId"],
            "transaction_id": sale["transactionId"], "environment": "Sandbox", "storefront": "USA",
            "purchased_at": 1.0, "account_token": sale["appAccountToken"]}


# ------------------------------------------------------------ whoever asked, and nobody else
OTHER = (409, "other_account")


@pytest.mark.parametrize("paid_by", ["the one who asked", "nobody named", "an account since deleted"])
@pytest.mark.parametrize("restore", [False, True])
def test_a_request_that_arrives_as_somebody_else_settles_nothing(till, paid_by, restore):  # noqa: F811
    """The cookie of a switch reaches the server's next request before the page knows of it."""
    a, ann, gone = till.device(), till.google("ann"), till.device()
    sale = till.sale(gone.cookie if paid_by == "an account since deleted" else a.cookie)
    if paid_by == "nobody named":
        sale["appAccountToken"] = None
    till.client.cookies.clear()
    assert till.client.delete("/api/me", headers={"cookie": gone.cookie}).status_code == 204
    asker = till.me(a.cookie)["store_token"]
    assert till.present(ann.cookie, sale, account=asker, restore=restore) == OTHER
    assert till.rows() == [] and till.owns(ann.cookie) == []
    assert till.present(a.cookie, sale, account=asker, restore=restore) == GRANTED


def test_nothing_moves_to_whoever_signed_in_while_it_was_asked_for(till):  # noqa: F811
    old, a, ann = till.device(), till.device(), till.google("ann")
    sale = till.sale(old.cookie)
    assert till.present(old.cookie, sale) == GRANTED
    asker = till.me(a.cookie)["store_token"]
    assert till.present(ann.cookie, sale, account=asker, restore=True) == OTHER
    assert till.rows() == [("1", old.id)]


def test_a_restore_that_names_nobody_or_a_token_that_is_no_account_s_own_is_refused(till):  # noqa: F811
    ann, a = till.google("ann"), till.device()
    sale, linked_in = till.sale(ann.cookie), till.me(a.cookie)["store_token"]
    now = till.google("ann", a.cookie, confirm=True)        # a's token now belongs to ann, who was not the one asking
    for account in (None, linked_in, "00000000-0000-4000-8000-000000000000"):
        assert till.present(now.cookie, sale, account=account, restore=True) == OTHER
    assert till.rows() == []


def test_a_phone_that_links_a_new_identity_meanwhile_is_still_who_asked(till):  # noqa: F811
    old, a = till.device(), till.device()
    sale, asker = till.sale(old.cookie), till.me(a.cookie)["store_token"]
    assert till.present(old.cookie, sale) == GRANTED
    kim = till.google("kim", a.cookie)
    assert kim.id == a.id and till.present(kim.cookie, sale, account=asker, restore=True) == GRANTED


def test_an_account_deleted_while_it_asked_takes_nothing(till):  # noqa: F811
    old, a = till.device(), till.device()
    sale, asker = till.sale(old.cookie), till.me(a.cookie)["store_token"]
    assert till.present(old.cookie, sale) == GRANTED
    assert till.store.delete_user(a.id)
    assert till.store.claim_entitlement(a.id, _txn_of(sale), asked=claims.Asked(asker, restore=True)) == "other_account"
    assert till.rows() == [("1", old.id)]


@pytest.mark.parametrize("payer", ["named", "nobody", "since deleted"])
def test_one_that_names_no_account_goes_to_its_payer_or_to_nobody(till, payer):  # noqa: F811
    """A page from before the switch, or one whose account's token is not there yet."""
    ann, gone = till.google("ann"), till.device()
    sale = till.sale(gone.cookie if payer == "since deleted" else ann.cookie)
    if payer == "nobody":
        sale["appAccountToken"] = None
    assert till.store.delete_user(gone.id)
    said = till.present(ann.cookie, sale, account=None)
    assert said == (GRANTED if payer == "named" else (409, "unknown_token"))
    assert till.rows() == ([("1", ann.id)] if payer == "named" else [])
    assert till.present(ann.cookie, sale) == GRANTED        # named, it is theirs: nothing was lost


def test_with_the_switch_off_who_it_was_sent_for_changes_no_answer(till, monkeypatch):  # noqa: F811
    ann, kim = till.google("ann"), till.google("kim")
    sale = till.sale(ann.cookie)
    monkeypatch.delenv("DEVICE_STORE")
    for body in ({}, {"account": "x"}, {"account": "x", "restore": True}):
        assert till.present(kim.cookie, sale, **body) == HELD and till.present(ann.cookie, sale, **body) == GRANTED


@pytest.mark.parametrize("still", ["a grant by the server's setting", "a purchase that counts", "one from an environment that does not"])
def test_the_old_account_keeps_in_use_only_what_it_still_owns(till, monkeypatch, still):  # noqa: F811
    a, b = till.device(), till.device()
    sale = till.sale(a.cookie, environment="Production")
    assert till.present(a.cookie, sale) == GRANTED
    if still == "a grant by the server's setting":
        monkeypatch.setenv("STORE_COMP_ACCOUNTS", str(a.id))
    else:
        assert till.present(a.cookie, till.sale(a.cookie, "2")) == GRANTED      # a Sandbox one
    if still.startswith("one from"):
        monkeypatch.setenv("STORE_ENVIRONMENTS", "Production")
    till.client.cookies.clear()
    assert till.client.put("/api/me/look", headers={"cookie": a.cookie}, json={"look": "lamb/ink"}).status_code == 200
    assert till.present(b.cookie, sale, restore=True) == GRANTED
    kept = not still.startswith("one from")
    assert (LAMB in till.owns(a.cookie)) is kept
    assert (till.store.user(a.id)["look_companion"] == "lamb") is kept


# ------------------------------------------------------------ the gift goes too
@pytest.fixture
def gift(till, monkeypatch):  # noqa: F811
    """The boards on, the gift's moment passed; ``make(at)`` a device account created ``at``."""
    monkeypatch.setenv("BOARDS_ACCESS", "all")
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    moment = gifts._moment(AT)
    assert moment is not None

    def make(*, older: bool):
        one = till.device()
        with accounts_sqlite(till.store.path) as db:
            db.execute("DELETE FROM given_products WHERE user_id = ?", (one.id,))
            db.execute("UPDATE users SET created_at = ? WHERE id = ?", (moment + (-1 if older else 1), one.id))
            db.commit()
        return one
    return make


def _gifts(till) -> list[int]:  # noqa: F811
    """Who has the gift, once every account has been looked at."""
    with till.store._open() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM users ORDER BY id")]
    return [i for i in ids if WINTER in till.store.owned_products(i)]


@pytest.mark.parametrize("new_is_older", [False, True])
def test_the_gift_moves_with_the_purchase_and_back_and_is_never_two(till, gift, clock, new_is_older):  # noqa: F811
    a, b = gift(older=True), gift(older=new_is_older)
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    start = len(_gifts(till))
    for to, other in ((b, a), (a, b), (b, a), (a, b)):
        clock(claims.MOVE_EVERY + 1)
        assert till.present(to.cookie, sale, restore=True) == GRANTED
        assert _gifts(till) == [to.id] and len(_gifts(till)) <= start
        assert till.owns(to.cookie) == sorted([LAMB, WINTER]) and till.owns(other.cookie) == []


def test_a_gift_already_shown_is_not_shown_again_and_its_table_is_put_away(till, gift):  # noqa: F811
    a, b = gift(older=True), gift(older=False)
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    till.client.cookies.clear()
    seen = till.client.post("/api/store/gift-seen", headers={"cookie": a.cookie}, json={"gift": till.me(a.cookie)["gift_id"]})
    assert seen.status_code == 200
    till.client.cookies.clear()
    assert till.client.put("/api/me/look", headers={"cookie": a.cookie}, json={"board": "parlour"}).status_code == 200
    assert till.present(b.cookie, sale, restore=True) == GRANTED
    me = till.me(b.cookie)
    assert me["gifts"] == [WINTER] and "gift_waiting" not in me
    old = till.me(a.cookie)
    assert (old["board"], old["gifts"], old["products"]) == ("classic", [], [])
    assert "boards_soon" not in old                         # it may be bought there, as by any new account


def test_a_gift_goes_to_a_signed_in_presenter_and_stays(till, gift, clock):  # noqa: F811
    a, ann = gift(older=True), till.google("ann")
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    assert till.present(ann.cookie, sale, restore=True) == GRANTED
    clock(2 * claims.MOVE_EVERY)
    assert till.present(a.cookie, sale, restore=True) == HELD
    assert _gifts(till) == [ann.id]


def test_a_suspended_phone_s_purchase_and_gift_are_restored_on_another_account(till, gift):  # noqa: F811
    a, b = gift(older=True), gift(older=False)
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    asker = till.me(a.cookie)["store_token"]
    till.store.set_suspended(a.id, True)
    assert till.present(b.cookie, sale) == HELD             # still only when the player asks
    assert till.present(b.cookie, sale, restore=True) == GRANTED
    assert till.rows() == [("1", b.id)] and till.owns(b.cookie) == sorted([LAMB, WINTER]) and _gifts(till) == [b.id]
    # and the suspended account takes nothing back, by its old session or its secret
    assert till.present(a.cookie, sale, account=asker, restore=True)[0] == 401
    till.client.cookies.clear()
    assert till.client.post("/api/auth/device", headers={**APP, "authorization": f"Device {a.secret}"}).status_code == 403
    assert till.rows() == [("1", b.id)]


def test_a_suspended_account_with_a_sign_in_keeps_its_purchase(till):  # noqa: F811
    ann, b = till.google("ann"), till.device()
    sale = till.sale(ann.cookie)
    assert till.present(ann.cookie, sale) == GRANTED
    till.store.set_suspended(ann.id, True)
    assert till.present(b.cookie, sale, restore=True) == HELD and till.rows() == [("1", ann.id)]


def test_the_old_account_later_signed_in_brings_no_second_gift(till, gift):  # noqa: F811
    a, b = gift(older=True), gift(older=False)
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    assert till.present(b.cookie, sale, restore=True) == GRANTED
    ann = till.google("ann")
    till.google("ann", a.cookie, confirm=True)
    assert _gifts(till) == [b.id] and WINTER not in till.owns(ann.cookie)


def test_with_no_gift_to_carry_no_date_changes(till, gift):  # noqa: F811
    a, b = gift(older=False), gift(older=False)
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    assert till.present(b.cookie, sale, restore=True) == GRANTED
    assert _gifts(till) == []
    with till.store._open() as conn:
        assert {r["oldest_created_at"] for r in conn.execute("SELECT oldest_created_at FROM users")} == {None}


def test_an_account_with_only_the_gift_has_nothing_to_restore_it_by(till, gift):  # noqa: F811
    """The App Store has no transaction for a gift, so Restore presents nothing, and the old phone keeps it."""
    a, b = gift(older=True), gift(older=False)
    assert till.owns(a.cookie) == [WINTER] and till.owns(b.cookie) == []
    # a purchase of its own on the new phone proves nothing about the old one
    assert till.present(b.cookie, till.sale(b.cookie), restore=True) == GRANTED
    assert _gifts(till) == [a.id]
    ann = till.google("ann", a.cookie)                      # signing in on the old phone is what carries it
    assert till.owns(ann.cookie) == [WINTER]


def test_a_move_before_the_gifts_moment_leaves_each_older_account_its_own(till, gift, monkeypatch):  # noqa: F811
    monkeypatch.delenv("WINTER_GIFT_AT")
    a, b = gift(older=True), gift(older=True)
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    assert till.present(b.cookie, sale, restore=True) == GRANTED
    monkeypatch.setenv("WINTER_GIFT_AT", AT)
    assert _gifts(till) == [a.id, b.id]                     # as two accounts that never met


def test_the_column_is_added_to_an_older_file_and_an_older_server_still_reads_it(till, moved, monkeypatch):  # noqa: F811
    from shengji.api import accounts

    b, sale = moved[1], moved[2]
    v17 = len(accounts.SCHEMA) - 1
    assert accounts.SCHEMA[v17] is claims.migrate
    with monkeypatch.context() as old:
        old.setattr(accounts, "SCHEMA", accounts.SCHEMA[:v17])
        older = accounts.Store(till.store.path)
        assert older.owned_products(b.id) == {LAMB}
        with accounts_sqlite(till.store.path) as db:
            db.execute("UPDATE schema_version SET version = ?", (v17,))
            db.commit()
    again = accounts.Store(till.store.path)                 # the migration run a second time
    assert again.schema_version() == v17 + 1
    assert again.claim_entitlement(moved[0].id, _txn_of(sale), asked=claims.Asked(again.store_token(moved[0].id), restore=True)) == "moved_recently"


def test_a_gift_given_early_and_moved_is_not_given_again(till, gift, clock, monkeypatch):  # noqa: F811
    """While the gift is open and its moment still to come, every account is older than that moment."""
    monkeypatch.setenv("WINTER_GIFT_AT", "2099-01-01T00:00:00Z")
    a, b = gift(older=True), gift(older=True)
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED and _gifts(till) == []
    monkeypatch.setenv("WINTER_GIFT_FROM", AT)
    for to, other in ((b, a), (a, b), (b, a)):
        clock(claims.MOVE_EVERY + 1)
        assert till.present(to.cookie, sale, restore=True) == GRANTED
        assert till.owns(to.cookie) == sorted([LAMB, WINTER]) and till.owns(other.cookie) == []
