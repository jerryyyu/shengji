"""Winter Pines, given to every account made before one moment.

``WINTER_GIFT_AT`` is that moment, UTC, written ``2026-12-31T05:00:00Z`` and in
no other form; unset or anything else, nothing is given. Once it has passed,
an account made before it is given the board the first time what it owns is
read or changed (``settle``), in one ``given_products`` row. From then on the
row alone is what it owns the board by: a setting later unset or moved takes
nothing back. An account that another was linked into counts from the older
of the two (``users.oldest_created_at``), and one whose gift went with a
restored purchase as one made too late for it (``carry``). Nothing sweeps the accounts, so
none can be passed over: one that comes back late is given it then.

A gift is no purchase: it has no ``entitlements`` row, so no sale, refund or
restore counts it. ``seen_at`` is when the player was shown it, on any device;
an account that had bought the board by then has nothing to be shown.

``WINTER_GIFT_FROM``, in the same form, opens the gift before that moment and
moves neither who is given it nor the sale: an account made between the two is
given it as well. Unset, malformed or later, it does nothing.

The board goes on sale at ``WINTER_GIFT_AT``, to the accounts made since
(``on_sale``), so no player pays for what they are about to be given.
``WINTER_REVIEW=1`` offers it before then in the apps ``BOARDS_ACCESS`` covers,
so that App Review can buy it. It gives nothing, and StoreKit prices the board
only in Apple's sandbox until Apple has approved and released it.
Callers hold the connection.
"""
from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import time
from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from . import boards

log = logging.getLogger(__name__)

GIFT_ENV = "WINTER_GIFT_AT"
FROM_ENV = "WINTER_GIFT_FROM"
REVIEW_ENV = "WINTER_REVIEW"
GIFT_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
GIFT_PRODUCT = boards.BOARD_PRODUCTS[boards.GIFT_BOARD]

# One row per product given to an account.
_GIVEN_PRODUCTS = """CREATE TABLE IF NOT EXISTS given_products (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    product_id TEXT NOT NULL,
    given_at REAL NOT NULL,
    seen_at REAL NULL,
    PRIMARY KEY (user_id, product_id)) WITHOUT ROWID"""


@lru_cache(maxsize=8)
def _moment(raw: str, env: str = GIFT_ENV) -> int | None:
    try:
        at = datetime.strptime(raw, GIFT_FORMAT).replace(tzinfo=UTC)
        if at.strftime(GIFT_FORMAT) == raw:
            return int(at.timestamp())
    except ValueError:
        pass
    log.warning("%s is not a UTC time like 2026-12-31T05:00:00Z; it does nothing", env)
    return None


def _setting(env: str) -> int | None:
    raw = os.environ.get(env, "")
    return _moment(raw, env) if raw else None


def _open(now: float) -> int | None:
    """The moment an account must be older than, once ``now`` is in the time
    the gift is given; None before then, and without a well-formed setting."""
    at = _setting(GIFT_ENV)
    if at is None:
        return None
    return at if now >= min(at, _setting(FROM_ENV) or at) else None


def _passed(now: float) -> int | None:
    """The setting as unix time once ``now`` has reached it; None before
    then, and when it is unset or malformed."""
    at = _setting(GIFT_ENV)
    return at if at is not None and now >= at else None


def on_sale(row: Mapping[str, Any], user_agent: str | None = None) -> bool:
    """Whether the board is sold to the account ``row``: once the moment has
    passed, to one made since. An older one is given it instead. Before then,
    to anyone in the app ``user_agent`` that the boards' switch covers, while
    ``WINTER_REVIEW`` is ``1``."""
    at = _passed(time.time())
    if at is None:
        return os.environ.get(REVIEW_ENV) == "1" and boards.app_covered(user_agent)
    return (row.get("oldest_created_at") or row["created_at"]) >= at


def migrate(conn: sqlite3.Connection) -> None:
    """Add ``given_products`` and ``users.oldest_created_at``: when the oldest
    account linked into this one was made, NULL for one none was."""
    conn.execute(_GIVEN_PRODUCTS)
    if "oldest_created_at" not in {r[1] for r in conn.execute("PRAGMA table_info(users)")}:
        conn.execute("ALTER TABLE users ADD COLUMN oldest_created_at INTEGER NULL")


def settle(conn: sqlite3.Connection, user_ids: Collection[int], environments: Collection[str]) -> None:
    """Write the gift of each of ``user_ids`` that is due it and has none, as
    already seen to one holding a purchase of it from ``environments``. Run
    before their gifts are read or their purchases change; with none due,
    which is every time but an account's first, it only reads. A row that
    cannot be written is logged and left for the next time: a gift never stops
    a sign-in."""
    now = time.time()
    at = _open(now)
    if at is None or not user_ids:
        return
    due = f"""FROM users u WHERE u.id IN ({",".join("?" * len(user_ids))})
              AND COALESCE(u.oldest_created_at, u.created_at) < ? AND NOT EXISTS (
                  SELECT 1 FROM given_products g WHERE g.user_id = u.id AND g.product_id = ?)"""
    whose = (*user_ids, at, GIFT_PRODUCT)
    if conn.execute(f"SELECT 1 {due} LIMIT 1", whose).fetchone() is None:
        return
    try:
        conn.execute(
            f"""INSERT OR IGNORE INTO given_products(user_id, product_id, given_at, seen_at)
                SELECT u.id, ?, ?, (
                    SELECT ? FROM entitlements e
                    WHERE e.user_id = u.id AND e.product_id = ? AND e.revoked_at IS NULL
                    AND e.environment IN ({",".join("?" * len(environments))}) LIMIT 1) {due}""",
            (GIFT_PRODUCT, now, now, GIFT_PRODUCT, *environments, *whose))
    except sqlite3.OperationalError as exc:
        log.warning("gift not written (%s)", type(exc).__name__)


def given(conn: sqlite3.Connection, user_id: int, environments: Collection[str]) -> dict[str, float | None]:
    """The products given to the account, one due it now included, each with
    when its player was shown it."""
    settle(conn, (user_id,), environments)
    return {r["product_id"]: r["seen_at"] for r in conn.execute(
        "SELECT product_id, seen_at FROM given_products WHERE user_id = ?", (user_id,))}


def gift_id(row: Mapping[str, Any], product: str) -> str:
    """The name of the gift of ``product`` to the account ``row``, and to no
    other: the app says it back once it was shown (``Store.gift_shown``)."""
    return hashlib.sha256(f"gift:{row['id']}:{row['created_at']}:{product}".encode()).hexdigest()[:32]


def mark_seen(conn: sqlite3.Connection, user_id: int, product: str, *, now: float) -> None:
    """The player was shown the gift of ``product``; the first time stands."""
    conn.execute("UPDATE given_products SET seen_at = ? WHERE user_id = ? AND product_id = ? AND seen_at IS NULL",
                 (now, user_id, product))


def merge(conn: sqlite3.Connection, device_id: int, target_id: int, *, environments: Collection[str]) -> None:
    """Move ``device_id``'s gifts to ``target_id``, seen when either was, and
    keep the older of their creation times, by which the target may now be due one."""
    conn.execute(
        """INSERT INTO given_products(user_id, product_id, given_at, seen_at)
           SELECT ?, product_id, given_at, seen_at FROM given_products WHERE user_id = ?
           ON CONFLICT(user_id, product_id) DO UPDATE SET seen_at = COALESCE(seen_at, excluded.seen_at)""",
        (target_id, device_id))
    conn.execute(
        """UPDATE users SET oldest_created_at = (
               SELECT MIN(COALESCE(oldest_created_at, created_at)) FROM users WHERE id IN (?, ?))
           WHERE id = ?""", (device_id, target_id, target_id))
    settle(conn, (target_id,), environments)


def carry(conn: sqlite3.Connection, old_id: int, new_id: int, *, now: float, environments: Collection[str]) -> list[str]:
    """Move ``old_id``'s gifts to ``new_id`` by the rule of ``merge``, when a
    purchase is restored off ``old_id``, which lives on: from now on it counts
    as made now, or at ``WINTER_GIFT_AT`` while that is to come, so it is never
    given again what it gave away. Moving back
    returns the gift and its date the same way, so one gift stays one. The
    products moved; none, and no date changed, for an account with no gift."""
    settle(conn, (old_id, new_id), environments)
    products = [r["product_id"] for r in conn.execute("SELECT product_id FROM given_products WHERE user_id = ?", (old_id,))]
    if products:
        merge(conn, old_id, new_id, environments=environments)
        conn.execute("DELETE FROM given_products WHERE user_id = ?", (old_id,))
        conn.execute("UPDATE users SET oldest_created_at = ? WHERE id = ?", (max(int(now), _setting(GIFT_ENV) or 0), old_id))
    return products


def waiting(row: Mapping[str, Any], held: Mapping[str, float | None], untold: Collection[str]) -> dict[str, str | None]:
    """What ``/api/me`` says of a gift (``given``) the player has not been
    shown, among the products ``untold`` they may be told of: its board and
    its ``gift_id``; nothing for none."""
    product = next((p for p, seen in held.items() if seen is None and p in untold), None)
    return {} if product is None else {"gift_waiting": boards.board_of(product), "gift_id": gift_id(row, product)}
