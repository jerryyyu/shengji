"""One typed recipe per pv-search bot: how it makes each decision, and nothing else.

Each choice is a type that carries only the numbers it needs, so a parameter cannot be set for a
rule that is off.  `read_recipe` reads the JSON form strictly: an unknown, missing or mistyped
field refuses and is named, and nothing has a default.

`short_name` is calculated from the whole JSON form.  Add a new choice as a new kind rather than a
new field on an existing one: saved recipes then keep their JSON, and so their name.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import types
import typing
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal


class RecipeError(ValueError):
    """A recipe that cannot be read, or settings no recipe describes."""


@dataclass(frozen=True)
class Package:
    """A model file, by name and by what is in it."""

    file: str
    sha256: str

    def __post_init__(self) -> None:
        if not self.file.endswith(".npz") or "/" in self.file:
            raise RecipeError(f"a package is a .npz file name, not {self.file!r}")
        if len(self.sha256) != 64 or set(self.sha256) - set("0123456789abcdef"):
            raise RecipeError(f"{self.file}: not a full sha256: {self.sha256!r}")


# ---------------------------------------------------------------- hidden hands

@dataclass(frozen=True)
class UniformWorlds:
    """Hands drawn from the unseen cards."""


@dataclass(frozen=True)
class HistoryWorlds:
    """Hands in which every card already played was legal."""

    constrain_draws: bool
    check_throws: bool
    fill_with_checked: bool


@dataclass(frozen=True)
class BeliefWorlds:
    """History-legal hands proposed by a belief model."""

    package: Package
    check_throws: bool
    fill_with_checked: bool
    faithful: bool
    read_declarations: bool
    cap_proposals: bool


Worlds = UniformWorlds | HistoryWorlds | BeliefWorlds


# ---------------------------------------------------------------- playing cards

@dataclass(frozen=True)
class HeuristicLeaf:
    """A leaf's trick is finished by the heuristic."""


@dataclass(frozen=True)
class GreedyLeaf:
    """A leaf's trick is finished by the greedy reply, until the deadline."""

    deadline_ms: int | None
    yield_to_exact: bool


@dataclass(frozen=True)
class NoEndgame:
    """No exact search."""


@dataclass(frozen=True)
class ExactLead:
    """Leads solved exactly once hands are short.  ``deep_cards`` is the longest hand the deeper
    solver takes; None keeps the four-card one."""

    deep_cards: int | None
    first_trick: Literal["heuristic", "policy", "minimax"]
    ties: Literal["exact", "baseline"]
    max_seconds: float


@dataclass(frozen=True)
class ExactFollow:
    """Follows solved exactly once hands are short."""

    max_cards: int
    max_nodes: int
    solver: Literal["reference", "compact-level"]
    eight_cards_if_time: bool


@dataclass(frozen=True)
class ServedLead:
    """The search's lead is played."""


@dataclass(frozen=True)
class ConfirmedLead:
    """A lead from a pool of ``pool`` may replace it after fresh hands confirm it."""

    pool: int


@dataclass(frozen=True)
class TwoTrickLead:
    """The best leads are priced again two tricks deep."""

    max_seconds: float


@dataclass(frozen=True)
class PrunedLead:
    """The leads still in contention are priced again from the next leader's seat."""

    max_seconds: float


@dataclass(frozen=True)
class SearchPlay:
    """Cards chosen by search."""

    worlds: Worlds
    world_count: int
    refusals: Literal["ignored", "constrained", "event-complete"]
    candidates: int
    enumeration_cap: int
    batch_size: int
    diverse_candidates: bool
    anchor_leads: bool
    break_ties_on_points: bool
    doomed_throws: Literal["kept", "reselected", "guarded", "guarded-forced-single"]
    singleton_challenger: bool
    policy_fallback: bool
    leaf: HeuristicLeaf | GreedyLeaf
    lead: ServedLead | ConfirmedLead | TwoTrickLead | PrunedLead
    lead_endgame: NoEndgame | ExactLead
    follow_endgame: NoEndgame | ExactFollow
    budget_seconds: float | None


# ---------------------------------------------------------------- declaring and burying

@dataclass(frozen=True)
class HeuristicDeclare:
    """The heuristic declares."""


@dataclass(frozen=True)
class ValueDeclare:
    """Declarations compared by value over sampled deals."""

    world_count: int
    margin: float
    chances: Literal["heuristic", "first-round", "every"]
    simulated_bury: Literal["heuristic", "served"]
    read_passes: bool


@dataclass(frozen=True)
class HeuristicBury:
    """The heuristic buries."""


@dataclass(frozen=True)
class ShortlistBury:
    """A short list of buries compared by ``arm``."""

    arm: Literal["heuristic", "mc", "hybrid", "value"]
    max_candidates: int
    model_worlds: int
    selection_worlds: int
    alternatives: int
    budget_seconds: float | None


@dataclass(frozen=True)
class WideValueBury:
    """``candidates`` buries compared by value."""

    candidates: int
    belief_worlds: bool
    charge_kitty: bool
    budget_seconds: float | None


# ---------------------------------------------------------------- the bot

@dataclass(frozen=True)
class NoReadout:
    """Every value and policy comes from the value and prior packages."""


@dataclass(frozen=True)
class Readout:
    """A unified model that shares the belief model's trunk and scores the card play."""

    package: Package
    fast: bool
    native_gelu: bool
    reuse_lead_branches: bool
    scores_bury: bool
    declare: Literal["value package", "readout", "readout from a pool"]


@dataclass(frozen=True)
class BotRecipe:
    """A pv-search bot.  ``prior`` is None where the value package is also the policy."""

    value: Package
    prior: Package | None
    readout: NoReadout | Readout
    declare: HeuristicDeclare | ValueDeclare
    bury: HeuristicBury | ShortlistBury | WideValueBury
    play: SearchPlay
    leaf_first_trick: Literal["heuristic", "policy"]

    def packages(self) -> list[Package]:
        """Every model file this bot loads."""
        out = [self.value]
        if self.prior is not None:
            out.append(self.prior)
        if isinstance(self.play.worlds, BeliefWorlds):
            out.append(self.play.worlds.package)
        if isinstance(self.readout, Readout):
            out.append(self.readout.package)
        return out


# ---------------------------------------------------------------- JSON

KIND = "kind"


def write_recipe(recipe: BotRecipe) -> dict[str, Any]:
    """``recipe`` as JSON data.  A field with a choice of types names its one under `KIND`."""
    return _write(recipe)


def _write(value: Any) -> Any:  # noqa: ANN401 - JSON data
    if not dataclasses.is_dataclass(value):
        return value
    out: dict[str, Any] = {}
    hints = typing.get_type_hints(type(value))
    for field in dataclasses.fields(value):
        held = getattr(value, field.name)
        written = _write(held)
        if len(_dataclasses(hints[field.name])) > 1:
            written = {KIND: type(held).__name__, **written}
        out[field.name] = written
    return out


def read_recipe(data: object) -> BotRecipe:
    """The recipe ``data`` describes; anything unexpected, missing or mistyped refuses."""
    return _read_dataclass(BotRecipe, data, "recipe")


def _dataclasses(hint: Any) -> list[type]:  # noqa: ANN401 - a type hint
    return [kind for kind in typing.get_args(hint) if isinstance(kind, type) and dataclasses.is_dataclass(kind)]


def _read_dataclass(kind: type, data: object, where: str) -> Any:  # noqa: ANN401 - an instance of ``kind``
    if not isinstance(data, Mapping):
        raise RecipeError(f"{where}: expected the fields of {kind.__name__}, not {data!r}")
    hints = typing.get_type_hints(kind)
    unknown, missing = sorted(set(data) - set(hints)), sorted(set(hints) - set(data))
    if unknown or missing:
        raise RecipeError(f"{where}: {kind.__name__} has unknown fields {unknown} and misses {missing}")
    return kind(**{name: _read(hint, data[name], f"{where}.{name}") for name, hint in hints.items()})


def _read(hint: Any, data: object, where: str) -> Any:  # noqa: ANN401 - a type hint and its value
    if typing.get_origin(hint) is Literal:
        if data not in typing.get_args(hint) or not isinstance(data, str):
            raise RecipeError(f"{where}: {data!r} is not one of {list(typing.get_args(hint))}")
        return data
    if isinstance(hint, types.UnionType):
        return _read_union(hint, data, where)
    if dataclasses.is_dataclass(hint):
        return _read_dataclass(typing.cast("type", hint), data, where)
    if hint is float and type(data) is int:
        try:
            data = float(data)
        except OverflowError as exc:
            raise RecipeError(f"{where}: expected float, and this whole number is too large for one") from exc
    if type(data) is not hint or (isinstance(data, float) and not math.isfinite(data)):
        raise RecipeError(f"{where}: expected {hint.__name__}, not {data!r}")
    return data


def _read_union(hint: types.UnionType, data: object, where: str) -> Any:  # noqa: ANN401 - one of the union
    choices = typing.get_args(hint)
    if types.NoneType in choices:
        if data is None:
            return None
        (only,) = (choice for choice in choices if choice is not types.NoneType)
        return _read(only, data, where)
    kinds = {kind.__name__: kind for kind in choices}
    named = data.get(KIND) if isinstance(data, Mapping) else None
    if not isinstance(data, Mapping) or not isinstance(named, str) or named not in kinds:
        raise RecipeError(f"{where}: {KIND!r} must be one of {sorted(kinds)}, in {data!r}")
    return _read_dataclass(kinds[named], {k: v for k, v in data.items() if k != KIND}, where)


def short_name(release: int, recipe: BotRecipe) -> str:
    """``r<release>-<8 hex>``: a new release's bot name.  Any change to the recipe changes it."""
    encoded = json.dumps(write_recipe(recipe), sort_keys=True, separators=(",", ":")).encode()
    return f"r{release}-{hashlib.sha256(encoded).hexdigest()[:8]}"
