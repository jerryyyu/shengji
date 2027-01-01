"""``SHENGJI_RELEASE`` is the served bot: its recipe, under its name, with nothing beside it."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from shengji import releases, served_release
from shengji.eval import served_config
from shengji.train import bot_recipe as br
from shengji.train import bot_recipe_build as build
from shengji.train import bot_recipe_settings as settings
from shengji.train.pv_search_policy import PVSearchPolicyError

SERVER = Path(__file__).resolve().parents[1]
#: the releases the server can play: the live one, its rollback and the oldest still supported
PLAYABLE = (55, 56, 57)


@pytest.fixture(autouse=True)
def _fresh():
    served_release.read_release.cache_clear()
    yield
    served_release.read_release.cache_clear()


@pytest.mark.parametrize("number", PLAYABLE)
def test_a_release_recipe_is_the_bot_its_settings_describe(number):
    manifest, release = releases.load(number), served_release.read_release(number)
    assert release.recipe == settings.recipe_from_settings(manifest["env"])[0]
    assert release.name == manifest["bot_name"] == build.long_name(release.recipe)
    pins = {package["basename"]: package["sha256"] for package in manifest["packages"].values()}
    loaded = {package.file: package.sha256 for package in release.recipe.packages()}
    assert loaded.items() <= pins.items()


def test_fly_toml_plays_release_57_from_one_line():
    env = served_config.tomllib.loads(served_config.FLY_TOML.read_text())["env"]
    served_release.refuse_bot_settings(env)
    release = served_release.served_release(env)
    assert release is not None and release.number == 57
    assert served_release.served_bot_name(env) == releases.load(57)["bot_name"]


def test_the_image_holds_the_release_files():
    dockerfile = (SERVER.parent / "Dockerfile").read_text()
    assert "COPY server/shengji ./shengji\n" in dockerfile
    assert "COPY server/releases ./releases\n" in dockerfile
    assert releases.RELEASES_DIR == SERVER / "releases"


def test_without_a_release_the_bot_is_the_named_one():
    assert served_release.served_release({}) is None
    assert served_release.served_bot_name({}) == "mc"
    assert served_release.served_bot_name({"SHENGJI_BOT": "smart"}) == "smart"
    registry = {}
    assert build.register(registry, {"SHENGJI_BOT": "smart"}) is None and registry == {}


@pytest.mark.parametrize("raw", ["r57", "57.0", " 57", "-57", "\u0665\u0667"])
def test_a_release_that_is_not_a_number_is_refused(raw):
    with pytest.raises(br.RecipeError, match="release number such as 57"):
        served_release.served_release({"SHENGJI_RELEASE": raw})


def test_a_release_without_a_recipe_or_a_file_is_refused():
    with pytest.raises(br.RecipeError, match="release 54 has no recipe"):
        served_release.served_release({"SHENGJI_RELEASE": "54"})
    with pytest.raises(FileNotFoundError):
        served_release.served_release({"SHENGJI_RELEASE": "9999"})


@pytest.mark.parametrize("key", ["SHENGJI_BOT", "SHENGJI_PV_WORLDS", "SHENGJI_PV_MISSPELLED", "SHENGJI_CWV_PRIOR_CKPT"])
def test_a_bot_setting_beside_a_release_is_refused(key):
    with pytest.raises(br.RecipeError, match=f"defines the whole bot; remove {key}$"):
        build.register({}, {"SHENGJI_RELEASE": "57", key: "1"})


def _release_file(tmp_path, monkeypatch, number=58, **changes):
    manifest = {**releases.load(57), "release": number, **changes}
    manifest["env"] = {**manifest["env"], "SHENGJI_BOT": manifest["bot_name"]}
    (tmp_path / "r58.json").write_text(json.dumps(manifest))
    (tmp_path / "recipes").mkdir(exist_ok=True)
    (tmp_path / "recipes" / "r58.json").write_bytes(releases.recipe_path(57).read_bytes())
    monkeypatch.setattr(releases, "RELEASES_DIR", tmp_path)


def test_a_release_is_named_for_its_recipe(tmp_path, monkeypatch):
    short = br.short_name(58, served_release.read_release(57).recipe)
    for name, error in ((short, "no file"), ("r58-00000000", "not its recipe's name")):
        _release_file(tmp_path, monkeypatch, bot_name=name)
        served_release.read_release.cache_clear()
        monkeypatch.setattr(build, "served_factory", lambda *_: pytest.fail("no file"))
        with pytest.raises((br.RecipeError, pytest.fail.Exception), match=error):
            build.register({}, {"SHENGJI_RELEASE": "58"})
        monkeypatch.undo()


def test_a_file_that_holds_another_release_is_refused(tmp_path, monkeypatch):
    _release_file(tmp_path, monkeypatch, number=57)
    with pytest.raises(releases.ManifestError, match=r"r58\.json holds release 57"):
        served_release.read_release(58)


def test_a_changed_model_file_is_refused(tmp_path):
    for package in served_release.read_release(57).recipe.packages():
        (tmp_path / package.file).write_bytes(b"not the package")
    with pytest.raises(PVSearchPolicyError, match=r"does not match|bound SHA256"):
        build.register({}, {"SHENGJI_RELEASE": "57", "SHENGJI_MODEL_DIR": str(tmp_path)})


def test_the_server_does_not_start_without_the_release_models(tmp_path):
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("SHENGJI_BOT", "SHENGJI_PV_", "SHENGJI_CWV_"))}
    env.update(SHENGJI_RELEASE="57", SHENGJI_MODEL_DIR=str(tmp_path), SHENGJI_LOG_DIR=str(tmp_path),
               SHENGJI_DATA_DIR=str(tmp_path))
    started = subprocess.run([sys.executable, "-c", "import shengji.api.server"], cwd=SERVER, env=env,
                             capture_output=True, text=True, check=False)
    assert started.returncode != 0
    assert "FileNotFoundError" in started.stderr and str(tmp_path) in started.stderr


def test_health_reports_the_release(tmp_path, monkeypatch):
    monkeypatch.delenv("SHENGJI_RELEASE", raising=False)
    assert served_release.release_health(lambda _: "0" * 64) is None
    monkeypatch.setenv("SHENGJI_RELEASE", "57")
    monkeypatch.setenv("SHENGJI_MODEL_DIR", str(tmp_path))
    asked = []
    health = served_release.release_health(lambda path: asked.append(path) or "f" * 64)
    assert asked == [str(tmp_path / "g3a-e04-f4f4127e.npz")]
    assert health == {"sha256": "f" * 64, "worlds": 64, "candidates": 8, "budget_seconds": "3",
                      "bury_arm": "hybrid", "bury_budget_seconds": "3",
                      "latency_switches": {"single_candidate_fast": False}}

    def missing(path):
        raise FileNotFoundError(path)
    assert served_release.release_health(missing)["error"].startswith("FileNotFoundError")
