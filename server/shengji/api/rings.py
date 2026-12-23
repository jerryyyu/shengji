"""The ring a player's board puts round their picture (``boards.RINGS``): the
one thing of a board their table is told of.

It is one optional ``ring`` on a person's seat, in the ``state`` frame and in a
waiting table's ``table`` frame, naming the board. Before launch only a viewer
the boards' switch covers is sent any; no bot, no seat its person left, no
watcher and no rerun has one. The holder's right to it is read as their look
is (``accounts.remember_look``) and kept in ``boards.seen_rings``."""
from __future__ import annotations

from typing import Protocol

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


def field(holder: Holder | None, *, shown: bool) -> dict[str, str]:
    """The ``ring`` field of the seat or queue place ``holder`` has, for a
    viewer who is ``shown`` rings (``seen_by``): no field at all for none."""
    if not shown or holder is None or getattr(holder, "is_bot", False) or getattr(holder, "left_by_choice", False):
        return {}
    ring = account_ring(holder.user_id)
    return {} if ring is None else {"ring": ring}
