"""Which iOS app version to update to, for the page's prompt
(``web/src/appUpdate.ts``). Two settings, both unset by default, which shows
nobody anything:

``APP_UPDATE=1.0.8:15.0``: the version to suggest and the oldest iOS it
installs on. Set it once ``scripts/check_app_update.py`` finds that version in
every country's App Store.

``APP_LEAST=1.0.2``: the least version that still works. An older app is asked
to update and cannot go on without. It counts only beside ``APP_UPDATE``, and
never above the version that one names, so nobody is held with nothing to
install.

The page compares versions, not the server: apps up to 1.0.1 name none in
their User-Agent, and only the page knows it is in the app.
"""
from __future__ import annotations

import os
import re

UPDATE_ENV, LEAST_ENV = "APP_UPDATE", "APP_LEAST"
_VERSION = r"\d{1,4}\.\d{1,4}(?:\.\d{1,4})?"
_UPDATE = re.compile(rf"({_VERSION}):(\d{{1,2}}\.\d{{1,2}})")


def _parts(version: str) -> list[int]:
    return [int(n) for n in f"{version}.0".split(".")[:3]]


def fields() -> dict[str, dict[str, str]]:
    """What ``/api/auth/config`` says: ``app_update`` as ``{to, ios}`` and, when it is set, ``least``.
    Nothing while it is off or unreadable."""
    update = _UPDATE.fullmatch(os.environ.get(UPDATE_ENV, "").strip())
    if update is None:
        return {}
    to, ios = update.groups()
    least = os.environ.get(LEAST_ENV, "").strip()
    held = re.fullmatch(_VERSION, least) and _parts(least) <= _parts(to)
    return {"app_update": {"to": to, "ios": ios, **({"least": least} if held else {})}}
