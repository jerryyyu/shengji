"""S167 arm: release 55 plus the faithful belief draw with history-valid fill against release 55 as served.

Both sides come from `served_config.served_env` over the tree's ``fly.toml`` with the release 55
packages mapped to verified local copies.  The defender takes no override; the exploiter takes only
``bwf`` and ``hvf`` (``SHENGJI_PV_PROPOSAL_CAPS`` stays unset).  `side_envs` refuses unless each
side's `unexplained_diff` is empty, the two environments differ in exactly the override keys and the
re-derived ``SHENGJI_BOT``, and the exploiter's name is `EXPLOITER_NAME`.

The tokens land inside the name (``-bw-bwf-hvf-tb-``) and both recipe digests move, so the exploiter
name is pinned whole instead of as a suffix of the defender's.
"""
from pathlib import Path

from shengji import releases
from shengji.eval import served_config

RELEASE = 55
#: the registered window s167-dev-2916700000: the duel, the validity pilot, then 80 spare seeds
BLOCK_SEED0 = 2916700000
BLOCK_CLUSTERS = 1100
PILOT_DEALS = 20
ARM_DEALS = 1000
#: arm -> (overrides, duel seed0, pilot seed0)
ARMS = {"F": (("bwf", "hvf"), 2916700000, 2916701000)}
#: the registered window s167-fixture-2916800000: real-package test deals only, never read for outcome
FIXTURE_SEED0 = 2916800000
FIXTURE_DEALS = 8
KINDS = ("pilot", "duel", "fixture")
#: the kinds a lane runs; ``fixture`` is for tests
LANE_KINDS = ("pilot", "duel")
TREATMENT_TOKENS = "-bw-bwf-hvf-tb-"
EXPLOITER_NAME = (
    "pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-bwf-hvf-tb-ele-elt-elm-la-dtr-dtrx-vd-vdef"
    "-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-rb8dfbd10-bury-hybrid-bwv-bbw-64105a1d27a8-sc8"
    "-usharee2951d35-uvaluee2951d35-ureplye2951d35-ufast")
#: the faithful proposal's ID in the decision record (`belief_numpy.PROPOSAL_FAITHFUL`)
FAITHFUL_PROPOSAL = "s17-marginals-sinkhorn-hall-faithful-v1"


class ArmError(ValueError):
    pass


def reservation(arm, kind):
    """``(seed0, deals)`` of an arm's duel, validity pilot or test fixture."""
    if arm not in ARMS:
        raise ArmError(f"unknown arm {arm!r}")
    _, seed0, pilot0 = ARMS[arm]
    if kind == "duel":
        return seed0, ARM_DEALS
    if kind == "pilot":
        return pilot0, PILOT_DEALS
    if kind == "fixture":
        return FIXTURE_SEED0, FIXTURE_DEALS
    raise ArmError(f"unknown kind {kind!r}")


def play_cap(kind):
    """DEV kinds run uncapped, as S170's DEV kinds did."""
    if kind not in KINDS:
        raise ArmError(f"unknown kind {kind!r}")
    return None


def full_verdict_kind(kind):
    return kind == "duel"


def mappings(directories):
    """Release manifest volume path -> verified local copy, for every release 55 package."""
    manifest = releases.load(RELEASE)
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, Path(directory)))
    if set(paths) != set(manifest["packages"]):
        raise ArmError(f"missing release {RELEASE} packages: {sorted(set(manifest['packages']) - set(paths))}")
    mapped = releases.local_env(manifest, paths)
    return {v: mapped[k] for k, v in manifest["env"].items() if k in mapped and v != mapped[k]}


def side_envs(arm, directories):
    """``(defender env, exploiter env, wiring receipt)`` for ``arm``."""
    if arm not in ARMS:
        raise ArmError(f"unknown arm {arm!r}")
    overrides = ARMS[arm][0]
    manifest = releases.load(RELEASE)
    reference_env = manifest["env"]
    maps = mappings(directories)
    defender = served_config.served_env(base_env=reference_env, mappings=maps)
    exploiter = served_config.served_env(base_env=reference_env, mappings=maps, overrides=overrides)
    bad = dict(defender=served_config.unexplained_diff(defender, base_env=reference_env, mappings=maps),
               exploiter=served_config.unexplained_diff(exploiter, base_env=reference_env,
                                                    overrides=overrides, mappings=maps))
    if bad["defender"] or bad["exploiter"]:
        raise ArmError(f"unexplained environment differences: {bad}")
    diff = served_config.env_diff(exploiter, defender)
    want = sorted(served_config.override_keys(overrides) | {"SHENGJI_BOT"})
    if diff != want:
        raise ArmError(f"the sides differ in {diff}, not exactly {want}")
    if any(exploiter[k] != "1" for k in served_config.override_keys(overrides)):
        raise ArmError("an override key is not 1 on the exploiter")
    if "SHENGJI_PV_PROPOSAL_CAPS" in exploiter or "SHENGJI_PV_PROPOSAL_CAPS" in defender:
        raise ArmError("SHENGJI_PV_PROPOSAL_CAPS must stay unset")
    if defender["SHENGJI_BOT"] != manifest["bot_name"]:
        raise ArmError("the defender is not release 55 as served")
    if exploiter["SHENGJI_BOT"] != EXPLOITER_NAME or TREATMENT_TOKENS not in EXPLOITER_NAME:
        raise ArmError(f"exploiter name {exploiter['SHENGJI_BOT']!r} is not the pinned treatment name")
    if served_config.registry_name(defender) != defender["SHENGJI_BOT"] \
            or served_config.registry_name(exploiter) != exploiter["SHENGJI_BOT"]:
        raise ArmError("a side's recipe does not register its name")
    receipt = dict(arm=arm, overrides=list(overrides), defender_name=defender["SHENGJI_BOT"],
                   exploiter_name=exploiter["SHENGJI_BOT"], env_diff=diff,
                   unexplained_diff=bad, mappings=dict(sorted(maps.items())))
    return defender, exploiter, receipt
