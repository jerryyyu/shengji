"""``SHENGJI_RELEASE`` in an environment: which release it names, what may stand beside it, and the
settings it stands for.

Everything that reads the line uses these functions.  This file imports only the standard library, so
the trajectory runner and the iOS payload can load it by path: importing the ``shengji`` package picks
the engine from the process environment, which both set up first.
"""
from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

RELEASE = "SHENGJI_RELEASE"
#: the settings a release replaces: each is a whole name or the start of one
BOT_SETTINGS = ("SHENGJI_BOT", "SHENGJI_PV_", "SHENGJI_CWV_")
#: names with this ending tell the tests where a package file is; they are not settings
TEST_PATH_SUFFIX = "_PACKAGE_PATH"


class ReleaseError(ValueError):
    """The environment or a release file does not say which bot to play."""


def release_number(env: Mapping[str, str]) -> int | None:
    """The number of the release ``env`` names, or None."""
    raw = env.get(RELEASE, "")
    if not raw:
        return None
    if not raw.isascii() or not raw.isdigit():
        raise ReleaseError(f"{RELEASE} is a release number such as 57, not {raw!r}")
    return int(raw)


def is_bot_setting(key: str) -> bool:
    return not key.endswith(TEST_PATH_SUFFIX) and (key == BOT_SETTINGS[0] or key.startswith(BOT_SETTINGS[1:]))


def refuse_bot_settings(env: Mapping[str, str]) -> None:
    """Refuse a bot setting beside a release; an empty one sets nothing."""
    left = sorted(key for key, value in env.items() if value and is_bot_setting(key))
    if left:
        raise ReleaseError(f"{RELEASE} defines the whole bot; remove {', '.join(left)}")


def read_manifest(number: int, directory: Path) -> dict[str, Any]:
    """Release ``number``'s manifest in ``directory``; refuses a file that holds another release."""
    path = directory / f"r{number}.json"
    manifest: dict[str, Any] = json.loads(path.read_text())
    if manifest["release"] != number:
        raise ReleaseError(f"{path.name} holds release {manifest['release']}")
    return manifest


def fly_settings(fly: Path, directory: Path | None = None) -> dict[str, str]:
    """``fly``'s ``[env]``, every value a string, with its release line written out as that release's
    settings.  The release file is in ``directory``, by default that of the checkout ``fly`` is in, so
    another checkout's ``fly.toml`` never takes this one's."""
    env = {str(key): str(value) for key, value in tomllib.loads(fly.read_text())["env"].items()}
    number = release_number(env)
    if number is None:
        return env
    refuse_bot_settings(env)
    beside = {key: value for key, value in env.items() if key != RELEASE and not is_bot_setting(key)}
    return {**read_manifest(number, directory or fly.parent / "server" / "releases")["env"], **beside}
