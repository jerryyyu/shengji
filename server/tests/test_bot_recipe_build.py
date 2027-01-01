"""A bot built from a recipe is the bot its settings build, field by field and card for card."""
from dataclasses import replace

import pytest
import r50_flag_positions as positions
from release_fixtures import release50_packages  # noqa: F401
from release_fixtures import r50_local_env, release_env
from test_pv_search_serving import package  # noqa: F401
from test_unified_serving import (  # noqa: F401
    _random_pair,
    _timeless,
    decide,
    register,
    served_functions,
    site_decisions,
)
from test_unified_serving import unified_env as on_local_packages

from shengji import releases
from shengji.train import bot_recipe as br
from shengji.train import bot_recipe_build as build
from shengji.train import bot_recipe_settings as settings
from shengji.train import pv_search_policy as pv

SEED = 11
#: one release per shape of bot: the plain singleton challenger, and the unified readouts
SHAPES = {"r50": lambda packages, pair: r50_local_env(packages, release_env(50)),
          "r55": lambda packages, pair: on_local_packages(packages, pair, release_env(55)),
          "r55 latency on, log off": lambda packages, pair: {
              **on_local_packages(packages, pair, release_env(55)),
              "SHENGJI_PV_SINGLE_CANDIDATE_FAST": "1", "SHENGJI_PV_BELIEF_LOG": "0"}}


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    return _random_pair(tmp_path_factory.mktemp("recipe"))


@pytest.fixture(params=SHAPES)
def env(request, release50_packages, pair, served_functions):  # noqa: F811
    return SHAPES[request.param](release50_packages, pair)


def _from_settings(monkeypatch, env):
    registry = register(monkeypatch, env)
    name, = (n for n in registry.REGISTRY if n == build.long_name(settings.recipe_from_settings(env)[0]))
    return registry.make_bot(name, seed=SEED)


def _from_recipe(env, name):
    recipe, run = settings.recipe_from_settings(env)
    served, make = build.recipe_entry(br.read_recipe(br.write_recipe(recipe)), run, name)
    assert served == name
    return make(seed=SEED)


def _plain(bot):
    """What ``bot`` holds that a reader can compare: its rules and numbers, not its packages."""
    switches = ("belief_log", "single_candidate_fast", "leaf_greedy_branch_reuse", "unified_declare_reuse_world_pool")
    return {**{key: value for key, value in vars(bot).items()
               if isinstance(value, (bool, int, float, str, tuple, dict, pv.PVSearchConfig, type(None)))
               and key != "policy_name"},
            **{key: getattr(bot, key, False) for key in switches}}


def test_a_recipe_builds_the_bot_its_settings_build(monkeypatch, env):
    theirs, ours = _from_settings(monkeypatch, env), _from_recipe(env, "r99-00000000")
    assert type(ours) is type(theirs)
    assert ours.policy_name == "r99-00000000"
    assert _plain(ours) == _plain(theirs)
    for attr in ("unified_sha256", "bury_recipe_identity", "prior_sha256", "recipe_digest"):
        assert getattr(ours, attr, None) == getattr(theirs, attr, None), attr


def _comparable(decided):
    return {**decided, "record": _timeless(decided["record"])}


def test_a_recipe_decides_as_its_settings_do(monkeypatch, env):
    for position in positions.POSITIONS[:3]:
        theirs = decide(_from_settings(monkeypatch, env), positions.replay(*position))
        ours = decide(_from_recipe(env, "r99-00000000"), positions.replay(*position))
        assert _comparable(ours) == _comparable(theirs), position


@pytest.mark.parametrize("seed", [3, 5])
def test_a_recipe_buries_and_declares_as_its_settings_do(monkeypatch, env, seed):
    assert site_decisions(_from_recipe(env, "r99-00000000"), seed) == \
        site_decisions(_from_settings(monkeypatch, env), seed)


def test_a_package_that_is_not_the_recipes_refuses(tmp_path, env):
    recipe, run = settings.recipe_from_settings(env)
    other = tmp_path / recipe.value.file
    other.write_bytes(b"not the package")
    swapped = build.RunSettings({**run.paths, recipe.value.sha256: str(other)}, run.seed, run.switches)
    with pytest.raises(pv.PVSearchPolicyError, match="on disk"):
        build.recipe_entry(recipe, swapped, "r99-00000000")
    missing = build.RunSettings({}, run.seed, run.switches)
    with pytest.raises(br.RecipeError, match="no path was given"):
        build.recipe_entry(recipe, missing, "r99-00000000")


def test_every_release_from_55_names_its_packages_by_file():
    for number in (55, 56, 57):
        recipe, run = settings.recipe_from_settings(releases.load(number)["env"])
        files = {path.rsplit("/", 1)[-1] for path in run.paths.values()}
        assert recipe.value.file in files
        assert len(files) == len(run.paths)


# ------------------------------------------------ the builders' edges, on files that need no package

@pytest.fixture
def small(tmp_path):
    """A recipe and its run settings on three small files.  Registration reads only their sha256."""
    recipe, run = settings.recipe_from_settings(release_env(50))
    paths, pinned = {}, {}
    for held in (recipe.value, recipe.prior, recipe.play.worlds.package):
        path = tmp_path / held.file
        path.write_bytes(held.file.encode())
        pinned[held.file] = br.Package(held.file, pv.file_sha256(str(path)))
        paths[pinned[held.file].sha256] = str(path)
    worlds = replace(recipe.play.worlds, package=pinned[recipe.play.worlds.package.file])
    recipe = replace(recipe, value=pinned[recipe.value.file], prior=pinned[recipe.prior.file],
                     play=replace(recipe.play, worlds=worlds))
    return recipe, replace(run, paths=paths)


@pytest.mark.parametrize("wrapper", [pv.make_pv_search_bot, pv.pv_registry_entries])
@pytest.mark.parametrize("keyword", ["bury_wide_valeu", "world", "encoding", "schema", "checkpoint_sha256"])
def test_a_keyword_that_is_not_a_setting_refuses(small, wrapper, keyword):
    recipe, run = small
    with pytest.raises(TypeError, match=f"not pv-search settings: {keyword}"):
        wrapper(run.path(recipe.value), sha256=recipe.value.sha256, **{keyword: True})


def test_the_counts_are_whole_numbers_however_they_are_given(small, monkeypatch):
    recipe, run = small
    counts = {"worlds": 2, "candidates": 4, "cap": 400, "batch_size": 16}
    spelled = {name: f"0{count}" for name, count in counts.items()}
    configs = []
    monkeypatch.setattr(pv, "build_pv_search_bot", lambda config, *args, **kwargs: configs.append(config))
    names = [list(pv.pv_registry_entries(run.path(recipe.value), sha256=recipe.value.sha256, **given))
             for given in (counts, spelled)]
    for given in (counts, spelled):
        pv.make_pv_search_bot(run.path(recipe.value), sha256=recipe.value.sha256, **given)
    assert names[0] == names[1]
    assert configs[0] == configs[1]


@pytest.mark.parametrize("which", ["value", "prior"])
def test_registration_compares_the_whole_digest(small, which):
    recipe, run = small
    held = getattr(recipe, which)
    alike = replace(held, sha256=held.sha256[:8] + "0" * 56)
    run = replace(run, paths={**run.paths, alike.sha256: run.path(held)})
    assert build.recipe_entry(recipe, run, "r99-00000000")[0] == "r99-00000000"
    with pytest.raises(pv.PVSearchPolicyError, match="on disk is"):
        build.recipe_entry(replace(recipe, **{which: alike}), run, "r99-00000000")


def test_the_run_settings_seed_is_the_default_and_a_call_may_replace_it(small, monkeypatch):
    recipe, run = small
    seeds = []

    def build_bot(*_, seed, **__):
        seeds.append(seed)
        return object.__new__(pv.PVSearchBuryBot)
    monkeypatch.setattr(pv, "build_pv_search_bot", build_bot)
    _, make = build.recipe_entry(recipe, replace(run, seed=5), "r99-00000000")
    make()
    make(seed=7)
    assert seeds == [5, 7]


@pytest.mark.parametrize("seconds", [0.0, -1.0])
def test_registration_refuses_a_play_budget_that_is_not_positive(small, seconds):
    recipe, run = small
    with pytest.raises(ValueError, match="serving_budget_seconds must be finite and positive"):
        build.recipe_entry(replace(recipe, play=replace(recipe.play, budget_seconds=seconds)), run, "r99-00000000")


@pytest.mark.parametrize("ambient", ["typo", "1", "0"])
def test_a_recipe_bot_ignores_the_process_switches(env, monkeypatch, ambient):
    recipe, run = settings.recipe_from_settings(env)
    for key in ("SHENGJI_PV_SINGLE_CANDIDATE_FAST", "SHENGJI_PV_BELIEF_LOG"):
        monkeypatch.setenv(key, ambient)
    bot = build.recipe_entry(recipe, run, "r99-00000000")[1](seed=SEED)
    assert pv.ProcessSwitches(bot.belief_log, bot.single_candidate_fast) == run.switches



@pytest.mark.parametrize("ambient", ["typo", "1"])
def test_explicit_switches_win_over_the_process(package, monkeypatch, ambient):  # noqa: F811
    for key in ("SHENGJI_PV_SINGLE_CANDIDATE_FAST", "SHENGJI_PV_BELIEF_LOG"):
        monkeypatch.setenv(key, ambient)
    path, sha256 = package
    config = pv.PVSearchConfig(checkpoint_sha256=sha256, worlds=2, candidates=4, cap=400, batch_size=16)
    off = pv.ProcessSwitches(belief_log=True, single_candidate_fast=False)
    _, make = pv.pv_search_entry(config, None, pv.PackageFiles(path), switches=off)
    assert make(seed=SEED).single_candidate_fast is False
