"""A `BotRecipe` as the bot that serves it."""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any

from .. import served_release as served
from ..release_env import refuse_bot_settings
from . import bot_recipe as br
from . import pv_search_policy as pv
from .cwv_bury_policy import CWVBuryConfig
from .unified_serving import UnifiedChoice, check_unified, unified_entry

#: each choice and the switches it stands for
REFUSALS = {"ignored": (False, False), "constrained": (True, False), "event-complete": (True, True)}
DOOMED_THROWS = {"kept": (False, False, False), "reselected": (True, False, False),
                 "guarded": (True, True, False), "guarded-forced-single": (True, True, True)}
FIRST_TRICKS = {"heuristic": (False, False), "policy": (True, False), "minimax": (False, True)}
CHANCES = {"heuristic": (False, False), "first-round": (True, False), "every": (True, True)}
DECLARE_READOUTS = {"value package": (False, False), "readout": (True, False), "readout from a pool": (True, True)}


@dataclass(frozen=True)
class RunSettings:
    """What belongs to one process rather than the bot: where the packages are
    (``paths``, by sha256), the seed, the belief log and the unnamed latency switch."""

    paths: Mapping[str, str]
    seed: int
    switches: pv.ProcessSwitches

    def path(self, package: br.Package) -> str:
        if package.sha256 not in self.paths:
            raise br.RecipeError(f"no path was given for the package {package.file}")
        return self.paths[package.sha256]


def play_config(recipe: br.BotRecipe) -> pv.PVSearchConfig:
    """The search configuration of ``recipe``."""
    play = recipe.play
    reselect, guard, forced = DOOMED_THROWS[play.doomed_throws]
    constrained, complete = REFUSALS[play.refusals]
    return pv.PVSearchConfig(
        checkpoint_sha256=recipe.value.sha256, worlds=play.world_count, candidates=play.candidates,
        cap=play.enumeration_cap, batch_size=play.batch_size, serving_budget_seconds=play.budget_seconds,
        admission_diversity=play.diverse_candidates, lead_anchor=play.anchor_leads,
        tiebreak_points=play.break_ties_on_points, policy_fallback=play.policy_fallback,
        refusal_constraints=constrained, refusal_event_complete=complete,
        doomed_throw_reselect=reselect, doomed_throw_reselect_exact_guard=guard, public_forced_singleton=forced,
        leaf_policy_first_trick=recipe.leaf_first_trick == "policy",
        **_worlds_fields(play.worlds), **_leaf_fields(play.leaf), **_lead_fields(play.lead),
        **_endgame_fields(play), **_declare_fields(recipe.declare))


def _worlds_fields(worlds: br.Worlds) -> dict[str, Any]:
    match worlds:
        case br.UniformWorlds():
            return {}
        case br.HistoryWorlds():
            return {"world_history_legal": True, "world_history_draw": worlds.constrain_draws,
                    "world_history_throws": worlds.check_throws, "history_valid_fill": worlds.fill_with_checked}
        case br.BeliefWorlds():
            return {"world_history_legal": True, "world_history_draw": True,
                    "world_history_throws": worlds.check_throws, "history_valid_fill": worlds.fill_with_checked,
                    "belief_worlds": True, "belief_sha256": worlds.package.sha256,
                    "belief_faithful": worlds.faithful, "belief_declarations": worlds.read_declarations,
                    "proposal_caps": worlds.cap_proposals}


def _leaf_fields(leaf: br.HeuristicLeaf | br.GreedyLeaf) -> dict[str, Any]:
    match leaf:
        case br.HeuristicLeaf():
            return {}
        case br.GreedyLeaf():
            return {"leaf_greedy_finish": True, "leaf_greedy_deadline_ms": leaf.deadline_ms or 0,
                    "leaf_greedy_finish_exact_skip": leaf.yield_to_exact}


def _lead_fields(lead: br.ServedLead | br.ConfirmedLead | br.TwoTrickLead | br.PrunedLead) -> dict[str, Any]:
    match lead:
        case br.ServedLead():
            return {}
        case br.ConfirmedLead():
            return {"lead_confirm": lead.pool}
        case br.TwoTrickLead():
            return {"two_trick_lead": True, "two_trick_max_seconds": lead.max_seconds}
        case br.PrunedLead():
            return {"value_prune_lead": True, "value_prune_lead_max_seconds": lead.max_seconds}


def _endgame_fields(play: br.SearchPlay) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    match play.lead_endgame:
        case br.NoEndgame():
            pass
        case br.ExactLead() as lead:
            policy_first, minimax = FIRST_TRICKS[lead.first_trick]
            fields.update(exact_lead_endgame=True, exact_deep_cards=lead.deep_cards or 0,
                          exact_lead_policy_first=policy_first, exact_lead_full_minimax=minimax,
                          exact_lead_tie_baseline=lead.ties == "baseline", exact_lead_max_seconds=lead.max_seconds)
    match play.follow_endgame:
        case br.NoEndgame():
            pass
        case br.ExactFollow() as follow:
            fields.update(exact_follow=True, exact_follow_max_cards=follow.max_cards,
                          exact_follow_max_nodes=follow.max_nodes, exact_follow_solver=follow.solver,
                          exact_follow_anytime_eight=follow.eight_cards_if_time)
    return fields


def _declare_fields(declare: br.HeuristicDeclare | br.ValueDeclare) -> dict[str, Any]:
    match declare:
        case br.HeuristicDeclare():
            return {}
        case br.ValueDeclare():
            every_first, every = CHANCES[declare.chances]
            return {"value_declare": True, "value_declare_worlds": declare.world_count,
                    "value_declare_margin": declare.margin, "value_declare_every_first": every_first,
                    "value_declare_every": every, "value_declare_served_bury": declare.simulated_bury == "served",
                    "value_declare_pass_worlds": declare.read_passes}


def bury_choice(recipe: br.BotRecipe) -> pv.BuryChoice | None:
    """The bury arm of ``recipe``; None is no arm."""
    bury = recipe.bury
    match bury:
        case br.HeuristicBury():
            return None
        case br.ShortlistBury():
            config = CWVBuryConfig(max_candidates=bury.max_candidates, model_worlds=bury.model_worlds,
                                   selection_worlds=bury.selection_worlds, alternatives=bury.alternatives)
            return pv.BuryChoice(bury.arm, config, bury.budget_seconds)
        case br.WideValueBury():
            return pv.BuryChoice("hybrid", CWVBuryConfig(), bury.budget_seconds, wide_value=True,
                                 wide_k=bury.candidates, kitty_charge=bury.charge_kitty,
                                 belief_worlds=bury.belief_worlds)


def _unified_choice(readout: br.Readout, path: str) -> UnifiedChoice:
    declare, pool = DECLARE_READOUTS[readout.declare]
    return UnifiedChoice(
        path, readout.package.sha256, fast=readout.fast,
        sites=(*(("bury",) if readout.scores_bury else ()), *(("declare",) if declare else ())),
        lead_branch_reuse=readout.reuse_lead_branches, native_gelu=readout.native_gelu, declare_pool=pool)


def long_name(recipe: br.BotRecipe) -> str:
    """The name that spells ``recipe`` rule by rule, with no package read."""
    config = play_config(recipe)
    pv.recipe_payload(config)
    prior = None if recipe.prior is None else recipe.prior.sha256
    name = pv.pv_policy_name(recipe.value.sha256[:8], config, prior and prior[:8])
    name, _ = pv.bury_policy_name(name, config, bury_choice(recipe), prior)
    if recipe.play.singleton_challenger:
        name += "-sc8"
    readout = recipe.readout
    match readout:
        case br.NoReadout():
            return name
        case br.Readout():
            return _unified_choice(readout, "").name(name)


def recipe_entry(recipe: br.BotRecipe, run: RunSettings, name: str) -> tuple[str, Callable[..., pv.PVSearchBot]]:
    """``name`` and the factory that builds ``recipe`` under it; the factory takes ``seed=``.
    Every package is checked against the recipe's sha256 before this returns."""
    config, sc8 = play_config(recipe), recipe.play.singleton_challenger
    belief = recipe.play.worlds.package if isinstance(recipe.play.worlds, br.BeliefWorlds) else None
    files = pv.PackageFiles(run.path(recipe.value), prior=recipe.prior and run.path(recipe.prior),
                            prior_sha256=recipe.prior and recipe.prior.sha256, belief=belief and run.path(belief))
    entry = pv.pv_search_entry(config, bury_choice(recipe), files,
                               bot_factory=pv.singleton_factory if sc8 else None,
                               switches=run.switches)
    if sc8:
        entry = pv.singleton_entry(*entry)
    if isinstance(recipe.readout, br.Readout):
        choice = _unified_choice(recipe.readout, run.path(recipe.readout.package))
        check_unified(choice, belief=belief, greedy_leaf=config.leaf_greedy_finish,
                      read_passes=config.value_declare_pass_worlds)
        if belief is not None:   # check_unified refuses a bot without one
            entry = unified_entry(*entry, choice, belief=(run.path(belief), belief.sha256))
    make = partial(entry[1], seed=run.seed)

    def build(**kwargs: int) -> pv.PVSearchBot:
        bot = make(**kwargs)
        bot.policy_name = name
        return bot
    return name, build


def served_factory(recipe: br.BotRecipe, name: str, paths: Mapping[str, str]) -> Callable[..., pv.PVSearchBot]:
    """The factory of ``recipe`` as the server plays it, its model files at ``paths`` (sha256 -> file)."""
    switches = pv.ProcessSwitches(belief_log=pv.BELIEF_LOG_DEFAULT, single_candidate_fast=False)
    return recipe_entry(recipe, RunSettings(paths, pv.DEFAULTS["seed"], switches), name)[1]


def register(registry: dict[str, Any], env: Mapping[str, str] | None = None) -> str | None:
    """Add the bot of the release ``env`` names to ``registry`` and return its name."""
    env = os.environ if env is None else env
    release = served.served_release(env)
    if release is None:
        return None
    refuse_bot_settings(env)
    if release.name not in (long_name(release.recipe), br.short_name(release.number, release.recipe)):
        raise br.RecipeError(f"release {release.number} is named {release.name!r}, which is not its recipe's name")
    registry[release.name] = served_factory(release.recipe, release.name, {
        package.sha256: served.model_path(package.file, env) for package in release.recipe.packages()})
    return release.name
