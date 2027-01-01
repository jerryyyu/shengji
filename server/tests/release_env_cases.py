"""The cases every reader of ``SHENGJI_RELEASE`` passes: a test module imports them and supplies
``read``, a fixture that gives its reader as a function from a ``fly.toml`` path to settings."""
import json
from pathlib import Path

import pytest

from shengji import release_env
from shengji.train import bot_recipe_build

RELEASES = Path(__file__).resolve().parents[1] / "releases"


def _checkout(tmp_path, release="57", beside="", **env):
    """A checkout whose r57.json is release ``release``'s file, changed by ``env``."""
    directory = tmp_path / "server" / "releases"
    directory.mkdir(parents=True)
    manifest = json.loads((RELEASES / f"r{release}.json").read_text())
    manifest["env"].update(env)
    (directory / "r57.json").write_text(json.dumps(manifest))
    fly = tmp_path / "fly.toml"
    fly.write_text(f"[env]\n  SHENGJI_RELEASE = '57'\n  OMP_NUM_THREADS = '1'\n{beside}")
    return fly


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
