"""The model worker's builder for tests, imported in its child process: the
server's own build path (``model_worker.build_house_bot``) over cheap bots.
``SHENGJI_BOT`` names the served bot (the tests use ``smart``), and
Standard's scorer package is the synthetic one the test names in
``OSJ_TEST_SF_PACKAGE`` with its sha256 in ``OSJ_TEST_SF_SHA256``. A policy
named in ``OSJ_TEST_HANG`` never finishes building."""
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
    return build_house_bot(policy, seed)
