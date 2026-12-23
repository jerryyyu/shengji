"""The ring a player's board puts round their picture (``boards.RINGS``): the
one thing of a board anyone else is told of.

It is one optional ``ring`` on a person's seat, in the ``state`` frame and in a
waiting table's ``table`` frame, and on their leaderboard row, naming the
board. Before launch only a viewer the boards' switch covers is sent any; no
bot, no seat its person left, no watcher and no rerun has one. A seat holder's
right to it is read as their look is (``accounts.remember_look``) and kept in
``boards.seen_rings``; a leaderboard row's is read with the row (``worn``)."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Protocol

from . import accounts, boards


class Holder(Protocol):
    """A seat of a room, or a queue connection."""
    user_id: int | None


def seen_by(user_id: int | None) -> bool:
    """Whether a viewer is sent the rings at their table: once the boards are
    on for everyone, guests too; before that, an account the switch covers."""
    return boards.boards_enabled() or accounts.boards_for(user_id)


def account_ring(user_id: int | None) -> str | None:
    """The board whose ring an account's picture wears; None for a guest, a
    board with none, and an account the boards are off for."""
    return boards.seen_rings.get(user_id) if user_id is not None and accounts.boards_for(user_id) else None


def worn(store: accounts.Store, rows: Iterable[Mapping[str, Any]], viewer: int | None) -> dict[int, dict[str, str]]:
    """By account id, the ``ring`` fields of the ``users`` rows ``rows`` (their
    ``id`` and ``board``) that ``viewer`` is sent, each held to what its account
    owns now. Nothing more is read for a viewer who is sent none."""
    if not seen_by(viewer):
        return {}
    chosen = {int(r["id"]): r["board"] for r in rows if r["board"] in boards.RINGS and accounts.boards_for(int(r["id"]))}
    owned = store.owned_by(chosen) if chosen else {}
    return {user: {"ring": board} for user, board in chosen.items() if boards.owns(board, owned.get(user, frozenset()))}


def field(holder: Holder | None, *, shown: bool) -> dict[str, str]:
    """The ``ring`` field of the seat or queue place ``holder`` has, for a
    viewer who is ``shown`` rings (``seen_by``): no field at all for none."""
    if not shown or holder is None or getattr(holder, "is_bot", False) or getattr(holder, "left_by_choice", False):
        return {}
    ring = account_ring(holder.user_id)
    return {} if ring is None else {"ring": ring}
