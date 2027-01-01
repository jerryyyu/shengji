"""Every reader of ``SHENGJI_RELEASE`` takes the same bot from the same files.

The experiments' reader (`served_config.fly_env`) and the iOS payload's run the shared cases here, the
trajectory runner's in `test_y_trajectory_runner`; the server refuses what they refuse.
"""
import importlib.util
from pathlib import Path

import pytest

from release_env_cases import (  # noqa: F401 - the cases, here on `read` below
    test_a_bot_setting_beside_the_release_is_refused,
    test_a_file_that_holds_another_release_is_refused,
    test_the_release_is_read_from_the_checkout_fly_toml_is_in,
    test_toml_values_are_read_as_the_strings_fly_exports,
    test_what_the_server_accepts_beside_a_release_changes_no_setting,
)
from shengji import release_env
from shengji.eval import served_config

REPO = Path(__file__).resolve().parents[2]


def _module(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


belief_bundle = _module(REPO / "web" / "ios" / "pybot" / "belief_bundle.py")
READERS = {
    "experiments": served_config.fly_env,
    "ios": lambda fly: belief_bundle.served_settings(fly, fly.parent / "server" / "releases"),
}


@pytest.fixture(params=READERS)
def read(request):
    return READERS[request.param]


@pytest.mark.parametrize("raw", ["r57", "57.0", " 57", "-57", "\u0665\u0667"])
def test_a_release_that_is_not_a_number_is_refused(raw):
    with pytest.raises(release_env.ReleaseError, match="release number such as 57"):
        release_env.release_number({"SHENGJI_RELEASE": raw})
