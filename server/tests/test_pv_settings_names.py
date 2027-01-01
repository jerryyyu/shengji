"""Every ``SHENGJI_PV_*`` name is a known setting, and an unknown one refuses."""
import json
import re
from pathlib import Path

import pytest

from shengji.eval.served_config import NAMED_OVERRIDES, fly_env
from shengji.releases import RELEASES_DIR
from shengji.train import pv_search_policy as pv

PACKAGE = Path(pv.__file__).resolve().parents[1]
RELEASES = sorted(RELEASES_DIR.glob("r*.json"))


def _release_env(path):
    return json.loads(path.read_text())["env"]


@pytest.mark.parametrize("path", RELEASES, ids=lambda path: path.stem)
def test_every_saved_release_parses(path):
    assert pv.pv_env_recipe(_release_env(path))


def test_the_live_config_and_every_named_override_parse():
    pv.refuse_unknown_settings(fly_env())
    for override in NAMED_OVERRIDES.values():
        pv.refuse_unknown_settings(override)


@pytest.mark.parametrize("key, hint", [
    ("SHENGJI_PV_LEAD_ANCHR", "did you mean SHENGJI_PV_LEAD_ANCHOR?"),
    ("SHENGJI_PV_WIDE_LEAD_ADMISSION", "SHENGJI_PV_WIDE_LEAD_ADMISSION"),
    ("SHENGJI_PV_WORLDSPACKAGE_PATH", "SHENGJI_PV_WORLDSPACKAGE_PATH"),
])
@pytest.mark.parametrize("value", ["", "0", "1"])
def test_an_unknown_setting_refuses_and_is_named(key, hint, value):
    with pytest.raises(pv.PVSearchPolicyError, match="unknown pv-search settings") as error:
        pv.pv_env_recipe({**_release_env(RELEASES[-1]), key: value})
    assert key in str(error.value) and hint in str(error.value)


def test_other_variables_are_not_settings():
    pv.refuse_unknown_settings({"PATH": "/bin", "SHENGJI_BOT": "x", "SHENGJI_PV_PACKAGE_PATH": "/x",
                                "SHENGJI_PV_RT5_UNIFIED_PACKAGE_PATH": "/x"})


def test_every_name_the_code_mentions_is_a_setting():
    mentioned = {name for path in PACKAGE.rglob("*.py")
                 for name in re.findall(r"SHENGJI_PV_([A-Z0-9]+(?:_[A-Z0-9]+)*)\b(?!_)", path.read_text())}
    assert "UNIFIED_FAST" in pv.SETTINGS and "WORLDS" in mentioned
    assert mentioned <= pv.SETTINGS


def test_no_code_reads_an_unread_setting():
    text = "\n".join(path.read_text() for path in PACKAGE.rglob("*.py")
                     if path.name != "pv_search_policy.py")
    assert not [name for name in pv.UNREAD_SETTINGS if "SHENGJI_PV_" + name in text]
