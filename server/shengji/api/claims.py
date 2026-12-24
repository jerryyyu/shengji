"""Which account holds an App Store purchase, decided in one transaction.

A purchase (an original transaction) belongs to at most one account. Whoever
holds it already keeps it. One that nobody holds goes to the account Apple
signed as its payer (``appAccountToken``, or the account that one was linked
into), and to the presenter when the token names nobody or an account since
deleted. Callers hold the connection and its immediate transaction, so two
claims at once are decided one after the other.

A Restore or a Buy (``restore``) also takes a purchase off an account with no
Apple or Google sign-in: a phone's own account, which nobody can sign in to
from another phone. Apple's signature is the proof that the presenter has the
Apple ID that paid. It moves at most once in ``MOVE_EVERY`` seconds, and never
off an account that has a sign-in. The holder is looked at before the token,
which goes on naming the account that paid. The request names the account it was
sent for by that account's own token (``account``): one that reaches this
server under another session, as when somebody else signed in while it was on
its way, settles nothing. One that names nobody goes to the payer Apple signed
or, while device accounts buy (``named_only``), to nobody. What was given to the old account
(``gifts``) moves with it; an account with only a gift has no purchase to show,
so its gift cannot be moved this way.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable, Collection, Mapping
from typing import Any, NamedTuple

from . import boards, gifts
from .looks import COMPANION_PRODUCTS

# A purchase moves off a device account at most once in this many seconds.
MOVE_EVERY = 86400


class Asked(NamedTuple):
    """How a purchase is handed over: ``account``, the token of whoever it was
    sent for; ``restore``, by a Restore or a Buy of theirs, which needs that;
    and ``named_only``, that nothing falls to the presenter unless it was."""
    account: str | None = None
    restore: bool = False
    named_only: bool = False


# As every purchase was handed over before device accounts bought.
PLAINLY = Asked()


class Shown(NamedTuple):
    """The verified purchase ``txn`` (``purchases.transaction``) that the
    account ``presenter`` presents, as ``asked``. ``comped`` says what an
    account owns with no row here (``accounts.comp_products``)."""
    presenter: int
    txn: Mapping[str, Any]
    now: float
    environments: Collection[str]
    asked: Asked = PLAINLY
    comped: Callable[[int], Collection[str]] = lambda _user_id: ()


class Claim(NamedTuple):
    """``granted``: the presenter holds it now. ``revoked``: Apple refunded
    or revoked it. ``held_by_other``: another account holds it.
    ``other_account``: it was sent for another account than the presenter, and
    nothing was recorded. ``moved_recently``: it moved within ``MOVE_EVERY`` and may again later.
    ``unknown_token``: its token was never issued here, and nothing was
    recorded. ``moved_from`` is the account it was taken off."""
    outcome: str
    moved_from: int | None = None


def migrate(conn: sqlite3.Connection) -> None:
    """Add ``entitlements.moved_at``: when the purchase last moved off a
    device account by a Restore or a Buy, NULL for one that never did."""
    if "moved_at" not in {r[1] for r in conn.execute("PRAGMA table_info(entitlements)")}:
        conn.execute("ALTER TABLE entitlements ADD COLUMN moved_at REAL NULL")


def _signed_in(conn: sqlite3.Connection, user_id: int) -> bool:
    """Whether the account has an Apple or Google sign-in."""
    row = conn.execute("SELECT google_sub, apple_sub FROM users WHERE id = ?", (user_id,)).fetchone()
    return row["google_sub"] is not None or row["apple_sub"] is not None


def _payer(conn: sqlite3.Connection, shown: Shown) -> int | None:
    """The account a purchase nobody holds goes to; None for a token never
    issued here, and for one that names no living payer when it is not known
    whom it was sent for."""
    token = shown.txn.get("account_token")
    presenter = None if shown.asked.named_only and shown.asked.account is None else shown.presenter
    if token is None:
        return presenter
    row = conn.execute("SELECT status, user_id FROM store_tokens WHERE token = ?", (token.lower(),)).fetchone()
    if row is None:
        return None
    return presenter if row["status"] == "deleted" else int(row["user_id"])


def _put_away(conn: sqlite3.Connection, user_id: int, products: Collection[str], *, shown: Shown) -> None:
    """Take each of ``products`` the account no longer owns out of use. It owns
    what ``Store.owned_products`` says: a purchase from an environment that
    counts, a gift, or a grant by the server's setting."""
    rows = conn.execute(
        f"""SELECT product_id FROM entitlements WHERE user_id = ? AND revoked_at IS NULL
                AND environment IN ({",".join("?" * len(shown.environments))})
            UNION SELECT product_id FROM given_products WHERE user_id = ?""", (user_id, *shown.environments, user_id))
    for product in {*products} - {r["product_id"] for r in rows} - {*shown.comped(user_id)}:
        companion = next((c for c, p in COMPANION_PRODUCTS.items() if p == product), None)
        conn.execute("UPDATE users SET look_companion = NULL, look_colour = NULL WHERE id = ? AND look_companion = ?",
                     (user_id, companion))
        conn.execute("UPDATE users SET board = NULL WHERE id = ? AND board = ?", (user_id, boards.board_of(product)))


def _move(conn: sqlite3.Connection, holder: int, shown: Shown, *, again: bool) -> Claim:
    """Move the purchase, and what was given to ``holder``, to the presenter;
    nothing changes for one ``holder`` had before this claim (``again``) that
    moved within ``MOVE_EVERY``."""
    key = shown.txn["original_transaction_id"]
    at = conn.execute("SELECT moved_at FROM entitlements WHERE original_transaction_id = ?", (key,)).fetchone()["moved_at"]
    if again and at is not None and shown.now - at < MOVE_EVERY:
        return Claim("moved_recently")
    given = gifts.carry(conn, holder, shown.presenter, now=shown.now, environments=shown.environments)
    conn.execute("UPDATE entitlements SET user_id = ?, moved_at = ? WHERE original_transaction_id = ?",
                 (shown.presenter, shown.now, key))
    _put_away(conn, holder, {shown.txn["product_id"], *given}, shown=shown)
    return Claim("granted", holder)


def _bind(conn: sqlite3.Connection, shown: Shown, *, known: bool) -> int | None:
    """Give a purchase nobody holds, recorded before when ``known``, to the
    account that paid for it; that account, or None, and nothing recorded, for
    a token never issued here."""
    txn, payer = shown.txn, _payer(conn, shown)
    if payer is not None and known:
        conn.execute("UPDATE entitlements SET user_id = ? WHERE original_transaction_id = ? AND revoked_at IS NULL",
                     (payer, txn["original_transaction_id"]))
    elif payer is not None:
        conn.execute(
            """INSERT INTO entitlements(user_id, product_id, original_transaction_id,
                   transaction_id, environment, storefront, purchased_at, verified_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (payer, txn["product_id"], txn["original_transaction_id"], txn["transaction_id"], txn["environment"],
             txn.get("storefront"), float(txn["purchased_at"]), shown.now))
    return payer


def _sent_for(conn: sqlite3.Connection, shown: Shown) -> bool:
    """Whether the presenter is who the request was sent for, where it says or must say."""
    if shown.asked.account is None:
        return not shown.asked.restore
    return conn.execute("SELECT 1 FROM store_tokens WHERE token = ? AND user_id = ? AND status = 'live'",
                        (shown.asked.account.lower(), shown.presenter)).fetchone() is not None


def claim(conn: sqlite3.Connection, shown: Shown) -> Claim:
    """Settle the purchase ``shown``."""
    if not _sent_for(conn, shown):
        return Claim("other_account")
    row = conn.execute("SELECT user_id, revoked_at FROM entitlements WHERE original_transaction_id = ?",
                       (shown.txn["original_transaction_id"],)).fetchone()
    holder = None if row is None else row["user_id"]
    held = holder is not None
    if holder is None:
        holder = _bind(conn, shown, known=row is not None)
    if holder is None:
        return Claim("unknown_token")
    if row is not None and row["revoked_at"] is not None:
        return Claim("revoked")
    if holder != shown.presenter and shown.asked.restore and not _signed_in(conn, holder):
        return _move(conn, holder, shown, again=held)
    return Claim("granted" if holder == shown.presenter else "held_by_other")
