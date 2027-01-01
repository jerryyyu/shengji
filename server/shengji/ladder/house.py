"""House bots: seats the server fills itself, deciding on the same seat
view a remote bot receives.

A bot answers three questions on a view: which declaration to show (None
to pass), which eight cards to bury and which cards to play. The table
hands each call its own ``random.Random``, derived from the game's secret
seed and the decision, so a decision repeats exactly when a game is
rebuilt from its log.

Random runs inline. Heuristic is the hand-written ``SmartBot``: it needs
no model, so it decides in a thread of the server process, on a round
rebuilt from the view by the worker's own ``decide_on_view``. Standard and
R56 run a model, so they decide in the ``ModelWorker`` child process. A bot
that cannot answer raises ``HouseUnavailable`` and the table autoplays that
decision.
"""
from __future__ import annotations

import asyncio
import random
from collections.abc import Mapping
from typing import Any, Protocol

from ..ai.smart import SmartBot
from ..engine.round import KITTY_SIZE
from .config import MODEL_POLICIES
from .model_worker import HouseUnavailable, Kind, ModelWorker, decide_on_view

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


class HeuristicHouseBot:
    """``SmartBot`` on a round rebuilt from the view, each unseen card dealt
    from a seed drawn from the table's generator, so it sees only what a
    remote bot sees. It keeps no state between decisions, so one instance
    serves every seat."""

    def __init__(self) -> None:
        self.bot = SmartBot()

    async def _ask(self, kind: Kind, view: View, rng: random.Random) -> list[str] | None:
        seed = rng.getrandbits(63)
        try:
            return await asyncio.to_thread(decide_on_view, self.bot, kind, view, seed=seed)
        except Exception as exc:
            raise HouseUnavailable(f"the bot raised {type(exc).__name__}", error=type(exc).__name__) from exc

    async def declare(self, view: View, rng: random.Random) -> list[str] | None:
        return await self._ask("declare", view, rng)

    async def bury(self, view: View, rng: random.Random) -> list[str]:
        return _cards(await self._ask("bury", view, rng))

    async def play(self, view: View, rng: random.Random) -> list[str]:
        return _cards(await self._ask("play", view, rng))


class ModelBot:
    """Standard or R56: each decision goes to the worker, with a seed drawn
    from the table's generator for rebuilding the round."""

    def __init__(self, policy: str, worker: ModelWorker) -> None:
        self.policy = policy
        self.worker = worker

    async def _ask(self, kind: Kind, view: View, rng: random.Random) -> list[str] | None:
        return await self.worker.decide(self.policy, kind, view, seed=rng.getrandbits(63))

    async def declare(self, view: View, rng: random.Random) -> list[str] | None:
        return await self._ask("declare", view, rng)

    async def bury(self, view: View, rng: random.Random) -> list[str]:
        return _cards(await self._ask("bury", view, rng))

    async def play(self, view: View, rng: random.Random) -> list[str]:
        return _cards(await self._ask("play", view, rng))


def _cards(cards: list[str] | None) -> list[str]:
    if not cards:
        raise HouseUnavailable("the bot chose no cards")
    return cards


HOUSE_POLICIES = frozenset(("random", "heuristic", *MODEL_POLICIES))
NAMES = {"random": "House Random", "heuristic": "House Heuristic", "standard": "House Standard", "r56": "House R56"}


def house_bot(policy: str, worker: ModelWorker | None = None) -> Bot:
    """The bot a house row's ``house_policy`` names; a model policy needs
    the worker it decides in."""
    if policy == "random":
        return RandomBot()
    if policy == "heuristic":
        return HeuristicHouseBot()
    if policy not in MODEL_POLICIES or worker is None:
        raise KeyError(policy)
    return ModelBot(policy, worker)
