"""The release this server plays.

``SHENGJI_RELEASE`` names it and ``releases/r<N>.json`` defines it: ``bot_name`` and ``recipe``
(`train.bot_recipe`).  `register` builds the bot from that recipe when the server starts, checks
every model file against the recipe's sha256, and refuses a release set beside a bot setting, so a
setting left behind cannot look as if it still did something.

Without ``SHENGJI_RELEASE`` the served bot is ``SHENGJI_BOT``, any name in the registry.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import releases
from .train.bot_recipe import (
    BotRecipe,
    HeuristicBury,
    RecipeError,
    ShortlistBury,
    WideValueBury,
    read_recipe,
    short_name,
)

RELEASE = "SHENGJI_RELEASE"
MODEL_DIR = "SHENGJI_MODEL_DIR"
#: the settings a release replaces: each is a whole name or the start of one
BOT_SETTINGS = ("SHENGJI_BOT", "SHENGJI_PV_", "SHENGJI_CWV_")
#: names with this ending tell the tests where a package file is; they are not settings
TEST_PATH_SUFFIX = "_PACKAGE_PATH"


@dataclass(frozen=True)
class ServedRelease:
    number: int
    name: str
    recipe: BotRecipe


@lru_cache(maxsize=4)
def read_release(number: int) -> ServedRelease:
    """Release ``number``, from its file."""
    manifest = releases.load(number)
    if manifest["release"] != number:
        raise RecipeError(f"{releases.manifest_path(number).name} holds release {manifest['release']}")
    if "recipe" not in manifest:
        raise RecipeError(f"release {number} has no recipe, so the server cannot play it")
    return ServedRelease(number, manifest["bot_name"], read_recipe(manifest["recipe"]))


def served_release(env: Mapping[str, str] | None = None) -> ServedRelease | None:
    """The release ``env`` (default: this process's) names, or None."""
    env = os.environ if env is None else env
    raw = env.get(RELEASE, "")
    if not raw:
        return None
    if not raw.isascii() or not raw.isdigit():
        raise RecipeError(f"{RELEASE} is a release number such as 57, not {raw!r}")
    return read_release(int(raw))


def served_bot_name(env: Mapping[str, str] | None = None) -> str:
    """The name of the bot an Advanced room builds."""
    env = os.environ if env is None else env
    release = served_release(env)
    return env.get("SHENGJI_BOT", "mc") if release is None else release.name


def refuse_bot_settings(env: Mapping[str, str]) -> None:
    """Refuse a bot setting beside a release."""
    left = sorted(key for key in env if env[key] and not key.endswith(TEST_PATH_SUFFIX) and (
        key == BOT_SETTINGS[0] or key.startswith(BOT_SETTINGS[1:])))
    if left:
        raise RecipeError(f"{RELEASE} defines the whole bot; remove {', '.join(left)}")


def model_path(package_file: str, env: Mapping[str, str] | None = None) -> str:
    """Where the model file ``package_file`` is."""
    env = os.environ if env is None else env
    return str(Path(env.get(MODEL_DIR) or releases.VOLUME_PREFIX) / package_file)


def register(registry: dict[str, Any], env: Mapping[str, str] | None = None) -> str | None:
    """Add the bot of the release ``env`` names to ``registry`` and return its name."""
    env = os.environ if env is None else env
    release = served_release(env)
    if release is None:
        return None
    refuse_bot_settings(env)
    from .train.bot_recipe_build import long_name, served_factory
    if release.name not in (long_name(release.recipe), short_name(release.number, release.recipe)):
        raise RecipeError(f"release {release.number} is named {release.name!r}, which is not its recipe's name")
    registry[release.name] = served_factory(release.recipe, release.name, {
        package.sha256: model_path(package.file, env) for package in release.recipe.packages()})
    return release.name


def release_health(file_sha256: Callable[[str], str]) -> dict[str, Any] | None:
    """``/healthz``'s account of the release this process plays: the value package as it is on
    disk and the recipe's main numbers.  None without a release."""
    release = served_release()
    if release is None:
        return None
    play, bury = release.recipe.play, release.recipe.bury
    match bury:
        case HeuristicBury():
            arm, bury_budget = "heuristic", None
        case ShortlistBury():
            arm, bury_budget = bury.arm, bury.budget_seconds
        case WideValueBury():
            arm, bury_budget = "hybrid", bury.budget_seconds
    try:
        sha256 = file_sha256(model_path(release.recipe.value.file))
    except OSError as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    return {"sha256": sha256, "worlds": play.world_count, "candidates": play.candidates,
            "budget_seconds": _seconds(play.budget_seconds),
            "bury_arm": arm, "bury_budget_seconds": _seconds(bury_budget),
            "latency_switches": {"single_candidate_fast": False}}


def _seconds(budget: float | None) -> str | None:
    return None if budget is None else f"{budget:g}"
