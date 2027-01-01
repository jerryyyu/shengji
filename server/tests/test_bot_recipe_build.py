"""A bot built from a recipe is the bot its settings build, field by field and card for card."""
import pytest
import r50_flag_positions as positions
from release_fixtures import release50_packages  # noqa: F401
from release_fixtures import r50_local_env, release_env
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
    swapped = build.RunSettings({**run.paths, recipe.value.sha256: str(other)}, run.seed, run.belief_log,
                                run.single_candidate_fast)
    with pytest.raises(pv.PVSearchPolicyError, match="on disk"):
        build.recipe_entry(recipe, swapped, "r99-00000000")
    missing = build.RunSettings({}, run.seed, run.belief_log, run.single_candidate_fast)
    with pytest.raises(br.RecipeError, match="no path was given"):
        build.recipe_entry(recipe, missing, "r99-00000000")


def test_every_release_from_55_names_its_packages_by_file():
    for number in (55, 56, 57):
        recipe, run = settings.recipe_from_settings(releases.load(number)["env"])
        files = {path.rsplit("/", 1)[-1] for path in run.paths.values()}
        assert recipe.value.file in files
        assert len(files) == len(run.paths)
