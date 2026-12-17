"""House bots: seats the server fills itself, deciding on the same seat
view a remote bot receives.

A bot answers three questions on a view: which declaration to show (None
to pass), which eight cards to bury and which cards to play. The table
hands each call its own ``random.Random``, derived from the game's secret
seed and the decision, so a decision repeats exactly when a game is
rebuilt from its log.
"""
from __future__ import annotations

import random
from collections.abc import Mapping
from typing import Any, Protocol

from ..engine.round import KITTY_SIZE

View = Mapping[str, Any]


class Bot(Protocol):
    async def declare(self, view: View, rng: random.Random) -> list[str] | None: ...

    async def bury(self, view: View, rng: random.Random) -> list[str]: ...

    async def play(self, view: View, rng: random.Random) -> list[str]: ...


class RandomBot:
    """Never declares, buries eight cards at random and plays uniformly
    from the view's listed legal actions."""

    async def declare(self, view: View, rng: random.Random) -> list[str] | None:  # noqa: ARG002
        return None

    async def bury(self, view: View, rng: random.Random) -> list[str]:
        return rng.sample(list(view["round"]["hand"]), KITTY_SIZE)

    async def play(self, view: View, rng: random.Random) -> list[str]:
        return list(rng.choice(view["decision"]["legal"]["actions"]))


HOUSE_POLICIES = {"random": RandomBot}


def house_bot(policy: str) -> Bot:
    """The bot a house row's ``house_policy`` names."""
    return HOUSE_POLICIES[policy]()
