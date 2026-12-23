"""The iOS app's own account as a buyer (``DEVICE_STORE=buy``): what it
buys stays one purchase, with one holder, through linking, merging, a
reinstall, a refund, a deletion and the switch being turned off."""
from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest

from tests.test_accounts import accounts_on, keypair  # noqa: F401
from tests.test_device_accounts_link import APP, _cookie, _device, _google, linking  # noqa: F401
from tests.test_purchases import LAMB, PANDA, _notify_at, _signed_at, _txn, chain  # noqa: F401
from tests.test_server_ws import client  # noqa: F401
from tests.test_telemetry import _records, sink  # noqa: F401

DAY = 86400


class Till:
    """The server as the app's store sees it, one session (a cookie) at a time."""

    def __init__(self, accounts: Any, client: Any, chain: Any, keypair: Any) -> None:  # noqa: F811
        self.store, self.client, self.chain, self.keypair = accounts.STORE, client, chain, keypair

    def device(self) -> SimpleNamespace:
        """A new device account: its secret and its session."""
        self.client.cookies.clear()
        secret, cookie, _user = _device(self.client)
        return SimpleNamespace(secret=secret, cookie=cookie, id=self._id(cookie))

    def back(self, secret: str) -> str:
        """The session of a launch with the Keychain's ``secret``."""
        self.client.cookies.clear()
        resp = self.client.post("/api/auth/device", headers={**APP, "authorization": f"Device {secret}"})
        assert resp.status_code == 200
        return _cookie(resp)

    def google(self, sub: str, cookie: str | None = None, *, confirm: bool | None = None) -> SimpleNamespace:
        resp = _google(self.client, self.keypair, cookie=cookie, confirm=confirm, sub=sub, email=f"{sub}@example.com")
        assert resp.status_code == 200, resp.text
        return SimpleNamespace(cookie=_cookie(resp), id=self._id(_cookie(resp)))

    def _id(self, cookie: str) -> int:
        return self.store.session_user(cookie.partition("=")[2])["id"]

    def me(self, cookie: str) -> dict:
        self.client.cookies.clear()
        return self.client.get("/api/me", headers={"cookie": cookie}).json()

    def owns(self, cookie: str) -> list[str]:
        return self.me(cookie)["products"]

    def sale(self, cookie: str, n: str = "1", product: str = LAMB, **over: Any) -> dict:
        """What Apple signs for a purchase of ``product`` paid by ``cookie``'s account."""
        return _txn(originalTransactionId=n, transactionId=n, productId=product,
                    appAccountToken=self.me(cookie)["store_token"], **over)

    def present(self, cookie: str, sale: dict, **body: Any) -> tuple[int, str | None]:
        self.client.cookies.clear()
        resp = self.client.post("/api/store/verify", headers={"cookie": cookie}, json={"jws": self.chain.sign(sale), **body})
        return resp.status_code, resp.json().get("detail")

    def notify(self, kind: str, sale: dict, offset: int = 0) -> None:
        sale = {**sale, "revocationDate": _signed_at(offset)} if kind == "REFUND" else sale
        assert self.client.post("/api/store/notify", json=_notify_at(self.chain, kind, sale, _signed_at(offset))).status_code == 200

    def rows(self) -> list[tuple]:
        """Every purchase recorded, with its holder."""
        with self.store._open() as conn:
            return [tuple(r) for r in conn.execute(
                "SELECT original_transaction_id, user_id FROM entitlements ORDER BY original_transaction_id")]


GRANTED = (200, None)
HELD = (409, "held_by_other")
SIGN_IN = (409, "sign_in_required")


@pytest.fixture
def till(linking, client, chain, keypair, monkeypatch):  # noqa: F811
    for name in ("COLLECTION_ENABLED", "STORE_ENABLED"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("DEVICE_STORE", "buy")
    return Till(linking, client, chain, keypair)


def test_a_device_account_buys_and_keeps_it(till):
    a = till.device()
    me = till.me(a.cookie)
    assert me["linked"] is False and me["products"] == [] and len(me["store_token"]) == 36
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    assert till.present(a.cookie, sale) == GRANTED          # handed over again
    assert till.owns(a.cookie) == [LAMB] and till.rows() == [("1", a.id)]
    till.client.cookies.clear()
    assert till.client.put("/api/me/look", headers={"cookie": a.cookie}, json={"look": "lamb/ink"}).status_code == 200


@pytest.mark.parametrize("value", [None, "", "use", "all", "0"])
def test_off_a_device_account_is_answered_as_before(till, monkeypatch, value):
    a = till.device()
    sale = till.sale(a.cookie)
    if value is None:
        monkeypatch.delenv("DEVICE_STORE")
    else:
        monkeypatch.setenv("DEVICE_STORE", value)
    assert "store_token" not in till.me(a.cookie)
    assert till.present(a.cookie, sale) == SIGN_IN
    assert till.present(a.cookie, sale, restore=True) == SIGN_IN
    assert till.rows() == []


def test_turned_off_again_it_keeps_what_it_bought_and_can_link(till, monkeypatch):
    a = till.device()
    assert till.present(a.cookie, till.sale(a.cookie)) == GRANTED
    waiting = till.sale(a.cookie, "2", PANDA)
    monkeypatch.delenv("DEVICE_STORE")
    assert till.owns(a.cookie) == [LAMB] and "store_token" not in till.me(a.cookie)
    till.client.cookies.clear()
    assert till.client.put("/api/me/look", headers={"cookie": a.cookie}, json={"look": "lamb/ink"}).status_code == 200
    assert till.present(a.cookie, waiting) == SIGN_IN       # kept by the App Store, not lost
    ann = till.google("ann", a.cookie)
    assert ann.id == a.id and till.present(ann.cookie, waiting) == GRANTED
    assert till.owns(ann.cookie) == [LAMB, PANDA]


def test_linking_to_a_new_identity_keeps_the_purchase_and_the_token(till):
    a = till.device()
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    ann = till.google("ann", a.cookie)
    assert (ann.id, till.owns(ann.cookie), till.rows()) == (a.id, [LAMB], [("1", a.id)])
    assert till.me(ann.cookie)["store_token"] == sale["appAccountToken"]
    assert till.present(ann.cookie, sale) == GRANTED


@pytest.mark.parametrize("owned", [False, True])
def test_merging_into_an_account_moves_the_purchase_also_when_it_owns_the_item(till, owned):
    ann = till.google("ann")
    if owned:
        assert till.present(ann.cookie, till.sale(ann.cookie, "9")) == GRANTED
    a = till.device()
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    now = till.google("ann", a.cookie, confirm=True)
    assert now.id == ann.id and till.owns(now.cookie) == [LAMB]
    assert till.rows() == [("1", ann.id), *([("9", ann.id)] if owned else [])]
    # a refund of one leaves the one still paid for
    till.notify("REFUND", sale)
    assert till.owns(now.cookie) == ([LAMB] if owned else [])


def test_an_approval_that_arrives_after_the_merge_reaches_the_survivor(till):
    ann = till.google("ann")
    a = till.device()
    asked = till.sale(a.cookie)                             # Ask to Buy: signed for the device account
    now = till.google("ann", a.cookie, confirm=True)
    assert till.present(now.cookie, asked) == GRANTED
    assert till.rows() == [("1", ann.id)]


def test_a_reinstall_with_the_secret_is_the_same_account(till):
    a = till.device()
    assert till.present(a.cookie, till.sale(a.cookie)) == GRANTED
    again = till.back(a.secret)
    assert till._id(again) == a.id and till.owns(again) == [LAMB]


def test_a_reinstall_without_the_secret_takes_nothing_by_itself(till):
    a = till.device()
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    b = till.device()
    assert till.present(b.cookie, sale) == HELD
    assert till.rows() == [("1", a.id)] and till.owns(b.cookie) == []


def test_two_apple_ids_on_one_phone_are_two_purchases(till):
    a = till.device()
    assert till.present(a.cookie, till.sale(a.cookie, "1")) == GRANTED
    assert till.present(a.cookie, till.sale(a.cookie, "2")) == GRANTED
    assert till.owns(a.cookie) == [LAMB] and till.rows() == [("1", a.id), ("2", a.id)]


def test_a_purchase_paid_by_a_signed_in_account_stays_there(till):
    ann = till.google("ann")
    sale = till.sale(ann.cookie)
    a = till.device()
    assert till.present(a.cookie, sale) == HELD             # delivered to the payer, refused here
    assert till.rows() == [("1", ann.id)] and till.owns(a.cookie) == []


def test_a_refund_takes_it_off_and_a_reversal_gives_it_back(till):
    a = till.device()
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    till.notify("REFUND", sale, -2000)
    assert till.owns(a.cookie) == [] and till.present(a.cookie, sale) == (409, "revoked")
    till.notify("REFUND_REVERSED", sale, -1000)
    assert till.owns(a.cookie) == [LAMB]


def test_a_deleted_accounts_purchase_goes_to_whoever_restores_it(till):
    a = till.device()
    sale = till.sale(a.cookie)
    assert till.present(a.cookie, sale) == GRANTED
    till.client.cookies.clear()
    assert till.client.delete("/api/me", headers={"cookie": a.cookie}).status_code == 204
    assert till.rows() == [("1", None)]
    b, c = till.device(), till.device()
    assert till.present(b.cookie, sale) == GRANTED
    assert till.present(c.cookie, sale) == HELD             # once: it has a holder again
    assert till.rows() == [("1", b.id)]


def test_a_token_never_issued_here_settles_nothing(till):
    a = till.device()
    stray = {**till.sale(a.cookie), "appAccountToken": "00000000-0000-4000-8000-000000000000"}
    assert till.present(a.cookie, stray) == (409, "unknown_token") and till.rows() == []


def test_an_idle_account_is_not_purged_while_it_holds_a_purchase(till):
    kept, refunded, idle = till.device(), till.device(), till.device()
    assert till.present(kept.cookie, till.sale(kept.cookie, "1")) == GRANTED
    gone = till.sale(refunded.cookie, "2")
    assert till.present(refunded.cookie, gone) == GRANTED
    till.notify("REFUND", gone)
    later = int(time.time()) + 800 * DAY
    assert sorted(till.store.purge_device_accounts(now=later)) == [refunded.id, idle.id]
    assert ("1", kept.id) in till.rows()


def test_what_is_settled_is_counted_with_nothing_that_names_anyone(till, sink):  # noqa: F811
    a = till.device()
    ann = till.google("ann")
    first, second = till.sale(a.cookie), till.sale(ann.cookie, "2")
    for cookie, sale in ((a.cookie, first), (a.cookie, first), (ann.cookie, second), (a.cookie, second)):
        till.present(cookie, sale)
    counts = [r for r in _records(sink) if r["e"] == "store_count"]
    assert [(r["what"], r["kind"]) for r in counts] == [("purchase", "device"), ("purchase", "linked"), ("held", "device")]
    assert all(set(r) == {"e", "what", "kind", "build"} for r in counts)


def test_the_count_takes_only_its_words(sink):  # noqa: F811
    from shengji.api import telemetry

    assert telemetry.store_count("purchase", "linked")
    assert not telemetry.store_count("ann@example.com", "linked") and not telemetry.store_count("held", "ann")
    assert len(_records(sink)) == 1
