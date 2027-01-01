"""The release this server plays.

``SHENGJI_RELEASE`` names it; ``releases/recipes/r<N>.json`` is the bot (`train.bot_recipe`) and
``releases/r<N>.json`` its name.  `train.bot_recipe_build.register` builds the bot from that recipe when the server starts, checks
every model file against the recipe's sha256, and refuses a release set beside a bot setting, so a
setting left behind cannot look as if it still did something.

Without ``SHENGJI_RELEASE`` the served bot is ``SHENGJI_BOT``, any name in the registry.
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import releases
from .release_env import read_manifest, release_number
from .train.bot_recipe import (
    BotRecipe,
    HeuristicBury,
    RecipeError,
    ShortlistBury,
    WideValueBury,
    read_recipe,
)

MODEL_DIR = "SHENGJI_MODEL_DIR"


@dataclass(frozen=True)
class ServedRelease:
    number: int
    name: str
    recipe: BotRecipe


@lru_cache(maxsize=4)
def read_release(number: int) -> ServedRelease:
    """Release ``number``, from its files."""
    manifest = read_manifest(number, releases.RELEASES_DIR)
    releases.validate(manifest)
    recipe = releases.recipe_path(number)
    if not recipe.exists():
        raise RecipeError(f"release {number} has no recipe, so the server cannot play it")
    return ServedRelease(number, manifest["bot_name"], read_recipe(json.loads(recipe.read_text())))


def served_release(env: Mapping[str, str] | None = None) -> ServedRelease | None:
    """The release ``env`` (default: this process's) names, or None."""
    number = release_number(os.environ if env is None else env)
    return None if number is None else read_release(number)


def served_bot_name(env: Mapping[str, str] | None = None) -> str:
    """The name of the bot an Advanced room builds."""
    env = os.environ if env is None else env
    release = served_release(env)
    return env.get("SHENGJI_BOT", "mc") if release is None else release.name


def model_path(package_file: str, env: Mapping[str, str] | None = None) -> str:
    """Where the model file ``package_file`` is."""
    env = os.environ if env is None else env
    return str(Path(env.get(MODEL_DIR) or releases.VOLUME_PREFIX) / package_file)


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
