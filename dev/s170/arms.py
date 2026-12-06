"""S170 arms: release 55 as served against release 55 plus one served_config named override.

Both sides come from `served_config.served_env` over the pinned release 55 manifest with the
packages mapped to verified local copies.  The defender takes no override; the exploiter takes only
the arm's overrides.  `side_envs` refuses unless each side's `unexplained_diff` is empty and the
two environments differ in exactly the override keys and the re-derived ``SHENGJI_BOT``.
"""
from pathlib import Path
import sys

from shengji import releases
from shengji.eval import served_config

if not __package__:
    # Direct script imports need the checkout root for sibling dev packages.
    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)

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
BD16_ARM = "BD16"
BD16_SEED0 = 2734000000
BD16_CONFIRM_SEED0 = 2736000000
BD16_NAME = (
    "pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm-la-dtr-dtrx-"
    "vd-vdef-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-r8bc6be52-bury-hybrid-bwv-bbw-37e233d392c6-"
    "sc8-usharee2951d35-uvaluee2951d35-ureplye2951d35-ufast-ubv-udv"
)
STACK_ARM = "STACK"
REDUCED_STACK_ARM = "STACK_SERVED_BELIEF"
STACK_ARMS = (STACK_ARM, REDUCED_STACK_ARM)
STACK_SEED0 = 2731000000
STACK_RESCREEN_KIND = "screen_v2"
STACK_RESCREEN_SEED0 = 2732000000
REDUCED_STACK_SEED0 = 2733000000
REDUCED_STACK_CONFIRM_SEED0 = 2735000000
STACK_CAPACITY_SEED0 = 1011399999
STACK_CAPACITY_DEALS = 8
RUN_ARMS = (*ARMS, *STACK_ARMS, BD16_ARM)
ARM_DEALS = 1000
#: the two-stage screen of the passing DEV arm: BD only, its own block (s170-screen-2718000000), its own kinds, and the
#: 300 s per-mirror play cap every screen runs with (`PLAY_CAP_SECONDS`); DEV kinds stay uncapped
SCREEN_ARMS = ("BD",)
SCREEN_SEED0 = 2718000000
SCREEN_DEALS = 3920
SCREEN_PILOT_SEED0 = SCREEN_SEED0 + SCREEN_DEALS
SCREEN_BLOCK_CLUSTERS = SCREEN_DEALS + PILOT_DEALS
#: the confirmation of the screen pass: BD only, a fresh block (s170-confirm-2721000000), 7,840 deals then its pilot,
#: under the same cap
CONFIRM_SEED0 = 2721000000
CONFIRM_DEALS = 7840
CONFIRM_PILOT_SEED0 = CONFIRM_SEED0 + CONFIRM_DEALS
CONFIRM_BLOCK_CLUSTERS = CONFIRM_DEALS + PILOT_DEALS
PLAY_CAP_SECONDS = 300
KINDS = ("pilot", "duel", "screen_pilot", "screen", "confirmation_pilot", "confirmation", STACK_RESCREEN_KIND)
#: the capped kinds and their (full, pilot) reservations
_STAGED = {"screen": ((SCREEN_SEED0, SCREEN_DEALS), (SCREEN_PILOT_SEED0, PILOT_DEALS)),
           "confirmation": ((CONFIRM_SEED0, CONFIRM_DEALS), (CONFIRM_PILOT_SEED0, PILOT_DEALS))}
#: the stage each override moves to the unified readout
SITE_OF = {"ubv": "bury", "udv": "declare"}


class ArmError(ValueError):
    pass


def reservation(arm, kind):
    """``(seed0, deals)`` of an arm's DEV duel or pilot, its screen or screen pilot, or its confirmation or
    confirmation pilot reservation."""
    if arm == BD16_ARM:
        if kind == "capacity":
            return STACK_CAPACITY_SEED0, STACK_CAPACITY_DEALS
        if kind == "screen":
            return BD16_SEED0, SCREEN_DEALS
        if kind == "confirmation":
            return BD16_CONFIRM_SEED0, CONFIRM_DEALS
        raise ArmError(f"{arm} has no {kind!r} reservation")
    if arm in STACK_ARMS:
        if kind == "capacity":
            return STACK_CAPACITY_SEED0, STACK_CAPACITY_DEALS
        if kind == "screen":
            seed0 = REDUCED_STACK_SEED0 if arm == REDUCED_STACK_ARM else STACK_SEED0
            return seed0, SCREEN_DEALS
        if arm == REDUCED_STACK_ARM and kind == "confirmation":
            return REDUCED_STACK_CONFIRM_SEED0, CONFIRM_DEALS
        if arm == STACK_ARM and kind == STACK_RESCREEN_KIND:
            return STACK_RESCREEN_SEED0, SCREEN_DEALS
        raise ArmError(f"the stack has no {kind!r} reservation")
    if arm not in ARMS:
        raise ArmError(f"unknown arm {arm!r}")
    _, _, seed0, pilot0 = ARMS[arm]
    stage = kind[:-len("_pilot")] if kind.endswith("_pilot") else kind
    if stage in _STAGED:
        if arm not in SCREEN_ARMS:
            raise ArmError(f"arm {arm!r} has no {stage} reservation")
        full, pilot = _STAGED[stage]
        return full if kind == stage else pilot
    if kind == "duel":
        return seed0, ARM_DEALS
    if kind == "pilot":
        return pilot0, PILOT_DEALS
    raise ArmError(f"unknown kind {kind!r}")


def expected_names(arm):
    """The pinned defender and exploiter names required before a reader claims a reservation."""
    if arm in STACK_ARMS:
        from dev.r55stack.stack_round import arm_names
        return arm_names(arm)
    if arm not in ARMS and arm != BD16_ARM:
        raise ArmError(f"unknown arm {arm!r}")
    served = releases.load(RELEASE)["bot_name"]
    exploiter = BD16_NAME if arm == BD16_ARM else served + ARMS[arm][1]
    return {"ex": exploiter, "def": served}


def play_cap(kind):
    """The per-mirror play-phase wall cap of a kind, in seconds (None: uncapped)."""
    if kind == "capacity":
        return PLAY_CAP_SECONDS
    if kind not in KINDS:
        raise ArmError(f"unknown kind {kind!r}")
    return PLAY_CAP_SECONDS if kind.startswith(("screen", "confirmation")) else None


def full_verdict_kind(kind):
    """The kinds whose full, non-rehearsal reservation gets a strength verdict."""
    return kind in ("duel", "screen", "confirmation", STACK_RESCREEN_KIND)


def enabled_sites(arm):
    overrides, *_ = ARMS["BD" if arm == BD16_ARM else arm]
    return frozenset(SITE_OF[override] for override in overrides)


def declare_worlds(arm):
    """The full declaration budget each side must deliver on its admitted calls."""
    if arm == BD16_ARM:
        from dev.s171.declare_budget import EXPECTED_WORLDS
        return dict(EXPECTED_WORLDS)
    return {"def": 64, "ex": 64}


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
    if arm in STACK_ARMS:
        from dev.r55stack.stack_round import side_envs as stack_envs
        return stack_envs(directories, arm=arm)
    reference = "BD" if arm == BD16_ARM else arm
    if reference not in ARMS:
        raise ArmError(f"unknown arm {arm!r}")
    overrides, suffix, _, _ = ARMS[reference]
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
    if defender["SHENGJI_BOT"] != manifest["bot_name"]:
        raise ArmError("the defender is not release 55 as served")
    if exploiter["SHENGJI_BOT"] != manifest["bot_name"] + suffix:
        raise ArmError(f"exploiter name {exploiter['SHENGJI_BOT']!r} does not end {suffix!r}")
    if served_config.registry_name(defender) != defender["SHENGJI_BOT"] \
            or served_config.registry_name(exploiter) != exploiter["SHENGJI_BOT"]:
        raise ArmError("a side's recipe does not register its name")
    if arm == BD16_ARM:
        from dev.s171.declare_budget import BUDGET_KEY, reduced_candidate_env
        exploiter = reduced_candidate_env(arm, exploiter)
        diff = served_config.env_diff(exploiter, defender)
        if diff != sorted([*want, BUDGET_KEY]) or exploiter["SHENGJI_BOT"] != BD16_NAME:
            raise ArmError("the reduced declaration recipe differs from the pinned BD16 arm")
    receipt = dict(arm=arm, overrides=list(overrides), defender_name=defender["SHENGJI_BOT"],
                   exploiter_name=exploiter["SHENGJI_BOT"], env_diff=diff,
                   unexplained_diff=bad, mappings=dict(sorted(maps.items())))
    if arm == BD16_ARM:
        receipt["declare_worlds"] = declare_worlds(arm)
    return defender, exploiter, receipt
