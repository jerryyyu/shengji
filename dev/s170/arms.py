"""S170 arms: release 55 as served against release 55 plus one served_config named override.

Both sides come from `served_config.served_env` over the tree's ``fly.toml`` with the release 55
packages mapped to verified local copies.  The defender takes no override; the exploiter takes only
the arm's overrides.  `side_envs` refuses unless each side's `unexplained_diff` is empty and the
two environments differ in exactly the override keys and the re-derived ``SHENGJI_BOT``.
"""
from pathlib import Path

from shengji import releases
from shengji.eval import served_config

RELEASE = 55
BLOCK_SEED0 = 2717000000
BLOCK_CLUSTERS = 3060
PILOT_DEALS = 20
#: arm -> (overrides, exploiter name suffix, duel seed0, pilot seed0); order is the run order
ARMS = {
    "B": (("ubv",), "-ubv", 2717000000, 2717003000),
    "D": (("udv",), "-udv", 2717001000, 2717003020),
    "BD": (("ubv", "udv"), "-ubv-udv", 2717002000, 2717003040),
}
ARM_DEALS = 1000
#: the stage each override moves to the unified readout
SITE_OF = {"ubv": "bury", "udv": "declare"}


class ArmError(ValueError):
    pass


def reservation(arm, kind):
    """``(seed0, deals)`` of an arm's duel or pilot reservation."""
    if arm not in ARMS:
        raise ArmError(f"unknown arm {arm!r}")
    _, _, seed0, pilot0 = ARMS[arm]
    if kind == "duel":
        return seed0, ARM_DEALS
    if kind == "pilot":
        return pilot0, PILOT_DEALS
    raise ArmError(f"unknown kind {kind!r}")


def enabled_sites(arm):
    return frozenset(SITE_OF[o] for o in ARMS[arm][0])


def mappings(directories):
    """fly.toml volume path -> verified local copy, for every release 55 package."""
    manifest = releases.load(RELEASE)
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, Path(directory)))
    if set(paths) != set(manifest["packages"]):
        raise ArmError(f"missing release {RELEASE} packages: {sorted(set(manifest['packages']) - set(paths))}")
    mapped = releases.local_env(manifest, paths)
    return {v: mapped[k] for k, v in served_config.fly_env().items() if k in mapped and v != mapped[k]}


def side_envs(arm, directories):
    """``(defender env, exploiter env, wiring receipt)`` for ``arm``."""
    if arm not in ARMS:
        raise ArmError(f"unknown arm {arm!r}")
    overrides, suffix, _, _ = ARMS[arm]
    manifest = releases.load(RELEASE)
    if releases.fly_env() != manifest["env"]:
        raise ArmError(f"fly.toml is not release {RELEASE}'s env")
    maps = mappings(directories)
    defender = served_config.served_env(mappings=maps)
    exploiter = served_config.served_env(mappings=maps, overrides=overrides)
    bad = dict(defender=served_config.unexplained_diff(defender, mappings=maps),
               exploiter=served_config.unexplained_diff(exploiter, overrides=overrides, mappings=maps))
    if bad["defender"] or bad["exploiter"]:
        raise ArmError(f"unexplained environment differences: {bad}")
    diff = served_config.env_diff(exploiter, defender)
    want = sorted(served_config.override_keys(overrides) | {"SHENGJI_BOT"})
    if diff != want:
        raise ArmError(f"the sides differ in {diff}, not exactly {want}")
    if defender["SHENGJI_BOT"] != manifest["bot_name"]:
        raise ArmError("the defender is not release 55 as served")
    if exploiter["SHENGJI_BOT"] != manifest["bot_name"] + suffix:
        raise ArmError(f"exploiter name {exploiter['SHENGJI_BOT']!r} does not end {suffix!r}")
    if served_config.registry_name(defender) != defender["SHENGJI_BOT"] \
            or served_config.registry_name(exploiter) != exploiter["SHENGJI_BOT"]:
        raise ArmError("a side's recipe does not register its name")
    receipt = dict(arm=arm, overrides=list(overrides), defender_name=defender["SHENGJI_BOT"],
                   exploiter_name=exploiter["SHENGJI_BOT"], env_diff=diff,
                   unexplained_diff=bad, mappings=dict(sorted(maps.items())))
    return defender, exploiter, receipt
