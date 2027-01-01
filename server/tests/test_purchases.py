"""App Store purchases (``shengji.api.purchases``): StoreKit 2 signed
transactions and Server Notifications V2 in Apple's real JWS format, signed
by a throwaway certificate chain built here that mirrors Apple's (a root, an
intermediate with Apple's intermediate marker, a leaf with the App Store
signing marker). No real key is used anywhere."""
from __future__ import annotations

import base64
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.x509.oid import NameOID

from tests.test_accounts import (  # noqa: F401
    V1_SCHEMA, _claims, _session_cookie, _sign, accounts_on, accounts_sqlite, keypair)
from tests.test_ratings import _rounds_at
from tests.test_server_ws import _drain, client  # noqa: F401

LAMB = "com.jerryyu.shengji.companion.lamb"
PANDA = "com.jerryyu.shengji.companion.panda"
CAT = "com.jerryyu.shengji.companion.cat"
LION = "com.jerryyu.shengji.companion.lion"
RABBIT = "com.jerryyu.shengji.companion.rabbit"
FOX = "com.jerryyu.shengji.companion.fox"
DRAGON = "com.jerryyu.shengji.companion.dragon"
SOLD_COMPANIONS = {
    "lamb": LAMB, "panda": PANDA, "cat": CAT, "lion": LION,
    "rabbit": RABBIT, "fox": FOX, "dragon": DRAGON,
}


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _cert(subject, issuer, key, issuer_key, *, ca: bool, marker: str | None,
          start=None, days=3650):
    start = start or datetime.now(timezone.utc) - timedelta(days=1)
    b = (x509.CertificateBuilder().subject_name(_name(subject)).issuer_name(_name(issuer))
         .public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(start).not_valid_after(start + timedelta(days=days))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if marker:
        b = b.add_extension(x509.UnrecognizedExtension(x509.ObjectIdentifier(marker), b"\x05\x00"),
                            critical=False)
    return b.sign(issuer_key, hashes.SHA384() if ca else hashes.SHA256())


class Chain:
    """A root, an Apple-style intermediate and leaf, and a JWS signer."""

    def __init__(self, leaf_marker="1.2.840.113635.100.6.11.1",
                 inter_marker="1.2.840.113635.100.6.2.1", leaf_days=3650, leaf_start=None):
        self.root_key = ec.generate_private_key(ec.SECP384R1())
        self.inter_key = ec.generate_private_key(ec.SECP384R1())
        self.leaf_key = ec.generate_private_key(ec.SECP256R1())
        self.root = _cert("Test Root", "Test Root", self.root_key, self.root_key, ca=True, marker=None)
        self.inter = _cert("Test WWDR", "Test Root", self.inter_key, self.root_key, ca=True,
                           marker=inter_marker)
        self.leaf = _cert("Test StoreKit", "Test WWDR", self.leaf_key, self.inter_key, ca=False,
                          marker=leaf_marker, start=leaf_start, days=leaf_days)

    def der(self, cert) -> bytes:
        return cert.public_bytes(serialization.Encoding.DER)

    def sign(self, payload: dict, key=None, chain=None) -> str:
        chain = chain or [self.leaf, self.inter, self.root]
        header = {"alg": "ES256", "x5c": [base64.b64encode(self.der(c)).decode() for c in chain]}
        enc = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()  # noqa: E731
        signing = f"{enc(json.dumps(header).encode())}.{enc(json.dumps(payload).encode())}"
        r, s = decode_dss_signature((key or self.leaf_key).sign(signing.encode(), ec.ECDSA(hashes.SHA256())))
        return f"{signing}.{enc(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def _txn(**over) -> dict:
    now = int(time.time() * 1000)
    base = {"transactionId": "2000000111", "originalTransactionId": "2000000111",
            "bundleId": "com.jerryyu.shengji", "productId": LAMB, "purchaseDate": now - 5000,
            "originalPurchaseDate": now - 5000, "quantity": 1, "type": "Non-Consumable",
            "inAppOwnershipType": "PURCHASED", "signedDate": now, "environment": "Sandbox",
            "transactionReason": "PURCHASE", "storefront": "USA", "storefrontId": "143441",
            "price": 3990, "currency": "USD"}
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


def _notification(chain: Chain, kind: str, txn: dict, **data) -> dict:
    body = {"bundleId": "com.jerryyu.shengji", "environment": txn.get("environment", "Sandbox"),
            "signedTransactionInfo": chain.sign(txn)}
    body.update(data)
    return {"signedPayload": chain.sign({
        "notificationType": kind, "notificationUUID": "7f0c6a1e-0000-4000-8000-000000000001",
        "data": body, "version": "2.0", "signedDate": int(time.time() * 1000)})}


@pytest.fixture
def chain(monkeypatch):
    from shengji.api import purchases

    c = Chain()
    monkeypatch.setattr(purchases, "APPLE_ROOTS", (c.der(c.root),))
    return c


@pytest.fixture
def shop(accounts_on, keypair, client, monkeypatch, chain):
    """Account 1 signed in, with the Collection and the store on for it."""
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "1")
    monkeypatch.setenv("STORE_ENABLED", "1")
    private_pem, _ = keypair
    return {"cookie": _session_cookie(accounts_on, client, private_pem)}


# ------------------------------------------------------------ the JWS checks
def test_the_pinned_root_is_apple_root_ca_g3():
    from shengji.api import purchases

    root = x509.load_der_x509_certificate(purchases.APPLE_ROOTS[0])
    assert root.fingerprint(hashes.SHA256()).hex() == (
        "63343abfb89a6a03ebb57e9b3f5fa7be7c4f5c756f3017b3a8c488c3653e9179")
    assert root.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value == "Apple Root CA - G3"


def test_a_well_formed_transaction_verifies(chain):
    from shengji.api import purchases

    payload = purchases.verify_jws(chain.sign(_txn()))
    txn = purchases.transaction(payload)
    assert txn["product_id"] == LAMB and txn["original_transaction_id"] == "2000000111"
    assert txn["environment"] == "Sandbox" and txn["storefront"] == "USA"
    assert txn["revoked_at"] is None


@pytest.mark.parametrize("break_it", [
    "other_root", "tampered_payload", "other_key", "short_chain", "alg_none", "no_leaf_marker",
    "no_inter_marker", "expired_leaf", "garbage", "swapped_chain",
])
def test_a_bad_signature_or_chain_is_refused(chain, break_it):
    from shengji.api import purchases

    if break_it == "other_root":
        token = Chain().sign(_txn())
    elif break_it == "tampered_payload":
        head, _, sig = chain.sign(_txn()).split(".")
        forged = base64.urlsafe_b64encode(json.dumps(_txn(productId=PANDA)).encode()).rstrip(b"=").decode()
        token = f"{head}.{forged}.{sig}"
    elif break_it == "other_key":
        token = chain.sign(_txn(), key=ec.generate_private_key(ec.SECP256R1()))
    elif break_it == "short_chain":
        token = chain.sign(_txn(), chain=[chain.leaf, chain.root])
    elif break_it == "alg_none":
        head, payload, sig = chain.sign(_txn()).split(".")
        header = json.loads(base64.urlsafe_b64decode(head + "=="))
        header["alg"] = "none"
        token = ".".join([base64.urlsafe_b64encode(json.dumps(header).encode()).rstrip(b"=").decode(),
                          payload, sig])
    elif break_it == "no_leaf_marker":
        c = Chain(leaf_marker=None)
        with pytest.raises(purchases.VerificationError):
            purchases.verify_jws(c.sign(_txn()), roots=(c.der(c.root),))
        return
    elif break_it == "no_inter_marker":
        c = Chain(inter_marker=None)
        with pytest.raises(purchases.VerificationError):
            purchases.verify_jws(c.sign(_txn()), roots=(c.der(c.root),))
        return
    elif break_it == "expired_leaf":
        c = Chain(leaf_start=datetime.now(timezone.utc) - timedelta(days=30), leaf_days=10)
        with pytest.raises(purchases.VerificationError):
            purchases.verify_jws(c.sign(_txn()), roots=(c.der(c.root),))
        return
    elif break_it == "swapped_chain":
        token = chain.sign(_txn(), chain=[chain.inter, chain.leaf, chain.root])
    else:
        token = "not.a.jws"
    with pytest.raises(purchases.VerificationError) as exc:
        purchases.verify_jws(token)
    assert exc.value.code == "bad_signature"


@pytest.mark.parametrize("over, code", [
    ({"bundleId": "com.example.other"}, "wrong_app"),
    ({"environment": "Xcode"}, "wrong_environment"),
    ({"productId": "com.jerryyu.shengji.coins"}, "unknown_product"),
    ({"type": "Consumable"}, "unknown_product"),
    ({"originalTransactionId": None}, "bad_transaction"),
])
def test_a_verified_transaction_of_another_app_or_product_is_refused(chain, over, code):
    from shengji.api import purchases

    with pytest.raises(purchases.VerificationError) as exc:
        purchases.transaction(purchases.verify_jws(chain.sign(_txn(**over))))
    assert exc.value.code == code


def test_production_only_refuses_sandbox(chain, monkeypatch):
    from shengji.api import purchases

    monkeypatch.setenv("STORE_ENVIRONMENTS", "Production")
    with pytest.raises(purchases.VerificationError):
        purchases.transaction(purchases.verify_jws(chain.sign(_txn())))
    assert purchases.transaction(purchases.verify_jws(chain.sign(_txn(environment="Production"))))


# ------------------------------------------------------------ /api/store/verify
def test_a_purchase_unlocks_the_lamb_and_shows_in_me(accounts_on, client, shop, chain):
    me = client.get("/api/me", headers=shop).json()
    assert me["features"] == {"collection": True, "store": True}
    assert me["products"] == []
    lamb = {e["id"]: e for e in me["looks"] if e["id"].startswith("lamb/")}
    assert len(lamb) == 4 and not any(e["unlocked"] for e in lamb.values())
    assert {e["product"] for e in lamb.values()} == {LAMB}
    assert client.put("/api/me/look", json={"look": "lamb/jade"}, headers=shop).status_code == 403

    resp = client.post("/api/store/verify", json={"jws": chain.sign(_txn()), "storefront": "USA"},
                       headers=shop)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["products"] == [LAMB]
    assert all(e["unlocked"] for e in body["looks"] if e["id"].startswith("lamb/"))
    assert not any(e["unlocked"] for e in body["looks"] if e["id"].startswith("panda/"))
    resp = client.put("/api/me/look", json={"look": "lamb/jade"}, headers=shop)
    assert resp.status_code == 200 and resp.json()["look"] == "lamb/jade"
    assert accounts_on.account_look(1) == "lamb/jade"
    with accounts_on.STORE._open() as conn:
        row = dict(conn.execute("SELECT * FROM entitlements").fetchone())
    assert (row["user_id"], row["product_id"], row["environment"], row["storefront"]) == (
        1, LAMB, "Sandbox", "USA")
    assert row["revoked_at"] is None and row["purchased_at"] > 0


@pytest.mark.parametrize("kind, product, colours", [
    ("lamb", LAMB, ("newyear", "jade", "ink", "lacquer")),
    ("panda", PANDA, ("classic", "russet", "ink", "gilded")),
    ("cat", CAT, ("white", "black", "gold", "calico")),
    ("lion", LION, ("red", "yellow", "black", "green")),
    ("rabbit", RABBIT, ("moon", "osmanthus", "jade", "lotus")),
    ("fox", FOX, ("orange", "snow", "silver", "black")),
    ("dragon", DRAGON, ("red", "jade", "indigo", "lacquer")),
])
def test_each_sold_companion_unlocks_all_its_colours(accounts_on, client, shop, chain, kind, product, colours):
    assert accounts_on.COMPANION_PRODUCTS[kind] == product and accounts_on.LOOKS[kind] == colours
    for colour in colours:
        assert accounts_on.parse_look(f"{kind}/{colour}") == (kind, colour)
    looks = {e["id"]: e for e in client.get("/api/me", headers=shop).json()["looks"] if e["id"].startswith(f"{kind}/")}
    assert list(looks) == [f"{kind}/{c}" for c in colours]
    assert not any(e["unlocked"] for e in looks.values()) and {e["product"] for e in looks.values()} == {product}
    assert client.put("/api/me/look", json={"look": f"{kind}/{colours[1]}"}, headers=shop).status_code == 403

    resp = client.post("/api/store/verify", json={"jws": chain.sign(_txn(productId=product)), "storefront": "USA"},
                       headers=shop)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["products"] == [product]
    assert [e["id"] for e in body["looks"] if e["product"] and e["unlocked"]] == list(looks)
    wanted = f"{kind}/{colours[-1]}"
    resp = client.put("/api/me/look", json={"look": wanted}, headers=shop)
    assert resp.status_code == 200 and resp.json()["look"] == wanted
    assert accounts_on.account_look(1) == wanted
    assert accounts_on.sold_look(accounts_on.STORE.user(1))


def test_the_same_purchase_twice_is_one_entitlement(accounts_on, client, shop, chain):
    token = chain.sign(_txn())
    assert client.post("/api/store/verify", json={"jws": token}, headers=shop).status_code == 200
    # a replay, and a later signing of the same purchase (a restore)
    assert client.post("/api/store/verify", json={"jws": token}, headers=shop).status_code == 200
    again = chain.sign(_txn(transactionId="2000000999", transactionReason="PURCHASE"))
    assert client.post("/api/store/verify", json={"jws": again}, headers=shop).status_code == 200
    with accounts_on.STORE._open() as conn:
        assert conn.execute("SELECT COUNT(*) FROM entitlements").fetchone()[0] == 1


def test_a_purchase_held_by_another_account_is_refused(accounts_on, client, shop, chain, keypair, monkeypatch):
    token = chain.sign(_txn())
    assert client.post("/api/store/verify", json={"jws": token}, headers=shop).status_code == 200
    private_pem, _ = keypair
    client.cookies.clear()
    other = {"cookie": _session_cookie(accounts_on, client, private_pem, sub="222", email="b@example.com")}
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "1,2")
    resp = client.post("/api/store/verify", json={"jws": token}, headers=other)
    assert resp.status_code == 409 and resp.json()["detail"] == "held_by_other"
    assert client.get("/api/me", headers=other).json()["products"] == []


def test_verify_refuses_guests_the_store_off_and_bad_input(accounts_on, client, shop, chain, monkeypatch):
    token = chain.sign(_txn())
    client.cookies.clear()
    assert client.post("/api/store/verify", json={"jws": token}).status_code == 401
    monkeypatch.setenv("STORE_ENABLED", "0")
    assert client.post("/api/store/verify", json={"jws": token}, headers=shop).status_code == 404
    assert client.get("/api/me", headers=shop).json()["features"]["store"] is False
    monkeypatch.setenv("STORE_ENABLED", "1")
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "")
    assert client.post("/api/store/verify", json={"jws": token}, headers=shop).status_code == 404
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "1")
    for bad, code in ((Chain().sign(_txn()), "bad_signature"),
                      (chain.sign(_txn(bundleId="com.other")), "wrong_app"),
                      ("x" * 10, "bad_signature")):
        resp = client.post("/api/store/verify", json={"jws": bad}, headers=shop)
        assert resp.status_code == 400 and resp.json()["detail"] == code
    with accounts_on.STORE._open() as conn:
        assert conn.execute("SELECT COUNT(*) FROM entitlements").fetchone()[0] == 0


def test_store_accounts_turns_the_store_on_for_those_accounts_alone(accounts_on, client, shop, chain, keypair,
                                                                   monkeypatch):
    monkeypatch.setenv("STORE_ENABLED", "0")
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "1,2")
    monkeypatch.setenv("STORE_ACCOUNTS", " 1, x,")
    assert accounts_on.store_allowlist() == frozenset({1})
    me = client.get("/api/me", headers=shop).json()
    assert me["features"]["store"] is True and "store_token" in me
    assert any(e["id"] == "lamb/newyear" and not e["unlocked"] for e in me["looks"])
    assert client.post("/api/store/verify", json={"jws": chain.sign(_txn())}, headers=shop).status_code == 200
    assert client.get("/api/me", headers=shop).json()["products"] == [LAMB]
    # another account the Collection is on for, but not on the list, still sees no store
    private_pem, _ = keypair
    client.cookies.clear()
    other = {"cookie": _session_cookie(accounts_on, client, private_pem, sub="222", email="b@example.com")}
    assert client.get("/api/me", headers=other).json()["features"]["store"] is False
    assert client.post("/api/store/verify", json={"jws": chain.sign(_txn(originalTransactionId="9", transactionId="9"))},
                       headers=other).status_code == 404
    # the list never opens the store to an account the Collection is off for, or to a guest
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "2")
    assert accounts_on.store_for(1) is False
    assert accounts_on.store_for(None) is False
    # with the list empty and the flag off, nobody has the store
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "1,2")
    monkeypatch.setenv("STORE_ACCOUNTS", "")
    assert accounts_on.store_for(1) is False


def test_the_china_storefront_buys_nothing(accounts_on, client, shop, chain):
    said = client.post("/api/store/verify", json={"jws": chain.sign(_txn()), "storefront": "CHN"},
                       headers=shop)
    assert said.status_code == 403
    signed = client.post("/api/store/verify", json={"jws": chain.sign(_txn(storefront="CHN"))},
                         headers=shop)
    assert signed.status_code == 403
    with accounts_on.STORE._open() as conn:
        assert conn.execute("SELECT COUNT(*) FROM entitlements").fetchone()[0] == 0


def test_a_guest_and_a_store_off_account_see_no_sold_companion(accounts_on, client, shop, monkeypatch):
    monkeypatch.setenv("STORE_ENABLED", "0")
    looks = client.get("/api/me", headers=shop).json()["looks"]
    assert not any(e["id"].partition("/")[0] in SOLD_COMPANIONS for e in looks)
    assert accounts_on.store_for(None) is False


# ------------------------------------------------------------ /api/store/notify
def test_a_refund_revokes_and_unequips(accounts_on, client, shop, chain):
    assert client.post("/api/store/verify", json={"jws": chain.sign(_txn())}, headers=shop).status_code == 200
    assert client.put("/api/me/look", json={"look": "lamb/ink"}, headers=shop).status_code == 200
    refunded = _txn(revocationDate=int(time.time() * 1000), revocationReason=0)
    resp = client.post("/api/store/notify", json=_notification(chain, "REFUND", refunded))
    assert resp.status_code == 200
    me = client.get("/api/me", headers=shop).json()
    # the refund unequips it: the account is given a free look again
    assert me["products"] == [] and me["look"] == accounts_on.first_look(1)
    assert accounts_on.account_look(1) == accounts_on.first_look(1)
    assert client.put("/api/me/look", json={"look": "lamb/ink"}, headers=shop).status_code == 403
    # the old, unrevoked JWS cannot buy it back
    resp = client.post("/api/store/verify", json={"jws": chain.sign(_txn())}, headers=shop)
    assert resp.status_code == 409 and resp.json()["detail"] == "revoked"
    # a second delivery of the same notification changes nothing
    assert client.post("/api/store/notify", json=_notification(chain, "REFUND", refunded)).status_code == 200
    # a reversed refund gives it back
    assert client.post("/api/store/notify", json=_notification(chain, "REFUND_REVERSED", _txn())).status_code == 200
    assert client.get("/api/me", headers=shop).json()["products"] == [LAMB]


def test_a_refunded_purchase_can_be_bought_again(accounts_on, client, shop, chain):
    payer = client.get("/api/me", headers=shop).json()["store_token"]
    assert client.post("/api/store/verify", json={"jws": chain.sign(_txn(appAccountToken=payer))},
                       headers=shop).status_code == 200
    refunded = _txn(appAccountToken=payer, revocationDate=int(time.time() * 1000), revocationReason=0)
    assert client.post("/api/store/notify", json=_notification(chain, "REFUND", refunded)).status_code == 200
    assert client.get("/api/me", headers=shop).json()["products"] == []
    # buying it again is a new App Store purchase: its own transaction, granted
    again = _txn(transactionId="2000000222", originalTransactionId="2000000222", appAccountToken=payer)
    resp = client.post("/api/store/verify", json={"jws": chain.sign(again)}, headers=shop)
    assert resp.status_code == 200 and resp.json()["products"] == [LAMB]
    # the refunded one still says revoked, and does not take the new one away
    resp = client.post("/api/store/verify", json={"jws": chain.sign(_txn(appAccountToken=payer))}, headers=shop)
    assert resp.status_code == 409 and resp.json()["detail"] == "revoked"
    assert client.get("/api/me", headers=shop).json()["products"] == [LAMB]


def test_a_revoke_applies_even_with_the_store_off(accounts_on, client, shop, chain, monkeypatch):
    assert client.post("/api/store/verify", json={"jws": chain.sign(_txn(productId=PANDA))},
                       headers=shop).status_code == 200
    monkeypatch.setenv("STORE_ENABLED", "0")
    revoked = _txn(productId=PANDA, revocationDate=int(time.time() * 1000))
    assert client.post("/api/store/notify", json=_notification(chain, "REVOKE", revoked)).status_code == 200
    assert accounts_on.STORE.owned_products(1) == frozenset()


def test_a_refund_before_any_claim_blocks_the_claim(accounts_on, client, shop, chain):
    refunded = _txn(originalTransactionId="77", transactionId="77",
                    revocationDate=int(time.time() * 1000))
    assert client.post("/api/store/notify", json=_notification(chain, "REFUND", refunded)).status_code == 200
    resp = client.post("/api/store/verify",
                       json={"jws": chain.sign(_txn(originalTransactionId="77", transactionId="77"))},
                       headers=shop)
    assert resp.status_code == 409


def test_a_notification_that_fails_verification_changes_nothing(accounts_on, client, shop, chain):
    assert client.post("/api/store/verify", json={"jws": chain.sign(_txn())}, headers=shop).status_code == 200
    revoked = _txn(revocationDate=int(time.time() * 1000))
    forged = _notification(Chain(), "REFUND", revoked)
    assert client.post("/api/store/notify", json=forged).status_code == 400
    # an outer payload Apple signed carrying an inner transaction it did not
    outer = chain.sign({"notificationType": "REFUND", "signedDate": int(time.time() * 1000),
                        "data": {"bundleId": "com.jerryyu.shengji", "environment": "Sandbox",
                                 "signedTransactionInfo": Chain().sign(revoked)}})
    assert client.post("/api/store/notify", json={"signedPayload": outer}).status_code == 400
    wrong_app = _notification(chain, "REFUND", revoked, bundleId="com.other")
    assert client.post("/api/store/notify", json=wrong_app).status_code == 400
    assert accounts_on.STORE.owned_products(1) == frozenset({LAMB})
    # other types are acknowledged and ignored
    assert client.post("/api/store/notify", json=_notification(chain, "CONSUMPTION_REQUEST", _txn())).status_code == 200
    assert accounts_on.STORE.owned_products(1) == frozenset({LAMB})


# ------------------------------------------------------------ the table
def test_the_entitlements_migration_snapshots_first(accounts_on, tmp_path):
    path = tmp_path / "old" / "accounts.sqlite3"
    path.parent.mkdir()
    with accounts_sqlite(path) as db:
        db.executescript(V1_SCHEMA)
    store = accounts_on.Store(path)
    # the upgrade runs every version: the current one, with every table a
    # fresh database has
    assert store.schema_version() == len(accounts_on.SCHEMA)
    fresh = accounts_on.Store(tmp_path / "fresh" / "accounts.sqlite3")
    assert fresh.schema_version() == len(accounts_on.SCHEMA)
    tables = "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    with accounts_sqlite(path) as db, accounts_sqlite(fresh.path) as new:
        assert [r[0] for r in db.execute(tables)] == [r[0] for r in new.execute(tables)]
    with accounts_sqlite(path) as db:
        cols = [r[1] for r in db.execute("PRAGMA table_info(entitlements)")]
    assert cols == ["id", "user_id", "product_id", "original_transaction_id", "transaction_id",
                    "environment", "storefront", "purchased_at", "verified_at", "revoked_at", "state_at",
                    "moved_at"]
    assert store.backup_path(1).exists()


def test_a_v11_database_gains_the_table_after_a_verified_backup(accounts_on, tmp_path):
    path = tmp_path / "v11" / "accounts.sqlite3"
    path.parent.mkdir()
    with accounts_sqlite(path) as db:
        db.executescript(V1_SCHEMA)
    accounts_on.Store(path).schema_version()
    with accounts_sqlite(path) as db:
        db.execute("DROP TABLE entitlements")
        db.execute("UPDATE schema_version SET version = 11")
        db.commit()
    for p in path.parent.glob("*.bak"):
        p.unlink()
    store = accounts_on.Store(path)
    assert store.schema_version() == len(accounts_on.SCHEMA)
    backup = store.backup_path(11)
    with accounts_sqlite(backup) as db:
        assert db.execute("SELECT MAX(version) FROM schema_version").fetchone() == (11,)
        assert db.execute("SELECT name FROM sqlite_master WHERE name = 'entitlements'").fetchone() is None


def test_purchases_follow_a_merged_device_account_and_outlive_a_deleted_one(accounts_on):
    store = accounts_on.STORE
    a = store.upsert_user(_claims(sub="s1", email="a@example.com", name="A"))
    b = store.upsert_user(_claims(sub="s2", email="b@example.com", name="B"))
    txn = {"product_id": LAMB, "original_transaction_id": "9", "transaction_id": "9",
           "environment": "Sandbox", "storefront": "USA", "purchased_at": 1.0}
    assert store.claim_entitlement(a["id"], txn) == "granted"
    assert store.owned_products(a["id"]) == frozenset({LAMB})
    with store._open() as conn:
        conn.execute("BEGIN IMMEDIATE")
        store._merge_device(conn, a["id"], b["id"])
        conn.execute("COMMIT")
    assert store.owned_products(b["id"]) == frozenset({LAMB})
    assert store.claim_entitlement(b["id"], txn) == "granted"
    assert store.delete_user(b["id"])
    with store._open() as conn:
        assert [tuple(r) for r in conn.execute("SELECT user_id, revoked_at FROM entitlements")] == [(None, None)]


# ------------------------------------------------------------ lifecycle sequences
def _signed_at(ms_offset: int) -> int:
    return int(time.time() * 1000) + ms_offset


def _notify_at(chain: Chain, kind: str, txn: dict, signed: int) -> dict:
    body = {"bundleId": "com.jerryyu.shengji", "environment": txn.get("environment", "Sandbox"),
            "signedTransactionInfo": chain.sign(txn)}
    return {"signedPayload": chain.sign({
        "notificationType": kind, "notificationUUID": f"uuid-{kind}-{signed}",
        "data": body, "version": "2.0", "signedDate": signed})}


def test_a_refund_reversed_before_any_claim_still_lets_the_buyer_claim(accounts_on, client, shop, chain):
    one = _txn(originalTransactionId="41", transactionId="41")
    refunded = dict(one, revocationDate=_signed_at(-2000))
    assert client.post("/api/store/notify", json=_notify_at(chain, "REFUND", refunded, _signed_at(-2000))).status_code == 200
    assert client.post("/api/store/notify", json=_notify_at(chain, "REFUND_REVERSED", one, _signed_at(-1000))).status_code == 200
    resp = client.post("/api/store/verify", json={"jws": chain.sign(one)}, headers=shop)
    assert resp.status_code == 200, resp.text
    assert client.get("/api/me", headers=shop).json()["products"] == [LAMB]


def test_a_late_duplicate_refund_after_its_reversal_changes_nothing(accounts_on, client, shop, chain):
    assert client.post("/api/store/verify", json={"jws": chain.sign(_txn())}, headers=shop).status_code == 200
    refunded = _txn(revocationDate=_signed_at(-3000))
    refund = _notify_at(chain, "REFUND", refunded, _signed_at(-3000))
    assert client.post("/api/store/notify", json=refund).status_code == 200
    assert accounts_on.STORE.owned_products(1) == frozenset()
    assert client.post("/api/store/notify", json=_notify_at(chain, "REFUND_REVERSED", _txn(), _signed_at(-1000))).status_code == 200
    assert accounts_on.STORE.owned_products(1) == frozenset({LAMB})
    # Apple redelivers the first refund after its reversal: older, so ignored
    assert client.post("/api/store/notify", json=refund).status_code == 200
    assert client.get("/api/me", headers=shop).json()["products"] == [LAMB]
    # and a reversal delivered before its refund leaves the refund in force
    two = _txn(originalTransactionId="52", transactionId="52", productId=PANDA)
    assert client.post("/api/store/verify", json={"jws": chain.sign(two)}, headers=shop).status_code == 200
    late_reversal = _notify_at(chain, "REFUND_REVERSED", two, _signed_at(-5000))
    newer_refund = _notify_at(chain, "REFUND", dict(two, revocationDate=_signed_at(-4000)), _signed_at(-4000))
    assert client.post("/api/store/notify", json=newer_refund).status_code == 200
    assert client.post("/api/store/notify", json=late_reversal).status_code == 200
    assert PANDA not in client.get("/api/me", headers=shop).json()["products"]


def test_a_duplicate_refund_before_any_claim_keeps_the_purchase_unclaimable(accounts_on, client, shop, chain):
    one = _txn(originalTransactionId="63", transactionId="63")
    refund = _notify_at(chain, "REFUND", dict(one, revocationDate=_signed_at(-2000)), _signed_at(-2000))
    for _ in range(2):
        assert client.post("/api/store/notify", json=refund).status_code == 200
    assert client.post("/api/store/verify", json={"jws": chain.sign(one)}, headers=shop).status_code == 409
    assert client.get("/api/me", headers=shop).json()["products"] == []


def test_deleting_the_account_keeps_the_refund_record(accounts_on, client, shop, chain, keypair, monkeypatch):
    assert client.post("/api/store/verify", json={"jws": chain.sign(_txn())}, headers=shop).status_code == 200
    refund = _notify_at(chain, "REFUND", _txn(revocationDate=_signed_at(-1000)), _signed_at(-1000))
    assert client.post("/api/store/notify", json=refund).status_code == 200
    assert accounts_on.STORE.delete_user(1)
    with accounts_on.STORE._open() as conn:
        row = conn.execute("SELECT user_id, revoked_at FROM entitlements").fetchone()
    assert row["user_id"] is None and row["revoked_at"] is not None
    # a new account presenting the old, unrevoked JWS is still refused
    private_pem, _ = keypair
    client.cookies.clear()
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "1,2")
    other = {"cookie": _session_cookie(accounts_on, client, private_pem, sub="333", email="c@example.com")}
    resp = client.post("/api/store/verify", json={"jws": chain.sign(_txn())}, headers=other)
    assert resp.status_code == 409 and resp.json()["detail"] == "revoked"


def test_an_unrefunded_purchase_restores_onto_a_new_account_after_deletion(accounts_on, client, shop, chain, keypair, monkeypatch):
    token = client.get("/api/me", headers=shop).json()["store_token"]
    bought = chain.sign(_txn(appAccountToken=token))
    assert client.post("/api/store/verify", json={"jws": bought}, headers=shop).status_code == 200
    assert accounts_on.STORE.delete_user(1)
    private_pem, _ = keypair
    client.cookies.clear()
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "2")
    other = {"cookie": _session_cookie(accounts_on, client, private_pem, sub="444", email="d@example.com")}
    resp = client.post("/api/store/verify", json={"jws": bought}, headers=other)
    assert resp.status_code == 200, resp.text
    assert client.get("/api/me", headers=other).json()["products"] == [LAMB]


def test_a_refunded_purchase_of_a_deleted_payer_is_not_released(accounts_on, client, shop, chain, keypair, monkeypatch):
    token = client.get("/api/me", headers=shop).json()["store_token"]
    bought = chain.sign(_txn(appAccountToken=token))
    assert client.post("/api/store/verify", json={"jws": bought}, headers=shop).status_code == 200
    refund = _notify_at(chain, "REFUND", _txn(appAccountToken=token, revocationDate=_signed_at(-1000)), _signed_at(-1000))
    assert client.post("/api/store/notify", json=refund).status_code == 200
    assert accounts_on.STORE.delete_user(1)
    private_pem, _ = keypair
    client.cookies.clear()
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "2")
    other = {"cookie": _session_cookie(accounts_on, client, private_pem, sub="445", email="f@example.com")}
    resp = client.post("/api/store/verify", json={"jws": bought}, headers=other)
    assert resp.status_code == 409 and resp.json()["detail"] == "revoked"
    assert client.get("/api/me", headers=other).json()["products"] == []


def test_a_purchase_signed_for_a_merged_device_account_reaches_the_survivor(accounts_on, client, shop, chain):
    store = accounts_on.STORE
    device = store.upsert_user(_claims(sub="dev1", email="dev@example.com", name="Dev"))
    device_token = store.store_token(device["id"])
    # bought on the device account, never delivered; then the device account links into account 1
    pending = chain.sign(_txn(originalTransactionId="101", transactionId="101", appAccountToken=device_token))
    with store._open() as conn:
        conn.execute("BEGIN IMMEDIATE")
        store._merge_device(conn, device["id"], 1)
        conn.execute("COMMIT")
    resp = client.post("/api/store/verify", json={"jws": pending}, headers=shop)
    assert resp.status_code == 200, resp.text
    assert client.get("/api/me", headers=shop).json()["products"] == [LAMB]
    # the survivor's own token is unchanged and the device's still resolves to it
    with store._open() as conn:
        assert tuple(conn.execute("SELECT status, user_id FROM store_tokens WHERE token = ?", (device_token,)).fetchone()) == ("merged", 1)


def test_a_purchase_for_a_live_payer_is_settled_only_once_the_payer_has_it(accounts_on, client, shop, chain, keypair, monkeypatch):
    token = client.get("/api/me", headers=shop).json()["store_token"]
    refunded = _txn(originalTransactionId="111", transactionId="111", appAccountToken=token)
    refund = _notify_at(chain, "REFUND", dict(refunded, revocationDate=_signed_at(-1000)), _signed_at(-1000))
    assert client.post("/api/store/notify", json=refund).status_code == 200
    private_pem, _ = keypair
    client.cookies.clear()
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "1,2")
    other = {"cookie": _session_cookie(accounts_on, client, private_pem, sub="446", email="g@example.com")}
    resp = client.post("/api/store/verify", json={"jws": chain.sign(refunded)}, headers=other)
    assert resp.status_code == 409 and resp.json()["detail"] == "revoked"
    assert accounts_on.STORE.owned_products(1) == frozenset()


def test_sandbox_grants_disappear_when_only_production_is_enabled(accounts_on, client, shop, chain, monkeypatch):
    assert client.post("/api/store/verify", json={"jws": chain.sign(_txn())}, headers=shop).status_code == 200
    assert client.put("/api/me/look", json={"look": "lamb/jade"}, headers=shop).status_code == 200
    monkeypatch.setenv("STORE_ENVIRONMENTS", "Production")
    me = client.get("/api/me", headers=shop).json()
    assert me["products"] == [] and me["look"] == "tractor/red"
    assert client.put("/api/me/look", json={"look": "lamb/ink"}, headers=shop).status_code == 403
    # a Production purchase still counts
    prod = _txn(originalTransactionId="75", transactionId="75", productId=PANDA, environment="Production")
    assert client.post("/api/store/verify", json={"jws": chain.sign(prod)}, headers=shop).status_code == 200
    assert client.get("/api/me", headers=shop).json()["products"] == [PANDA]


# ------------------------------------------------------------ round two
def test_a_reversal_before_any_claim_and_before_its_older_refund_keeps_the_purchase_claimable(
        accounts_on, client, shop, chain):
    one = _txn(originalTransactionId="81", transactionId="81")
    reversal = _notify_at(chain, "REFUND_REVERSED", one, _signed_at(-1000))
    older_refund = _notify_at(chain, "REFUND", dict(one, revocationDate=_signed_at(-2000)), _signed_at(-2000))
    assert client.post("/api/store/notify", json=reversal).status_code == 200
    assert client.post("/api/store/notify", json=older_refund).status_code == 200
    resp = client.post("/api/store/verify", json={"jws": chain.sign(one)}, headers=shop)
    assert resp.status_code == 200, resp.text
    assert client.get("/api/me", headers=shop).json()["products"] == [LAMB]


def test_a_stale_refund_leaves_the_seat_look_alone(accounts_on, client, shop, chain):
    assert client.post("/api/store/verify", json={"jws": chain.sign(_txn())}, headers=shop).status_code == 200
    refund = _notify_at(chain, "REFUND", _txn(revocationDate=_signed_at(-3000)), _signed_at(-3000))
    assert client.post("/api/store/notify", json=refund).status_code == 200
    assert client.post("/api/store/notify", json=_notify_at(chain, "REFUND_REVERSED", _txn(), _signed_at(-1000))).status_code == 200
    assert client.put("/api/me/look", json={"look": "lamb/ink"}, headers=shop).status_code == 200
    assert accounts_on.account_look(1) == "lamb/ink"
    assert client.post("/api/store/notify", json=refund).status_code == 200      # redelivered, older
    assert accounts_on.account_look(1) == "lamb/ink"
    assert client.get("/api/me", headers=shop).json()["look"] == "lamb/ink"


@pytest.mark.parametrize("look, product", [
    ("lamb/jade", LAMB), ("rabbit/lotus", RABBIT), ("fox/silver", FOX), ("dragon/indigo", DRAGON),
])
def test_seats_and_leaderboard_rows_show_only_an_owned_look(accounts_on, client, shop, chain, monkeypatch, look, product):
    from shengji.api import ratings

    signed = {"jws": chain.sign(_txn(productId=product))}
    assert client.post("/api/store/verify", json=signed, headers=shop).status_code == 200
    assert client.put("/api/me/look", json={"look": look}, headers=shop).status_code == 200
    _rounds_at(accounts_on.STORE, 1, [time.time() - 60])
    board = ratings.leaderboard(accounts_on.STORE, "all", 1)
    assert board["me"]["look"] == look
    assert {r["look"] for r in board["players"]} == {look}
    monkeypatch.setenv("STORE_ENVIRONMENTS", "Production")
    accounts_on.STORE.seen_looks.clear()
    with client.websocket_connect("/ws", headers=shop) as ws:
        ws.send_json({"type": "create_room"})
        assert _drain(ws, "room")["players"][0]["look"] == "tractor/red"
    assert accounts_on.account_look(1) == "tractor/red"
    board = ratings.leaderboard(accounts_on.STORE, "all", 1)
    assert board["me"]["look"] == "tractor/red"
    assert {r["look"] for r in board["players"]} <= {"tractor/red"}


def test_the_account_token_binds_a_purchase_to_its_payer(accounts_on, client, shop, chain, keypair, monkeypatch):
    payer = client.get("/api/me", headers=shop).json()["store_token"]
    assert isinstance(payer, str) and len(payer) == 36
    assert client.get("/api/me", headers=shop).json()["store_token"] == payer      # stable
    private_pem, _ = keypair
    client.cookies.clear()
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "1,2")
    other = {"cookie": _session_cookie(accounts_on, client, private_pem, sub="555", email="e@example.com")}
    assert client.get("/api/me", headers=other).json()["store_token"] != payer
    # the payer's purchase presented by another account: the payer gets it, the presenter does not
    bought = chain.sign(_txn(appAccountToken=payer))
    resp = client.post("/api/store/verify", json={"jws": bought}, headers=other)
    assert resp.status_code == 409 and resp.json()["detail"] == "held_by_other"
    assert client.get("/api/me", headers=other).json()["products"] == []
    assert accounts_on.STORE.owned_products(1) == frozenset({LAMB})
    assert client.post("/api/store/verify", json={"jws": bought}, headers=shop).status_code == 200
    # a token this server never issued grants nobody, and records nothing (retryable)
    stray = chain.sign(_txn(originalTransactionId="91", transactionId="91", productId=PANDA,
                            appAccountToken="00000000-0000-4000-8000-000000000000"))
    resp = client.post("/api/store/verify", json={"jws": stray}, headers=shop)
    assert resp.status_code == 409 and resp.json()["detail"] == "unknown_token"
    assert PANDA not in accounts_on.STORE.owned_products(1)
    with accounts_on.STORE._open() as conn:
        assert conn.execute("SELECT COUNT(*) FROM entitlements WHERE original_transaction_id = '91'").fetchone()[0] == 0


def test_a_guest_or_store_off_account_gets_no_token(accounts_on, client, shop, monkeypatch):
    monkeypatch.setenv("STORE_ENABLED", "0")
    assert client.get("/api/me", headers=shop).json().get("store_token") is None


def test_the_refusal_reasons_say_which_are_permanent():
    from shengji.api import purchases

    assert purchases.PERMANENT_REFUSALS == frozenset({"held_by_other", "revoked", "wrong_app"})


# ------------------------------------------------------------ signed-in buyers only
def _device_session(accounts_on, client, monkeypatch) -> tuple[dict, int]:
    from tests.test_device_accounts import _cookie, _create

    monkeypatch.setenv("SHENGJI_DEVICE_ACCOUNTS", "1")
    resp = _create(client)
    assert resp.status_code == 200
    cookie = {"cookie": _cookie(resp)}
    device_id = max(r["id"] for r in [accounts_on.STORE.user(i) for i in range(1, 5)] if r)
    monkeypatch.setenv("COLLECTION_ACCOUNTS", f"1,{device_id}")
    return cookie, device_id


def test_a_device_account_sees_the_shop_but_gets_no_token_and_cannot_buy(accounts_on, client, shop, chain, monkeypatch):
    client.cookies.clear()
    device, device_id = _device_session(accounts_on, client, monkeypatch)
    me = client.get("/api/me", headers=device).json()
    assert me["linked"] is False and me["features"]["store"] is True
    assert "store_token" not in me
    resp = client.post("/api/store/verify", json={"jws": chain.sign(_txn(originalTransactionId="121", transactionId="121"))},
                       headers=device)
    assert resp.status_code == 409 and resp.json()["detail"] == "sign_in_required"
    with accounts_on.STORE._open() as conn:
        assert conn.execute("SELECT COUNT(*) FROM entitlements").fetchone()[0] == 0
    from shengji.api import purchases
    assert "sign_in_required" not in purchases.PERMANENT_REFUSALS


@pytest.mark.parametrize("product", [LAMB, RABBIT, FOX, DRAGON])
def test_a_transaction_refused_to_a_device_account_is_delivered_after_it_links(accounts_on, client, shop, chain,
                                                                              monkeypatch, product):
    store = accounts_on.STORE
    signed_in = shop
    client.cookies.clear()
    device, device_id = _device_session(accounts_on, client, monkeypatch)
    pending = chain.sign(_txn(originalTransactionId="131", transactionId="131", productId=product))
    assert client.post("/api/store/verify", json={"jws": pending}, headers=device).json()["detail"] == "sign_in_required"
    # the player signs in with Apple or Google: the device account merges into the signed-in one
    with store._open() as conn:
        conn.execute("BEGIN IMMEDIATE")
        store._merge_device(conn, device_id, 1)
        conn.execute("COMMIT")
    client.cookies.clear()
    resp = client.post("/api/store/verify", json={"jws": pending}, headers=signed_in)
    assert resp.status_code == 200, resp.text
    assert client.get("/api/me", headers=signed_in).json()["products"] == [product]


def test_the_shops_sign_in_entry_point_is_a_known_telemetry_source():
    from shengji.api import telemetry

    assert "shop" in telemetry.SIGNIN_FROM


# ------------------------------------------------------------ the store's ids
def test_the_store_allowlist_has_each_sold_companion(accounts_on):
    assert accounts_on.COMPANION_PRODUCTS == SOLD_COMPANIONS


def test_an_old_goat_look_or_product_is_refused(accounts_on, client, shop, chain):
    a = accounts_on
    # nothing was ever sold as the Goat, so its ids are simply unknown
    for old in ("goat/newyear", "goat/jade", "panda/bamboo", "panda/snow", "panda/lantern"):
        assert a.parse_look(old) is None
        assert a.look_id({"look_companion": old.split("/")[0], "look_colour": old.split("/")[1]}) == a.DEFAULT_LOOK
        assert client.put("/api/me/look", json={"look": old}, headers=shop).status_code == 400
    resp = client.post("/api/store/verify", json={"jws": chain.sign(_txn(productId="com.jerryyu.shengji.companion.goat"))},
                       headers=shop)
    assert resp.status_code == 400 and resp.json()["detail"] == "unknown_product"


def test_me_says_the_date_each_owned_companion_was_bought_and_nothing_more(accounts_on, client, shop, chain):
    nov27 = 1795780800000           # 2026-11-27 12:00 UTC, in ms
    assert client.get("/api/me", headers=shop).json()["purchased_on"] == {}
    bought = _txn(purchaseDate=nov27, originalPurchaseDate=nov27)
    assert client.post("/api/store/verify", json={"jws": chain.sign(bought)}, headers=shop).status_code == 200
    me = client.get("/api/me", headers=shop).json()
    assert me["purchased_on"] == {LAMB: "2026-11-27"}
    # a date only: no transaction id, no time, anywhere in the payload
    assert "2000000111" not in str(me) and "12:00" not in str(me)
    # a refunded purchase is no longer owned, so it has no date
    refunded = _txn(purchaseDate=nov27, originalPurchaseDate=nov27,
                    revocationDate=int(time.time() * 1000), revocationReason=0)
    assert client.post("/api/store/notify", json=_notification(chain, "REFUND", refunded)).status_code == 200
    assert client.get("/api/me", headers=shop).json()["purchased_on"] == {}


# ------------------------------------------------------------ complimentary companions
def _entitlement_rows(a) -> int:
    with a.STORE._open() as conn:
        return conn.execute("SELECT COUNT(*) FROM entitlements").fetchone()[0]


def test_a_comp_account_owns_every_sold_companion_without_an_entitlement(accounts_on, client, shop, monkeypatch):
    a = accounts_on
    monkeypatch.setenv("STORE_COMP_ACCOUNTS", " 7, 1 ,x")
    every = set(SOLD_COMPANIONS.values())
    assert a.comp_products(1) == every and a.comp_products(2) == frozenset()
    assert a.comp_products(None) == frozenset()
    assert a.STORE.owned_products(1) == every
    assert a.STORE.owned_products(1, environments=()) == every
    assert a.STORE.owned_by([1, 2]) == {1: every}
    me = client.get("/api/me", headers=shop).json()
    assert me["products"] == sorted(every) and me["gifts"] == sorted(every)
    assert me["purchased_on"] == {}
    sold = [e for e in me["looks"] if e["product"]]
    assert sold and all(e["unlocked"] for e in sold)      # no Buy for any of them
    resp = client.put("/api/me/look", json={"look": "panda/gilded"}, headers=shop)
    assert resp.status_code == 200 and resp.json()["look"] == "panda/gilded"
    assert a.account_look(1) == "panda/gilded"
    assert _entitlement_rows(a) == 0


def test_a_comp_account_that_also_bought_shows_the_purchase_not_a_gift(accounts_on, client, shop, chain, monkeypatch):
    monkeypatch.setenv("STORE_COMP_ACCOUNTS", "1")
    resp = client.post("/api/store/verify", json={"jws": chain.sign(_txn())}, headers=shop)
    assert resp.status_code == 200 and _entitlement_rows(accounts_on) == 1
    me = resp.json()
    assert me["gifts"] == sorted(set(SOLD_COMPANIONS.values()) - {LAMB})
    assert set(me["purchased_on"]) == {LAMB}


def test_taking_the_id_out_takes_the_gift_away(accounts_on, client, shop, monkeypatch):
    from shengji.api import ratings

    a = accounts_on
    monkeypatch.setenv("STORE_COMP_ACCOUNTS", "1")
    assert client.put("/api/me/look", json={"look": "lamb/ink"}, headers=shop).status_code == 200
    _rounds_at(a.STORE, 1, [time.time() - 60])
    assert ratings.leaderboard(a.STORE, "all", 1)["me"]["look"] == "lamb/ink"
    with client.websocket_connect("/ws", headers=shop) as ws:
        ws.send_json({"type": "create_room"})
        assert _drain(ws, "room")["players"][0]["look"] == "lamb/ink"

    monkeypatch.delenv("STORE_COMP_ACCOUNTS")
    a.STORE.seen_looks.clear()
    me = client.get("/api/me", headers=shop).json()
    assert me["products"] == [] and me["gifts"] == [] and me["look"] == a.DEFAULT_LOOK
    assert client.put("/api/me/look", json={"look": "lamb/ink"}, headers=shop).status_code == 403
    with client.websocket_connect("/ws", headers=shop) as ws:
        ws.send_json({"type": "create_room"})
        assert _drain(ws, "room")["players"][0]["look"] == a.DEFAULT_LOOK
    assert ratings.leaderboard(a.STORE, "all", 1)["me"]["look"] == a.DEFAULT_LOOK
    assert a.STORE.owned_by([1]) == {}
    assert _entitlement_rows(a) == 0


# ------------------------------------------------------------ the request limits
NEW_IN_THE_REVIEWED_BUILD = [
    ({"look": "rabbit/moon"}, RABBIT), ({"look": "fox/orange"}, FOX), ({"look": "dragon/red"}, DRAGON),
    *(({"board": b}, f"com.jerryyu.shengji.board.{b}") for b in ("newyear", "market", "koi"))]


@pytest.fixture
def till(shop, chain, request):
    """``shop``'s session, the chain that signs, and the fixtures imported above."""
    return SimpleNamespace(session=shop, chain=chain, **{
        name: request.getfixturevalue(name) for name in ("accounts_on", "client", "keypair")})


def _present(till, product: str, session=None):
    """One hand-over of ``product``'s own transaction, as Buy and Restore both send it."""
    return till.client.post("/api/store/verify", headers=session or till.session, json={
        "storefront": "USA", "jws": till.chain.sign(_txn(productId=product, transactionId=product,
                                                         originalTransactionId=product))})


def _wear(till, **change) -> int:
    return till.client.put("/api/me/look", json=change, headers=till.session).status_code


def _sign_in(till) -> int:
    return till.client.post("/api/auth/google", json={"credential": _sign(till.keypair[0], _claims())}).status_code


def test_six_items_are_bought_used_and_restored_within_a_minute(till, monkeypatch):
    """App Review's walk from one address: ``shop`` signs in, each item is
    bought and used, then Restore presents all six again."""
    monkeypatch.setenv("BOARDS_ACCESS", "1")
    walk = []
    for change, product in NEW_IN_THE_REVIEWED_BUILD:
        walk.append(_present(till, product).status_code)
        walk.append(_wear(till, **change))
    restored = [_present(till, product) for _, product in NEW_IN_THE_REVIEWED_BUILD]
    assert walk == [200] * 12 and [r.status_code for r in restored] == [200] * 6
    assert set(restored[-1].json()["products"]) == {product for _, product in NEW_IN_THE_REVIEWED_BUILD}


def test_everything_owned_is_restored_twice_and_every_look_tried_on(till, monkeypatch):
    from shengji.api import boards

    monkeypatch.setenv("BOARDS_ACCESS", "1")
    sold = [*till.accounts_on.COMPANION_PRODUCTS.values(), *boards.BOARD_PRODUCTS.values()]
    # bought, then restored twice
    assert [_present(till, p).status_code for p in sold * 3] == [200] * (3 * len(sold))
    tries = [{"look": e["id"]} for e in till.client.get("/api/me", headers=till.session).json()["looks"] if e["unlocked"]]
    tries += [{"board": b} for b in boards.BOARD_PRODUCTS]
    assert len(tries) > 40
    assert {_wear(till, **t) for t in tries} == {200}


def test_sign_in_alone_spends_the_sign_in_limit(till):
    """``shop`` spent one of the ten; purchases, looks and names spend none,
    and a spent sign-in limit refuses none of them."""
    def others() -> list[int]:
        return [code for _ in range(4) for code in (
            _present(till, LAMB).status_code, _wear(till, look="lamb/jade"),
            till.client.patch("/api/me", json={"display_name": "Cap"}, headers=till.session).status_code)]

    assert others() == [200] * 12
    assert [_sign_in(till) for _ in range(10)] == [200] * 9 + [429]
    assert till.client.delete("/api/me", headers=till.session).status_code == 429
    assert others() == [200] * 12


def test_a_flood_of_verifications_is_refused_by_account_then_by_address(till, monkeypatch):
    monkeypatch.setenv("COLLECTION_ACCOUNTS", "1,2")

    def flood(session: dict, n: int) -> list[int]:
        return [till.client.post("/api/store/verify", json={"jws": "x"}, headers=session).status_code
                for _ in range(n)]

    assert flood(till.session, 121) == [400] * 120 + [429]
    till.client.cookies.clear()
    other = {"cookie": _session_cookie(till.accounts_on, till.client, till.keypair[0], sub="222", email="b@example.com")}
    assert _present(till, LAMB, other).status_code == 200, "another account behind the address still buys"
    till.client.cookies.clear()
    assert flood({}, 479) == [401] * 478 + [429]
    assert _present(till, PANDA, other).status_code == 429


def test_a_flood_of_look_changes_is_refused(till):
    codes = [_wear(till, look="bun/taro") for _ in range(241)]
    assert codes == [200] * 240 + [429]
