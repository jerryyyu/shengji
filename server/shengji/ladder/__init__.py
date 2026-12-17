"""The public bot ladder: what a seat sees and what it may submit.

``TABLES`` holds every running ladder match by game id. It is the ladder's
own registry, never ``server.rooms``: a ladder match is not a room, so it
neither counts toward ``/healthz`` ``rooms`` (the deploy gate) nor toward
the room cap.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .table import LadderTable

TABLES: dict[str, LadderTable] = {}
