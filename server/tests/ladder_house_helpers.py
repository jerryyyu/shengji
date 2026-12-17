"""The model worker's builder for tests, imported in its child process: the
server's own build path (``model_worker.build_house_bot``) over cheap bots.
``SHENGJI_BOT`` names the served bot (the tests use ``smart``), and
Standard's scorer package is the synthetic one the test names in
``OSJ_TEST_SF_PACKAGE`` with its sha256 in ``OSJ_TEST_SF_SHA256``. A policy
named in ``OSJ_TEST_HANG`` never finishes building, and with
``OSJ_TEST_SLOW_S`` set every play takes that long. A policy named in
``OSJ_TEST_UNREBUILDABLE`` raises ``Unreconstructable`` on every play after
the first trick, as a view the worker cannot rebuild does."""
from __future__ import annotations

import os
import time
from typing import Any

BUILDER = "tests.ladder_house_helpers:build"


def build(policy: str, seed: int) -> Any:
    from shengji.api import server
    from shengji.ladder.model_worker import build_house_bot
    package = os.environ.get("OSJ_TEST_SF_PACKAGE")
    if package:
        server.RELAXED_SF_PACKAGE = package
        server.RELAXED_SF_SHA256 = os.environ["OSJ_TEST_SF_SHA256"]
    if os.environ.get("OSJ_TEST_HANG") == policy:
        time.sleep(3600)
    bot = build_house_bot(policy, seed)
    if os.environ.get("OSJ_TEST_UNREBUILDABLE") == policy:
        return _Unrebuildable(bot)
    slow = float(os.environ.get("OSJ_TEST_SLOW_S", "0"))
    return _Slow(bot, slow) if slow else bot


class _Unrebuildable:
    def __init__(self, bot: Any) -> None:
        self.bot = bot
        self.policy_name = bot.policy_name

    def decide_declare(self, rnd: Any, seat: int, *, final: bool = False) -> Any:
        return self.bot.decide_declare(rnd, seat, final=final)

    def decide_bury(self, rnd: Any, seat: int) -> Any:
        return self.bot.decide_bury(rnd, seat)

    def decide_play(self, rnd: Any, seat: int) -> Any:
        from shengji.ladder.view import Unreconstructable
        if rnd.history:
            raise Unreconstructable("a view the test cannot rebuild")
        return self.bot.decide_play(rnd, seat)


class _Slow:
    def __init__(self, bot: Any, seconds: float) -> None:
        self.bot = bot
        self.seconds = seconds
        self.policy_name = bot.policy_name

    def decide_declare(self, rnd: Any, seat: int, *, final: bool = False) -> Any:
        return self.bot.decide_declare(rnd, seat, final=final)

    def decide_bury(self, rnd: Any, seat: int) -> Any:
        return self.bot.decide_bury(rnd, seat)

    def decide_play(self, rnd: Any, seat: int) -> Any:
        time.sleep(self.seconds)
        return self.bot.decide_play(rnd, seat)
