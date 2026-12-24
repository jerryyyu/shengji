"""Which account holds an App Store purchase, decided in one transaction.

A purchase (an original transaction) belongs to at most one account. Whoever
holds it already keeps it. One that nobody holds goes to the account Apple
signed as its payer (``appAccountToken``, or the account that one was linked
into), and to the presenter when the token names nobody or an account since
deleted. Callers hold the connection and its immediate transaction, so two
claims at once are decided one after the other.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any, NamedTuple


class Shown(NamedTuple):
    """The verified purchase ``txn`` (``purchases.transaction``) that the
    account ``presenter`` presents."""
    presenter: int
    txn: Mapping[str, Any]
    now: float


class Claim(NamedTuple):
    """``granted``: the presenter holds it now. ``revoked``: Apple refunded
    or revoked it. ``held_by_other``: another account holds it.
    ``unknown_token``: its token was never issued here, and nothing was
    recorded."""
    outcome: str


def _payer(conn: sqlite3.Connection, presenter: int, token: str | None) -> int | None:
    """The account a purchase nobody holds goes to; None for a token never issued here."""
    if token is None:
        return presenter
    row = conn.execute("SELECT status, user_id FROM store_tokens WHERE token = ?", (token.lower(),)).fetchone()
    if row is None:
        return None
    return presenter if row["status"] == "deleted" else int(row["user_id"])


def _bind(conn: sqlite3.Connection, shown: Shown, *, known: bool) -> int | None:
    """Give a purchase nobody holds, recorded before when ``known``, to the
    account that paid for it; that account, or None, and nothing recorded, for
    a token never issued here."""
    txn, payer = shown.txn, _payer(conn, shown.presenter, shown.txn.get("account_token"))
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


def claim(conn: sqlite3.Connection, shown: Shown) -> Claim:
    """Settle the purchase ``shown``."""
    row = conn.execute("SELECT user_id, revoked_at FROM entitlements WHERE original_transaction_id = ?",
                       (shown.txn["original_transaction_id"],)).fetchone()
    holder = None if row is None else row["user_id"]
    if holder is None:
        holder = _bind(conn, shown, known=row is not None)
    if holder is None:
        return Claim("unknown_token")
    if row is not None and row["revoked_at"] is not None:
        return Claim("revoked")
    if holder == shown.presenter:
        return Claim("granted")
    return Claim("held_by_other")
