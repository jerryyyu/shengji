"""Release environments, hash-pinned serving packages and served-bot builders for tests.

`release_env(n)` is release ``n``'s manifest env (``server/releases/r<n>.json``): the
``fly.toml`` ``[env]`` the server built that release from, volume paths included.  Tests that
pin an older search recipe take it from here.  The package fixtures fail, never skip, under
``SHENGJI_REQUIRE_PV_PACKAGE=1`` (the CI package-gate step).  `served_bot` builds a bot as the
server does: the registry's import-time pv-search registration, then ``make_bot(SHENGJI_BOT)``.
"""
import hashlib
import os
from pathlib import Path

import pytest

from shengji import releases
from test_encoder_round_compat import PACKAGE_SHA, REQUIRE_PACKAGE


def release_env(release: int) -> dict[str, str]:
    """Release ``release``'s manifest env, a fresh copy."""
    return dict(releases.load(release)["env"])


def release_name(release: int) -> str:
    return releases.load(release)["bot_name"]


RELEASE45 = "pv-search-491ee4bf-w64-k8-div-rc-tb-la-dtr-vd-radd86676-bury-hybrid-bwv-7a73e8fbf1a8"
RELEASE46 = release_name(46)
RELEASE48 = release_name(48)
RELEASE49 = release_name(49)
RELEASE50 = release_name(50)
RELEASE52 = release_name(52)
#: release 54 is release 53 with the 3 s bury budget, which moves the bury digest
BURY3_NAME = release_name(54)
RELEASE55 = release_name(55)
RELEASE56 = release_name(56)

#: the S17 belief package release 46 binds
S17_BELIEF_SHA = "763b5e0536549404b9b5c3449e2379f7af48a4b59c163928296ee904d4da4343"
#: the S58 belief package releases 48 and 49 bind
S58_BELIEF_SHA = "424445158f3392b57e40bb23e13a923009d734530d5253958d5c541a0d2a259e"
#: the G3 A value, FT1 prior and B1a belief packages of release 50; value and prior are still served
VALUE_SHA = "f4f4127ec0c8821b4aa07f7d651a4258c696f97a874707da2c78ad26c0c9b9fd"
PRIOR_SHA = "1fa201b288e78b3072979f55030aae44711ee214b50a14e155d0bbe11b6bb1bf"
BELIEF_SHA = "028131a03de0c69b5164cdd0f65369950340f58fe226f75d6d877aeda2ca8fc8"
VALUE_VOLUME_PATH = "/data/models/g3a-e04-f4f4127e.npz"
PRIOR_VOLUME_PATH = "/data/models/p0-ft1-1fa201b2.npz"
BELIEF_VOLUME_PATH = "/data/models/b1a-028131a0.npz"
#: the all-data unified pair of releases 53 and 54 (the belief package carries the unified trunk)
UNIFIED_SHA = "97c07be8614ed5c42e47882ff2ad4e68ffb6f174d071f14469f1d0a96f5490af"
UNIFIED_BELIEF_SHA = "1b1fd2deb43b109bd4577af6ffdb98977ad90525de8914c6cbae20e0d5ac77f4"
UNIFIED_VOLUME_PATH = "/data/models/ut-all-97c07be8.npz"
UNIFIED_BELIEF_VOLUME_PATH = "/data/models/ut-all-belief-1b1fd2de.npz"
#: RT4's unified pair, release 55's
RT4_SHA = "e2951d35eeabd167347c3b5608a8065dffb9bd304b51aa4759eabbba1ce05883"
RT4_BELIEF_SHA = "35e225cf3afd460d231a44192e60be8595a5d7fce81c860f0bfe3153506f66e3"
RT4_VOLUME_PATH = "/data/models/ut-rt4-e2951d35.npz"
RT4_BELIEF_VOLUME_PATH = "/data/models/ut-rt4-belief-35e225cf.npz"
#: RT5's unified pair, releases 56 and 57's
RT5_SHA = "d87eed7e92acc9b17ed1743a47ef282218bd10cd86e19f44c186a2e38ed8456f"
RT5_BELIEF_SHA = "1885595cebbb370409bbec7484e8f2690b769b26b8e9041693e72267aa89fb41"

#: the twelve lines release 46 adds above release 45: history-legal, belief-proposed play worlds,
#: the exact endgame search at 7 cards and the value-guided declaration at every first-round chance
V92_CANDIDATE_ENV = {"SHENGJI_PV_WORLD_HISTORY_LEGAL": "1",
                     "SHENGJI_PV_WORLD_HISTORY_DRAW": "1",
                     "SHENGJI_PV_BELIEF_WORLDS": "1",
                     "SHENGJI_PV_BELIEF_CKPT": "/data/models/s17long-e2-763b5e05.npz",
                     "SHENGJI_PV_BELIEF_SHA256": S17_BELIEF_SHA,
                     "SHENGJI_PV_EXACT_LEAD_ENDGAME": "1",
                     "SHENGJI_PV_EXACT_DEEP_CARDS": "7",
                     "SHENGJI_PV_EXACT_FOLLOW": "1",
                     "SHENGJI_PV_EXACT_FOLLOW_SOLVER": "compact-level",
                     "SHENGJI_PV_EXACT_FOLLOW_MAX_CARDS": "7",
                     "SHENGJI_PV_EXACT_FOLLOW_MAX_NODES": "50000000",
                     "SHENGJI_PV_VALUE_DECLARE_EVERY_FIRST": "1"}
#: every line release 50 carries above release 45: release 46's twelve and the lines releases
#: 48 (dtrx, the guarded greedy finish, the latency switches), 49 (sc8, lcc32) and 50 (the
#: FT1 prior pair, belief bury worlds) add
COMBO_KEYS = (*V92_CANDIDATE_ENV,
              "SHENGJI_PV_DOOMED_THROW_RESELECT_EXACT_GUARD",
              "SHENGJI_PV_LEAF_GREEDY_FINISH",
              "SHENGJI_PV_LEAF_GREEDY_FINISH_EXACT_SKIP",
              "SHENGJI_PV_LEAF_GREEDY_DEADLINE",
              "SHENGJI_PV_ENCODE_PREFIX_CACHE",
              "SHENGJI_PV_LEAF_GREEDY_STREAM",
              "SHENGJI_PV_ENCODE_BATCH_FAST",
              "SHENGJI_PV_ENCODE_NATIVE",
              "SHENGJI_PV_LEGAL_NATIVE",
              "SHENGJI_PV_LEAF_CACHE_RELEASE",
              "SHENGJI_PV_LEAF_CLONE_FAST",
              "SHENGJI_PV_LEAF_TRICK_CACHE",
              "SHENGJI_PV_WORLD_FAST",
              "SHENGJI_PV_SINGLETON_CHALLENGER", "SHENGJI_PV_LEAD_CONFIRM",
              "SHENGJI_PV_PRIOR_CKPT", "SHENGJI_PV_PRIOR_SHA256", "SHENGJI_PV_BURY_BELIEF_WORLDS")


def release45_env() -> dict[str, str]:
    """Release 45's search recipe: release 49's env (release 36's value pair) without the
    lines above release 45, which no manifest records."""
    env = {k: v for k, v in release_env(49).items() if k not in COMBO_KEYS}
    env["SHENGJI_BOT"] = RELEASE45
    return env


def _pinned(variable: str, sha: str, what: str) -> Path:
    """The package named by ``variable``, checked against ``sha``."""
    value = os.environ.get(variable)
    if not value:
        if REQUIRE_PACKAGE:
            pytest.fail(f"SHENGJI_REQUIRE_PV_PACKAGE=1 but {variable} is unset")
        pytest.skip(f"set {variable} (and SHENGJI_REQUIRE_PV_PACKAGE=1 in CI)")
    path = Path(value)
    if not path.exists():
        pytest.fail(f"pinned {what} package is missing: {path}")
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    assert actual == sha, f"{what} package is {actual[:12]}, not the pinned {sha[:12]}"
    return path


@pytest.fixture(scope="module")
def pinned_belief_package(pinned_production_package):
    return _pinned("SHENGJI_PV_BELIEF_PACKAGE_PATH", S17_BELIEF_SHA, "S17 belief")


@pytest.fixture(scope="module")
def pinned_release48_belief_package(pinned_production_package):
    return _pinned("SHENGJI_PV_BELIEF48_PACKAGE_PATH", S58_BELIEF_SHA, "S58 belief")


@pytest.fixture(scope="module")
def release50_packages():
    return {"value": _pinned("SHENGJI_PV50_PACKAGE_PATH", VALUE_SHA, "release-50 value"),
            "prior": _pinned("SHENGJI_PV50_PRIOR_PACKAGE_PATH", PRIOR_SHA, "release-50 prior"),
            "belief": _pinned("SHENGJI_PV50_BELIEF_PACKAGE_PATH", BELIEF_SHA, "release-50 belief")}


@pytest.fixture(scope="module")
def release53_pair():
    return {"unified": _pinned("SHENGJI_PV_UNIFIED_PACKAGE_PATH", UNIFIED_SHA, "release-53 unified"),
            "belief": _pinned("SHENGJI_PV_UNIFIED_BELIEF_PACKAGE_PATH", UNIFIED_BELIEF_SHA,
                              "release-53 belief")}


@pytest.fixture(scope="module")
def release55_pair():
    return {"unified": _pinned("SHENGJI_PV_RT4_UNIFIED_PACKAGE_PATH", RT4_SHA, "release-55 unified"),
            "belief": _pinned("SHENGJI_PV_RT4_BELIEF_PACKAGE_PATH", RT4_BELIEF_SHA, "release-55 belief")}


@pytest.fixture(scope="module")
def release56_pair():
    return {"unified": _pinned("SHENGJI_PV_RT5_UNIFIED_PACKAGE_PATH", RT5_SHA, "release-56 unified"),
            "belief": _pinned("SHENGJI_PV_RT5_BELIEF_PACKAGE_PATH", RT5_BELIEF_SHA, "release-56 belief")}


def apply_to_process(monkeypatch, env: dict) -> None:
    """Export ``env`` into the process environment as Fly does at boot.  The engine switch
    and the log directory stay the test process's: the engine is chosen at import and logs go
    to the test's tmp path."""
    for key, value in env.items():
        if key not in ("SHENGJI_FAST", "SHENGJI_LOG_DIR"):
            monkeypatch.setenv(key, str(value))


def served_bot(env: dict, monkeypatch, *, seed: int = 17):
    """``(name, bot)`` built from ``env`` (volume paths already mapped to local copies) as the
    server builds it.  The registry is a scratch copy, so no name leaks into other tests."""
    from shengji.ai import registry

    for key in list(os.environ):
        if key.startswith("SHENGJI_PV_"):
            monkeypatch.delenv(key)
    apply_to_process(monkeypatch, env)
    monkeypatch.setattr(registry, "REGISTRY", {k: v for k, v in registry.REGISTRY.items()
                                               if not k.startswith("pv-search-")})
    registry._register_pv_search_from_env()
    name = env["SHENGJI_BOT"]
    return name, registry.make_bot(name, seed=seed)


def r46_entries(path, belief_path):
    """Release 46's env, served name and factory on the release-36 value and S17 belief copies."""
    from shengji.train import pv_search_policy as pv

    env = release_env(46)
    recipe = pv.pv_env_recipe({**env, "SHENGJI_PV_CKPT": str(path), "SHENGJI_PV_SHA256": PACKAGE_SHA,
                               "SHENGJI_PV_BELIEF_CKPT": str(belief_path)})
    entries = pv.pv_registry_entries(**recipe)
    name, = entries
    return env, name, entries[name]


def r48_local_env(path, belief_path, env=None) -> dict:
    """``env`` (release 48's by default) with the value and belief volume paths mapped to local
    copies."""
    env = release_env(48) if env is None else env
    return {**env, "SHENGJI_PV_CKPT": str(path), "SHENGJI_PV_SHA256": PACKAGE_SHA,
            "SHENGJI_PV_BELIEF_CKPT": str(belief_path)}


def r48_entries(path, belief_path, env=None):
    from shengji.train import pv_search_policy as pv

    env = release_env(48) if env is None else env
    entries = pv.pv_registry_entries(**pv.pv_env_recipe(r48_local_env(path, belief_path, env)))
    name, = entries
    return env, name, entries[name]


def r49_served_bot(path, belief_path, monkeypatch, *, env=None, seed=17):
    """`served_bot` on the release-36 value and S58 belief copies, release 49's env by default."""
    env = r48_local_env(path, belief_path, release_env(49) if env is None else env)
    return served_bot(env, monkeypatch, seed=seed)


def r50_local_env(packages, env=None) -> dict:
    """``env`` (release 50's by default) with the release-50 volume paths mapped to the local
    copies; the hashes stay the pinned ones."""
    env = release_env(50) if env is None else env
    return {**env, "SHENGJI_PV_CKPT": str(packages["value"]),
            "SHENGJI_PV_PRIOR_CKPT": str(packages["prior"]),
            "SHENGJI_PV_BELIEF_CKPT": str(packages["belief"])}


def r50_served_bot(packages, monkeypatch, *, env=None, seed=17):
    return served_bot(r50_local_env(packages, env), monkeypatch, seed=seed)


def r53_local_env(packages, pair, env=None) -> dict:
    """``env`` (release 53's by default) with the volume paths mapped to the local copies (the
    card-play prior only where the env binds one); a belief package that carries the unified
    trunk comes from ``pair``."""
    env = release_env(53) if env is None else env
    out = {**env, "SHENGJI_PV_CKPT": str(packages["value"])}
    if "SHENGJI_PV_PRIOR_CKPT" in env:
        out["SHENGJI_PV_PRIOR_CKPT"] = str(packages["prior"])
    paired = env.get("SHENGJI_PV_BELIEF_SHA256") in (UNIFIED_BELIEF_SHA, RT4_BELIEF_SHA, RT5_BELIEF_SHA)
    out["SHENGJI_PV_BELIEF_CKPT"] = str(pair["belief"] if paired else packages["belief"])
    if "SHENGJI_PV_UNIFIED_CKPT" in env:
        out["SHENGJI_PV_UNIFIED_CKPT"] = str(pair["unified"])
    return out


def r53_served_bot(packages, pair, monkeypatch, *, env=None, seed=17):
    return served_bot(r53_local_env(packages, pair, env), monkeypatch, seed=seed)
