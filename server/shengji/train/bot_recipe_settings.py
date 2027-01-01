"""The ``SHENGJI_PV_*`` settings as a `BotRecipe`, and a recipe as the objects that serve it.

`recipe_from_settings` turns the recipe it built back into settings and refuses unless they equal
the ones it was given, so settings a recipe cannot describe never pass as a different bot.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any, Literal, cast

from . import bot_recipe as br
from . import pv_search_policy as pv
from .cwv_bury_policy import CWVBuryConfig
from .unified_serving import SINGLETON_KEY, UnifiedChoice, check_unified, switch, unified_choice, unified_name

#: each choice and the switches it stands for
REFUSALS = {"ignored": (False, False), "constrained": (True, False), "event-complete": (True, True)}
DOOMED_THROWS = {"kept": (False, False, False), "reselected": (True, False, False),
                 "guarded": (True, True, False), "guarded-forced-single": (True, True, True)}
FIRST_TRICKS = {"heuristic": (False, False), "policy": (True, False), "minimax": (False, True)}
CHANCES = {"heuristic": (False, False), "first-round": (True, False), "every": (True, True)}
DECLARE_READOUTS = {"value package": (False, False), "readout": (True, False), "readout from a pool": (True, True)}


@dataclass(frozen=True)
class RunSettings:
    """What the settings say about one process rather than the bot: where the packages are
    (``paths``, by sha256), the seed, the belief log and the unnamed latency switch."""

    paths: Mapping[str, str]
    seed: int
    belief_log: bool
    single_candidate_fast: bool


def _choice(table: Mapping[str, tuple[bool, ...]], switches: tuple[bool, ...], what: str) -> Any:  # noqa: ANN401 - a literal
    for name, on in table.items():
        if on == switches:
            return name
    raise br.RecipeError(f"no recipe has {what} {switches}")


def recipe_from_settings(env: Mapping[str, str]) -> tuple[br.BotRecipe, RunSettings]:
    """The recipe and run settings of ``env``, which `pv_env_recipe` must accept."""
    given = pv.pv_env_recipe(env)
    paths: dict[str, str] = {}

    def package(path: str, sha256: str) -> br.Package:
        paths[sha256] = path
        return br.Package(PurePath(path).name, sha256)

    value = package(given.pop("checkpoint"), given["sha256"])
    prior = package(given.pop("prior_checkpoint"), given.pop("prior_sha256")) if "prior_sha256" in given else None
    belief = package(given.pop("belief_checkpoint"), given["belief_sha256"]) if "belief_sha256" in given else None
    unified = unified_choice(env)
    if unified is not None:
        check_unified(unified, belief=belief, greedy_leaf=given.get("leaf_greedy_finish"),
                      read_passes=given.get("value_declare_pass_worlds"))
    run = RunSettings(paths, given.pop("seed", pv.DEFAULTS["seed"]), pv.belief_log_enabled(env),
                      pv.latency_switches(env)["single_candidate_fast"])
    bury = _given_bury({key: given.pop(key) for key in list(given) if key.startswith("bury_")})
    config = pv.PVSearchConfig(checkpoint_sha256=given.pop("sha256"), **given)
    pv.recipe_payload(config)
    recipe = br.BotRecipe(
        value=value, prior=prior,
        readout=_readout(unified, package(unified.path, unified.sha256)) if unified else br.NoReadout(),
        declare=_declare(config), bury=_bury(bury),
        play=_play(config, _worlds(config, belief), switch(env, SINGLETON_KEY)),
        leaf_first_trick="policy" if config.leaf_policy_first_trick else "heuristic")
    if play_config(recipe) != config or bury_choice(recipe) != bury:
        raise br.RecipeError("no recipe describes this combination of settings")
    return recipe, run


def _worlds(config: pv.PVSearchConfig, belief: br.Package | None) -> br.Worlds:
    if config.belief_worlds and belief is not None:
        return br.BeliefWorlds(
            package=belief, check_throws=config.world_history_throws, fill_with_checked=config.history_valid_fill,
            faithful=config.belief_faithful, read_declarations=config.belief_declarations,
            cap_proposals=config.proposal_caps)
    if config.world_history_legal:
        return br.HistoryWorlds(constrain_draws=config.world_history_draw, check_throws=config.world_history_throws,
                                fill_with_checked=config.history_valid_fill)
    return br.UniformWorlds()


def _play(config: pv.PVSearchConfig, worlds: br.Worlds, singleton_challenger: bool) -> br.SearchPlay:  # noqa: FBT001 - named by its one caller
    leaf = (br.GreedyLeaf(deadline_ms=config.leaf_greedy_deadline_ms or None,
                          yield_to_exact=config.leaf_greedy_finish_exact_skip)
            if config.leaf_greedy_finish else br.HeuristicLeaf())
    return br.SearchPlay(
        worlds=worlds, world_count=config.worlds,
        refusals=_choice(REFUSALS, (config.refusal_constraints, config.refusal_event_complete), "refusal rules"),
        candidates=config.candidates, enumeration_cap=config.cap, batch_size=config.batch_size,
        diverse_candidates=config.admission_diversity, anchor_leads=config.lead_anchor,
        break_ties_on_points=config.tiebreak_points,
        doomed_throws=_choice(DOOMED_THROWS, (config.doomed_throw_reselect, config.doomed_throw_reselect_exact_guard,
                                              config.public_forced_singleton), "doomed-throw rules"),
        singleton_challenger=singleton_challenger, policy_fallback=config.policy_fallback,
        leaf=leaf, lead=_lead(config), lead_endgame=_lead_endgame(config), follow_endgame=_follow_endgame(config),
        budget_seconds=config.serving_budget_seconds)


def _lead(config: pv.PVSearchConfig) -> br.ServedLead | br.ConfirmedLead | br.TwoTrickLead | br.PrunedLead:
    if config.lead_confirm:
        return br.ConfirmedLead(config.lead_confirm)
    if config.two_trick_lead:
        return br.TwoTrickLead(config.two_trick_max_seconds)
    if config.value_prune_lead:
        return br.PrunedLead(config.value_prune_lead_max_seconds)
    return br.ServedLead()


def _lead_endgame(config: pv.PVSearchConfig) -> br.NoEndgame | br.ExactLead:
    if not config.exact_lead_endgame:
        return br.NoEndgame()
    first_trick = (config.exact_lead_policy_first, config.exact_lead_full_minimax)
    return br.ExactLead(deep_cards=config.exact_deep_cards or None,
                        first_trick=_choice(FIRST_TRICKS, first_trick, "first-trick rules"),
                        ties="baseline" if config.exact_lead_tie_baseline else "exact",
                        max_seconds=config.exact_lead_max_seconds)


def _follow_endgame(config: pv.PVSearchConfig) -> br.NoEndgame | br.ExactFollow:
    if not config.exact_follow:
        return br.NoEndgame()
    solver = "compact-level" if config.exact_follow_solver == "compact-level" else "reference"
    return br.ExactFollow(max_cards=config.exact_follow_max_cards, max_nodes=config.exact_follow_max_nodes,
                          solver=solver, eight_cards_if_time=config.exact_follow_anytime_eight)


def _declare(config: pv.PVSearchConfig) -> br.HeuristicDeclare | br.ValueDeclare:
    if not config.value_declare:
        return br.HeuristicDeclare()
    chances = (config.value_declare_every_first, config.value_declare_every)
    return br.ValueDeclare(world_count=config.value_declare_worlds, margin=config.value_declare_margin,
                           chances=_choice(CHANCES, chances, "declaration chances"),
                           simulated_bury="served" if config.value_declare_served_bury else "heuristic",
                           read_passes=config.value_declare_pass_worlds)


def _given_bury(given: Mapping[str, Any]) -> pv.BuryChoice | None:
    if "bury_arm" not in given:
        return None
    return pv.BuryChoice(
        given["bury_arm"], given["bury_config"], given.get("bury_serving_budget_seconds"),
        wide_value=given.get("bury_wide_value", False), wide_k=given.get("bury_wide_k", pv.BuryChoice.wide_k),
        kitty_charge=given.get("bury_kitty_charge", False), belief_worlds=given.get("bury_belief_worlds", False))


def _bury(bury: pv.BuryChoice | None) -> br.HeuristicBury | br.ShortlistBury | br.WideValueBury:
    if bury is None:
        return br.HeuristicBury()
    if bury.wide_value:
        return br.WideValueBury(candidates=bury.wide_k, belief_worlds=bury.belief_worlds,
                                charge_kitty=bury.kitty_charge, budget_seconds=bury.budget_seconds)
    return br.ShortlistBury(
        arm=cast("Literal['heuristic', 'mc', 'hybrid', 'value']", bury.arm),
        max_candidates=bury.config.max_candidates, model_worlds=bury.config.model_worlds,
        selection_worlds=bury.config.selection_worlds, alternatives=bury.config.alternatives,
        budget_seconds=bury.budget_seconds)


def _readout(unified: UnifiedChoice, package: br.Package) -> br.Readout:
    return br.Readout(
        package=package, fast=unified.fast, native_gelu=unified.native_gelu,
        reuse_lead_branches=unified.lead_branch_reuse, scores_bury="bury" in unified.sites,
        declare=_choice(DECLARE_READOUTS, ("declare" in unified.sites, unified.declare_pool), "declaration readouts"))


# ---------------------------------------------------------------- a recipe as what serves it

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


def long_name(recipe: br.BotRecipe) -> str:
    """The name the registry gives ``recipe``, spelled from its rules, with no package read."""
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
            declare, pool = DECLARE_READOUTS[readout.declare]
            sites = (*(("bury",) if readout.scores_bury else ()), *(("declare",) if declare else ()))
            return unified_name(name, readout.package.sha256, readout.fast, sites,
                                lead_branch_reuse=readout.reuse_lead_branches,
                                native_gelu=readout.native_gelu, declare_pool=pool)
