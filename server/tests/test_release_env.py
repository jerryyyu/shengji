"""Every reader of ``SHENGJI_RELEASE`` takes the same bot from the same files.

The readers are the experiments' (`served_config.fly_env`), the trajectory runner's and the iOS
payload's; the server refuses what they refuse.
"""
import importlib.util
import json
from pathlib import Path

import pytest

from shengji import release_env
from shengji.eval import served_config
from shengji.train import bot_recipe_build

REPO = Path(__file__).resolve().parents[2]


def _module(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


y_trajectory = _module(REPO / "server" / "scripts" / "y_trajectory.py")
belief_bundle = _module(REPO / "web" / "ios" / "pybot" / "belief_bundle.py")
READERS = {
    "experiments": served_config.fly_env,
    "trajectory": lambda fly: y_trajectory.recipe_environment(fly, fly.parent),
    "ios": lambda fly: belief_bundle.served_settings(fly, fly.parent / "server" / "releases"),
}


def _checkout(tmp_path, release="57", beside="", **env):
    """A checkout whose r57.json is release ``release``'s file, changed by ``env``."""
    directory = tmp_path / "server" / "releases"
    directory.mkdir(parents=True)
    manifest = json.loads((REPO / "server" / "releases" / f"r{release}.json").read_text())
    manifest["env"].update(env)
    (directory / "r57.json").write_text(json.dumps(manifest))
    fly = tmp_path / "fly.toml"
    fly.write_text(f"[env]\n  SHENGJI_RELEASE = '57'\n  OMP_NUM_THREADS = '1'\n{beside}")
    return fly


@pytest.fixture(params=READERS)
def read(request):
    return READERS[request.param]


def test_the_release_is_read_from_the_checkout_fly_toml_is_in(read, tmp_path):
    fly = _checkout(tmp_path, SHENGJI_PV_BATCH_SIZE="77")
    settings = read(fly)
    assert settings["SHENGJI_PV_BATCH_SIZE"] == "77" and release_env.RELEASE not in settings
    (tmp_path / "server" / "releases" / "r57.json").unlink()
    with pytest.raises(FileNotFoundError):
        read(fly)


def test_a_file_that_holds_another_release_is_refused(read, tmp_path):
    with pytest.raises(ValueError, match=r"r57\.json holds release 56"):
        read(_checkout(tmp_path, release="56"))


@pytest.mark.parametrize("key", ["SHENGJI_BOT", "SHENGJI_PV_WORLDS", "SHENGJI_CWV_PRIOR_CKPT"])
def test_a_bot_setting_beside_the_release_is_refused(read, tmp_path, key):
    with pytest.raises(ValueError, match=f"remove {key}$"):
        read(_checkout(tmp_path, beside=f"  {key} = '64'\n"))


@pytest.mark.parametrize("beside", ["SHENGJI_PV_WORLDS = ''", "SHENGJI_PV_PACKAGE_PATH = '/tmp/package'"])
def test_what_the_server_accepts_beside_a_release_changes_no_setting(read, tmp_path, beside, monkeypatch):
    settings = read(_checkout(tmp_path, beside=f"  {beside}\n"))
    assert settings["SHENGJI_PV_WORLDS"] == "64"
    # the server accepts the same line
    monkeypatch.setattr(bot_recipe_build, "served_factory", lambda *_: None)
    key, value = beside.split(" = ")
    name = bot_recipe_build.register({}, {"SHENGJI_RELEASE": "57", key: value.strip("'")})
    assert name == settings["SHENGJI_BOT"]


def test_toml_values_are_read_as_the_strings_fly_exports(read, tmp_path):
    fly = _checkout(tmp_path)
    quoted = read(fly)
    text = fly.read_text()
    for spelling in ("5_7", '"057"', "57"):
        fly.write_text(text.replace("'57'", spelling))
        assert read(fly) == quoted
    fly.write_text(fly.read_text() + "  SHENGJI_PV_WORLDS = 0\n")
    with pytest.raises(ValueError, match=r"remove SHENGJI_PV_WORLDS$"):
        read(fly)


@pytest.mark.parametrize("raw", ["r57", "57.0", " 57", "-57", "\u0665\u0667"])
def test_a_release_that_is_not_a_number_is_refused(raw):
    with pytest.raises(release_env.ReleaseError, match="release number such as 57"):
        release_env.release_number({"SHENGJI_RELEASE": raw})
