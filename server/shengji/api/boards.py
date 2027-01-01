"""The table boards: which exist, which are sold, and who is shown them.

A board is how one player's own screen draws the table. It is stored on the
account (``users.board``) and sent only to that account (``/api/me``).
Others see one thing of it, the ring its player's picture wears (``RINGS``):
the board's name on their seat and their leaderboard row, to viewers the
switch covers too (``rings.py``). Its art and its taps are nobody else's, and
no watcher, replay or leaderboard is told of either. ``web/src/boards/registry.ts``
mirrors ``BOARDS`` by hand and ``tests/test_boards.py`` holds the two equal.

``BOARDS_ACCESS`` is the one switch: unset or empty, no account is shown a
board, sold one or told that they exist; ``all`` turns them on for everyone
the Collection is on for; a comma-separated list of account ids, for those
accounts alone. The word ``classic`` in that list gives everyone, guests
included, the default board's lamp and deck and nothing else. ``app:1.0.7`` in
it turns the boards on in the iOS app from that version up: for its guests, and
for each account seen in one since this process started (``saw_app``), wherever
that account then plays. Apple reviews a build this way before anyone else has it.
``soon:all`` in it shows the boards to everyone the Collection is on for, guests
included, with every sold one they do not own as coming (``boards_soon``); whoever
the rest of the list covers is answered as without it.
``inkwash:13`` in it shows account 13, where the boards are on for it, that one
``soon`` board, to look at and put in use for nothing (``previews``). A ``soon``
board is named to nobody else, by any response, and is no product: nobody is
sold one, and its ring is not sent to a table.
"""
from __future__ import annotations

import mimetypes
import os
import re
from collections.abc import Collection, Mapping

from .looks import STORE_BUNDLE_ID
from .telemetry import app_version

DEFAULT_BOARD = "classic"
# Each board's sale state, in Collection order: ``free``, ``sold`` (one
# non-consumable App Store product) or ``soon`` (being made: shown to nobody
# but an account the switch gives it to, ``previews``).
BOARDS: dict[str, str] = {
    "classic": "free",
    "parlour": "sold",
    "newyear": "sold",
    "market": "sold",
    "koi": "sold",
    "teahouse": "soon",
    "moon": "soon",
    "inkwash": "soon",
}
PRODUCT_PREFIX = f"{STORE_BUNDLE_ID}.board."
# The last part of a board's product id where it is not the board's own id:
# Winter Pines is ``parlour`` here and ``winter`` in the App Store.
PRODUCT_NAMES = {"parlour": "winter"}
BOARD_PRODUCTS: dict[str, str] = {
    b: PRODUCT_PREFIX + PRODUCT_NAMES.get(b, b) for b, sale in BOARDS.items() if sale == "sold"}
# The sold boards not on sale until ``gifts.on_sale`` says so: shown as coming
# meanwhile. A purchase Apple has charged for is granted all the same.
HELD = ("parlour",)
# The board given to every account made before one moment (``gifts``).
GIFT_BOARD = "parlour"
ACCESS_ENV = "BOARDS_ACCESS"
SOUNDS_ENV = "BOARD_SOUNDS"
# The clips' type, for the static files: a slim image has no system type table, and Python 3.12's own has no .m4a.
mimetypes.add_type("audio/mp4", ".m4a")
# The boards that put a ring round their player's picture, as others see it: none that is ``soon``.
RINGS = frozenset({"parlour", "newyear", "market", "koi"})
# The ring of each account this process has seen, so a seat needs no database read.
seen_rings: dict[int, str] = {}
APP_ENTRY = re.compile(r"app:(\d{1,4}(?:\.\d{1,4}){1,2})")
# The accounts this process has seen in an app version the switch covers.
app_accounts: set[int] = set()


def _listed() -> set[str]:
    return {p.strip() for p in os.environ.get(ACCESS_ENV, "").split(",")}


def boards_enabled() -> bool:
    """The boards are on for everyone the Collection is on for."""
    return "all" in _listed()


def coming_enabled() -> bool:
    """Everyone is shown the boards, the sold ones as coming (``soon:all``)."""
    return "soon:all" in _listed()


def shown_to_all() -> bool:
    """Everyone the Collection is on for, guests too, is shown the boards."""
    return boards_enabled() or coming_enabled()


def offered(user_id: int) -> bool:
    """Whether ``user_id`` is offered the boards on sale: on for all, its id
    listed, or met in a covered app. Anyone else shown them sees them as coming."""
    return boards_enabled() or named(user_id) or by_app(user_id)


def boards_listed(user_id: int) -> bool:
    """Whether the switch shows ``user_id`` the boards."""
    return offered(user_id) or coming_enabled()


def named(user_id: int) -> bool:
    """Whether the switch lists ``user_id`` by its own id."""
    return str(user_id) in _listed()


def previews(user_id: int | None) -> list[str]:
    """The ``soon`` boards the switch gives ``user_id`` to look at (``inkwash:13``)."""
    return [b for b, sale in BOARDS.items() if sale == "soon" and f"{b}:{user_id}" in _listed()]


def held_back(user_id: int, owned: Collection[str], *, held: bool) -> list[str]:
    """The boards ``user_id`` is shown as coming, less those among the products
    ``owned``: every sold one for an account ``offered`` none; for any other
    but one listed by id, those on sale to nobody yet, while ``held``."""
    if not offered(user_id):
        coming: Collection[str] = BOARD_PRODUCTS
    else:
        coming = HELD if held and not named(user_id) else ()
    return [b for b in coming if BOARD_PRODUCTS[b] not in owned]


def _parts(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in version.split("."))


def _least_app() -> tuple[int, ...] | None:
    """The lowest app version the switch turns the boards on in; None for no app."""
    return min((_parts(m.group(1)) for entry in _listed() if (m := APP_ENTRY.fullmatch(entry))), default=None)


def app_covered(user_agent: str | None) -> bool:
    """Whether ``user_agent`` is an app the switch turns the boards on in."""
    version, least = app_version(user_agent), _least_app()
    return version is not None and least is not None and _parts(version) >= least


def by_app(user_id: int | None) -> bool:
    """Whether the switch covers ``user_id`` for the app it was met in, as it does App Review's."""
    return user_id in app_accounts and _least_app() is not None


def saw_app(user_id: int | None, user_agent: str | None) -> None:
    """Remember an account met in an app the switch covers."""
    if user_id is not None and app_covered(user_agent):
        app_accounts.add(user_id)


def classic_enabled() -> bool:
    """The default board's own widgets are on for everyone, whoever is shown the others."""
    return boards_enabled() or DEFAULT_BOARD in _listed()


def sounds_for(user_id: int | None) -> bool:
    """Whether a tap on a board makes its sound for ``user_id`` (None: a guest), by
    ``BOARD_SOUNDS``: empty, nobody; ``all``, everyone; account ids, those. It
    shows nobody a board: whoever has none hears nothing."""
    listed = {p.strip() for p in os.environ.get(SOUNDS_ENV, "").split(",")}
    return "all" in listed or (user_id is not None and str(user_id) in listed)


def guest_fields(user_agent: str | None, *, store: bool, held: bool) -> dict[str, object]:
    """What ``/api/auth/config`` says is offered to someone signed out: that the
    ``store`` is on, and, where the boards are shown to everyone or in the app
    asking, the boards and those not on sale to them yet (``held_back``)."""
    offers = boards_enabled() or app_covered(user_agent)
    soon: Collection[str] = (HELD if held else ()) if offers else BOARD_PRODUCTS if coming_enabled() else ()
    return {**({"store": True} if store else {}), **({"boards": True} if offers or coming_enabled() else {}),
            **({"boards_soon": list(soon)} if soon else {})}


def features(user_id: int | None, *, shown: bool) -> dict[str, bool]:
    """What ``/api/me`` says is on for ``user_id``, who is ``shown`` the boards or not."""
    return {**({"boards": True} if shown else {}), **({"sounds": True} if sounds_for(user_id) else {})}


def usable(board: object) -> bool:
    """Whether ``board`` names one that can be put in use (free or sold)."""
    return isinstance(board, str) and BOARDS.get(board, "soon") != "soon"


def owns(board: str, owned: Collection[str], given: Collection[str] = ()) -> bool:
    """Whether an account holding the products ``owned``, and ``given`` those
    ``previews``, may use ``board``."""
    return board in given or (usable(board) and (board not in BOARD_PRODUCTS or BOARD_PRODUCTS[board] in owned))


def shown_board(stored: object, owned: Collection[str], given: Collection[str] = ()) -> str:
    """The board an account's stored choice draws: ``DEFAULT_BOARD`` for none,
    one no longer offered, or a sold one whose product is not in ``owned``, or
    one being made that is not among the ``previews`` it is ``given``."""
    return stored if isinstance(stored, str) and owns(stored, owned, given) else DEFAULT_BOARD


def account_fields(row: Mapping[str, object], owned: Collection[str], *, held: bool) -> dict[str, object]:
    """What ``/api/me`` says of boards to the account ``row``, which is shown
    them: the one in use, any it cannot buy yet, while ``held``, for one
    the switch lists by id the board whose gift it may look at early, and
    those being made that it may look at (``previews``)."""
    user_id = int(str(row["id"]))
    soon, given = held_back(user_id, owned, held=held), previews(user_id)
    return {"board": shown_board(row.get("board"), owned, given), **({"boards_soon": soon} if soon else {}),
            **({"gift_preview": GIFT_BOARD} if named(user_id) else {}), **({"boards_preview": given} if given else {})}


def board_of(product_id: str) -> str | None:
    return next((b for b, p in BOARD_PRODUCTS.items() if p == product_id), None)


def remember_ring(row: Mapping[str, object], owned: Collection[str]) -> None:
    """Keep the ring of ``row``'s account, which owns the products ``owned``."""
    board, user_id = shown_board(row.get("board"), owned), int(str(row["id"]))
    if board in RINGS:
        seen_rings[user_id] = board
    else:
        seen_rings.pop(user_id, None)


def forget_ring(user_id: int | None, board: str | None) -> None:
    """A purchase was revoked: its ``board``'s ring goes with it."""
    if user_id is not None and board is not None and seen_rings.get(user_id) == board:
        del seen_rings[user_id]
