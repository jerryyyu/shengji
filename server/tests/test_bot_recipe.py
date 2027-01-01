"""A recipe says the whole bot, strictly; today's settings convert to one and keep their names."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from shengji import releases
from shengji.eval.served_config import NAMED_OVERRIDES, apply_overrides, fly_env
from shengji.train import bot_recipe as br
from shengji.train import bot_recipe_build as build
from shengji.train import bot_recipe_settings as settings
from shengji.train import pv_search_policy as pv
from shengji.train import unified_serving

RELEASES = [46, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57]
NO_UNIFIED = dict.fromkeys(("SHENGJI_PV_UNIFIED_CKPT", "SHENGJI_PV_UNIFIED_SHA256", "SHENGJI_PV_UNIFIED_BURY_VALUE",
                            "SHENGJI_PV_UNIFIED_DECLARE_VALUE", "SHENGJI_PV_UNIFIED_DECLARE_POOL"), "")
#: the settings of the experiments kept open, over the live ones
EXPERIMENTS = {
    **{name: lambda env, name=name: apply_overrides(env, [name]) for name in NAMED_OVERRIDES},
    "kitty charge": lambda env: {**env, "SHENGJI_PV_BURY_KITTY_CHARGE": "1"},
    "two-trick lead": lambda env: {**env, "SHENGJI_PV_TT2": "1", "SHENGJI_PV_TT2_MAX_SECONDS": "0.9"},
    "pruned lead": lambda env: {**env, "SHENGJI_PV_VP2": "1"},
    "passes read": lambda env: {**env, "SHENGJI_PV_VALUE_DECLARE_PASS_WORLDS": "1"},
    "r55 stack": lambda env: {**env, "SHENGJI_PV_EXACT_FOLLOW_ANYTIME_EIGHT": "1",
                              "SHENGJI_PV_PUBLIC_FORCED_SINGLETON": "1"},
    "capped proposals": lambda env: {**env, "SHENGJI_PV_PROPOSAL_CAPS": "1"},
    "short bury list": lambda env: {
        **{k: v for k, v in env.items() if "BURY_WIDE" not in k and "BURY_BELIEF" not in k},
        "SHENGJI_PV_BURY_MODEL_WORLDS": "16"},
}


def _env(release):
    return releases.load(release)["env"]


def _live():
    return settings.recipe_from_settings(_env(57))[0]


@pytest.mark.parametrize("release", RELEASES)
def test_a_saved_release_converts_reads_back_and_keeps_its_name(release):
    recipe, run = settings.recipe_from_settings(_env(release))
    assert build.long_name(recipe) == releases.load(release)["bot_name"]
    saved = json.loads(json.dumps(br.write_recipe(recipe)))
    assert br.read_recipe(saved) == recipe
    assert all(path.startswith(releases.VOLUME_PREFIX) for path in run.paths.values())


def test_every_saved_release_is_covered():
    assert {f"r{n}.json" for n in RELEASES} == {path.name for path in releases.RELEASES_DIR.glob("r*.json")}


@pytest.mark.parametrize("name", EXPERIMENTS)
def test_an_open_experiment_converts_and_reads_back(name):
    env = EXPERIMENTS[name](fly_env())
    recipe, _ = settings.recipe_from_settings(env)
    assert br.read_recipe(br.write_recipe(recipe)) == recipe
    given = {key: value for key, value in pv.pv_env_recipe(env).items() if key in pv.PVSearchConfig.__dataclass_fields__}
    config = build.play_config(recipe)
    assert {key: getattr(config, key) for key in given} == given
    # only an override that is already on leaves the live bot as it is
    unchanged = {key: value for key, value in env.items() if value} == fly_env()
    assert (recipe == settings.recipe_from_settings(fly_env())[0]) == unchanged


@pytest.mark.parametrize("name", ["lcc32", "udv-pool", "vde", "lpft", "lgfr", "ugelu", "vdsb", "bwf", "hvf", "two-trick lead"])
def test_an_experiments_long_name_is_the_one_its_rules_spell(name):
    env = EXPERIMENTS[name](fly_env())
    recipe, _ = settings.recipe_from_settings(env)
    token = {"two-trick lead": "-tt2-tt2s900", "lcc32": "-lcc32", "udv-pool": "-udv-declare-pool"}.get(name, f"-{name}")
    assert token in build.long_name(recipe)


def test_settings_no_recipe_describes_refuse():
    env = {**_env(57), "SHENGJI_PV_BURY_MODEL_WORLDS": "16"}   # the wide bury never reads it
    with pytest.raises(br.RecipeError, match="no recipe describes"):
        settings.recipe_from_settings(env)
    env = {**_env(57), "SHENGJI_PV_LEAD_CONFIRM": "32", "SHENGJI_PV_TT2": "1"}
    with pytest.raises(br.RecipeError, match="no recipe describes"):
        settings.recipe_from_settings(env)


@pytest.mark.parametrize("extra, error", [
    ({"SHENGJI_PV_SINGLETON_CHALLENGER": "typo"}, "SINGLETON_CHALLENGER must be 0 or 1"),
    ({"SHENGJI_PV_UNIFIED_NATIVE_GELU": "typo"}, "NATIVE_GELU must be 0 or 1"),
    ({"SHENGJI_PV_UNIFIED_LEAD_BRANCH_REUSE": "typo"}, "LEAD_BRANCH_REUSE must be 0 or 1"),
    ({"SHENGJI_PV_UNIFIED_BURY_VALUE": "typo"}, "UNIFIED_BURY_VALUE must be 0 or 1"),
    ({"SHENGJI_PV_UNIFIED_LEAD_BRANCH_REUSE": "1", "SHENGJI_PV_UNIFIED_FAST": "0"}, "LEAD_BRANCH_REUSE needs"),
    ({"SHENGJI_PV_UNIFIED_LEAD_BRANCH_REUSE": "1", **NO_UNIFIED}, "LEAD_BRANCH_REUSE needs"),
    ({"SHENGJI_PV_UNIFIED_NATIVE_GELU": "1", **NO_UNIFIED}, "NATIVE_GELU needs"),
    ({"SHENGJI_PV_LEAF_GREEDY_FINISH": "0", "SHENGJI_PV_LEAF_GREEDY_FINISH_EXACT_SKIP": "0",
      "SHENGJI_PV_LEAF_GREEDY_DEADLINE": ""}, "needs the greedy-finished leaf"),
])
def test_settings_the_registry_refuses_do_not_convert(extra, error):
    env = {**_env(57), **extra}
    with pytest.raises(pv.PVSearchPolicyError, match=error):
        unified_serving.unified_registry_entries(environ=env, **pv.pv_env_recipe(env))
    with pytest.raises(pv.PVSearchPolicyError, match=error):
        settings.recipe_from_settings(env)


def test_a_bot_the_install_did_not_rename_is_refused(monkeypatch):
    """Needs no package: the model and the trunk check are stand-ins, and the install does nothing."""
    monkeypatch.setattr(unified_serving, "load_unified", lambda path, sha256: object())
    monkeypatch.setattr(pv, "_load_belief", lambda path, sha256: object())
    monkeypatch.setattr(unified_serving.slots, "shared_trunk_belief", lambda belief, model: None)
    monkeypatch.setattr(unified_serving, "install", lambda bot, *args: bot)
    choice = unified_serving.UnifiedChoice("u.npz", "a" * 64, fast=False, sites=(), lead_branch_reuse=False,
                                   native_gelu=False, declare_pool=False)
    _, build = unified_serving.unified_entry("base", lambda **kw: SimpleNamespace(policy_name="base"), choice,
                                     belief=("b.npz", "b" * 64))
    with pytest.raises(pv.PVSearchPolicyError, match="built 'base', expected 'base-ushareaaaaaaaa"):
        build(seed=1)


def test_run_settings_are_kept_apart_from_the_recipe():
    env = {**_env(57), "SHENGJI_PV_SEED": "5", "SHENGJI_PV_BELIEF_LOG": "0", "SHENGJI_PV_SINGLE_CANDIDATE_FAST": "1"}
    recipe, run = settings.recipe_from_settings(env)
    assert recipe == _live()
    assert (run.seed, run.switches) == (5, pv.ProcessSwitches(belief_log=False, single_candidate_fast=True))


@pytest.mark.parametrize("edit, error", [
    (lambda d: d["play"].update(candiates=8), r"recipe\.play: .*unknown fields \['candiates'\]"),
    (lambda d: d["play"].pop("world_count"), r"recipe\.play: .*misses \['world_count'\]"),
    (lambda d: d["play"].update(world_count="64"), r"recipe\.play\.world_count: expected int"),
    (lambda d: d["play"].update(world_count=True), r"recipe\.play\.world_count: expected int"),
    (lambda d: d["play"].update(anchor_leads=1), r"recipe\.play\.anchor_leads: expected bool"),
    (lambda d: d["play"].update(budget_seconds=float("inf")), r"recipe\.play\.budget_seconds: expected float"),
    (lambda d: d["play"].update(budget_seconds=10**400), r"recipe\.play\.budget_seconds: expected float"),
    (lambda d: d["play"].update(refusals=[]), r"recipe\.play\.refusals: \[\] is not one of"),
    (lambda d: d["bury"].update(kind=[]), r"recipe\.bury: 'kind' must be one of"),
    (lambda d: d.update({1: 2}), r"recipe: .*unknown fields \[1\]"),
    (lambda d: d["play"].update(refusals="some"), r"recipe\.play\.refusals: 'some' is not one of"),
    (lambda d: d["bury"].update(kind="WideBury"), r"recipe\.bury: 'kind' must be one of"),
    (lambda d: d["bury"].pop("kind"), r"recipe\.bury: 'kind' must be one of"),
    (lambda d: d.update(declare={"kind": "HeuristicDeclare", "margin": 0.0}), r"recipe\.declare: .*unknown fields \['margin'\]"),
    (lambda d: d["value"].update(sha256="f4f4127e"), "not a full sha256"),
    (lambda d: d["value"].update(file="/data/models/x.npz"), "is a .npz file name"),
    (lambda d: d.update(play=None), r"recipe\.play: expected the fields of SearchPlay"),
])
def test_a_recipe_with_anything_wrong_refuses_and_names_the_field(edit, error):
    data = br.write_recipe(_live())
    edit(data)
    with pytest.raises(br.RecipeError, match=error):
        br.read_recipe(data)


def test_a_whole_number_of_seconds_is_the_same_recipe():
    data = br.write_recipe(_live())
    assert data["play"]["budget_seconds"] == 3.0
    data["play"]["budget_seconds"] = 3
    assert br.short_name(58, br.read_recipe(data)) == br.short_name(58, _live())


def test_a_large_whole_number_reads_as_the_float_it_equals():
    data = br.write_recipe(_live())
    data["play"]["budget_seconds"] = 2**63
    assert br.read_recipe(data).play.budget_seconds == float(2**63)


def test_a_short_name_changes_with_any_change():
    live = _live()
    changed = [
        replace(live, prior=live.value),
        replace(live, play=replace(live.play, budget_seconds=2.9)),
        replace(live, bury=replace(live.bury, candidates=32)),
        replace(live, play=replace(live.play, lead=br.TwoTrickLead(max_seconds=0.9))),
    ]
    names = [br.short_name(58, recipe) for recipe in [live, *changed]]
    assert len(set(names)) == len(names)
    assert all(len(name) == len("r58-ab12cd34") and name.startswith("r58-") for name in names)
