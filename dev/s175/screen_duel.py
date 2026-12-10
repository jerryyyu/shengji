"""Play both mirrors of caller-supplied deals with an eligible RT5 comparison."""
import argparse
from array import array
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "server/scripts"), str(ROOT / "dev/s170"), str(ROOT)]

import duel
import readout
from arms import PLAY_CAP_SECONDS
from shengji import releases
from shengji.engine import fast, rules_profile
from shengji.engine.cards import make_deck, total_points
from shengji.engine.round import HAND_SIZE, KITTY_MULTIPLIER, KITTY_SIZE
from shengji.eval import served_config
from shengji.train.pv_search_policy import pv_env_recipe

if __package__:
    from .screen_export import RT6_CONFIRM_WINDOW, RT6_WAIVER_WINDOW, verified_duel_env, waiver_identity
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from screen_export import RT6_CONFIRM_WINDOW, RT6_WAIVER_WINDOW, verified_duel_env, waiver_identity


SCHEMA = "s175-paired-deal-v3"
KIND = "screen"
SCREEN_DEALS = 3_920
CONFIRM_DEALS = 7_840
UNIFIED_BURY_ARM = "A-ubv"
WIDE_BURY_ARM = "A-ubv-k128"
PAIRED_BURY_ARM = "A-ubv-k256-vs-k64"
PAIRED_BURY_CAPS = {"def": 64, "ex": 256}
UNIFIED_DECLARE_ARM = "A-ubv-udv-vs-ubv"
S208_WINDOW = "s208-rt5-udv-2941170000"
CAPACITY_ARM = "A-ubv-capacity-vs-ubv"
S181_WINDOW = "s181-rt5-capacity-2941190000"
CAPACITY_SUFFIX = "-capacity-product-v1"
CAPACITY_ATTEMPTS = 512
CAPACITY_MEAN = 0.01
PLAY_RIDER_ARM = "A-ubv-play-riders-vs-ubv"
COMBO_ARM = "R56-s190-combo-vs-R56"
RT6_ARM = "RT6-A-ubv-vs-R56"
RT6_WINDOW = RT6_WAIVER_WINDOW
CONFIRM_ARMS = (UNIFIED_BURY_ARM, RT6_ARM)
R56_ARMS = (COMBO_ARM, RT6_ARM)
COMBO_WINDOW = "s190-combo-2941260000"
COMBO_R2_WINDOW = "s190-combo-r2-2941261000"
COMBO_SHA256 = "8fd136cdb93d26289f6468d7be8395cea7fccac0d87e78545b90fb980870854e"
WINDOWED_DEV_ARMS = (PLAY_RIDER_ARM, COMBO_ARM)
PAIRED_ARMS = (PAIRED_BURY_ARM, UNIFIED_DECLARE_ARM, CAPACITY_ARM, RT6_ARM, *WINDOWED_DEV_ARMS)
BURY_ARMS = (UNIFIED_BURY_ARM, WIDE_BURY_ARM, *PAIRED_ARMS)
SCREEN_ARMS = ("A", "B", *BURY_ARMS)
WIDE_BURY_DEALS = 1_000
WIDE_BURY_MEAN = 0.01
WIDE_BURY_K_ENV = "SHENGJI_PV_BURY_WIDE_K"
DECK_COUNTS = Counter(make_deck())
DECK_POINTS = total_points(DECK_COUNTS.elements())
REVISED_FAULT_POLICY = "rt5-mini-fault-share-0001"
REVISED_FAULT_SHARE = 0.0001
PAIR_KEYS = {f"SHENGJI_PV_{model}_{field}" for model in ("UNIFIED", "BELIEF") for field in ("CKPT", "SHA256")}


def package_keys(arm: str) -> set[str]:
    return {"SHENGJI_PV_UNIFIED_CKPT", "SHENGJI_PV_UNIFIED_SHA256"} if arm == COMBO_ARM else PAIR_KEYS


def eligible_screen_env(root, arm, *pins, **options):
    if options.get("rt6_screen_waiver") is not None and arm != RT6_ARM:
        raise ValueError("the named RT6 waiver cannot qualify another arm")
    if arm == COMBO_ARM:
        if any(pins) or options:
            raise ValueError("the combo uses its selected package, without a fit export override")
        package = Path(root).resolve() / "combo.npz"
        return {"SHENGJI_PV_UNIFIED_CKPT": str(package), "SHENGJI_PV_UNIFIED_SHA256": COMBO_SHA256}
    if (arm == RT6_ARM) != (options.get("r56_initializer_package") is not None):
        raise ValueError("the RT6 comparison requires its R56 initializer package")
    if arm in BURY_ARMS:
        arm = "A"
        options["arm_a_only"] = True
    return verified_duel_env(root, arm, *pins, **options)


def side_envs(directories, package_env, arm="A"):
    manifest = releases.load(56 if arm in R56_ARMS else 55)
    if set(package_env) != package_keys(arm):
        raise ValueError("challenger package pins differ from the comparison contract")
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, Path(directory).resolve()))
    if set(paths) != set(manifest["packages"]):
        raise ValueError(f"missing control packages: {sorted(set(manifest['packages']) - set(paths))}")
    control = releases.local_env(manifest, paths)
    challenger = dict(control, **package_env)
    if arm == COMBO_ARM:
        package = Path(challenger["SHENGJI_PV_UNIFIED_CKPT"])
        if (not package.is_absolute() or not package.is_file() or package.resolve() != package
                or challenger["SHENGJI_PV_UNIFIED_SHA256"] != COMBO_SHA256):
            raise ValueError("S190 combo package differs from its reviewed pin")
        with package.open("rb") as data:
            if file_digest(data, "sha256").hexdigest() != COMBO_SHA256:
                raise ValueError("S190 combo package differs from its reviewed pin")
    elif arm in BURY_ARMS and arm != RT6_ARM:
        challenger = served_config.apply_overrides(challenger, ("ubv",))
    if arm == WIDE_BURY_ARM:
        challenger[WIDE_BURY_K_ENV] = "128"
    if arm == PAIRED_BURY_ARM:
        control = dict(challenger, **{WIDE_BURY_K_ENV: str(PAIRED_BURY_CAPS["def"])})
        challenger[WIDE_BURY_K_ENV] = str(PAIRED_BURY_CAPS["ex"])
        control["SHENGJI_BOT"] = served_config.registry_name(control)
        for side, env in (("def", control), ("ex", challenger)):
            recipe = pv_env_recipe(env)
            if (recipe["bury_wide_k"] != PAIRED_BURY_CAPS[side]
                    or recipe["bury_config"].model_worlds != 32):
                raise ValueError(f"{side}: wrong paired bury width or model worlds")
    if arm in (UNIFIED_DECLARE_ARM, CAPACITY_ARM, PLAY_RIDER_ARM):
        control = dict(challenger, SHENGJI_BOT=served_config.registry_name(challenger))
    if arm == UNIFIED_DECLARE_ARM:
        challenger = served_config.apply_overrides(challenger, ("udv",))
    if arm == PLAY_RIDER_ARM:
        challenger.update(SHENGJI_PV_EXACT_FOLLOW_ANYTIME_EIGHT="1",
                          SHENGJI_PV_PUBLIC_FORCED_SINGLETON="1")
    name = served_config.registry_name(challenger)
    if arm != CAPACITY_ARM and name == control["SHENGJI_BOT"]:
        raise ValueError("the comparison registered the same policy name for both sides")
    challenger["SHENGJI_BOT"] = name
    return control, challenger


def _validate_score(mirror, where):
    banker, ex_team = mirror.get("banker"), mirror.get("ex_team")
    if type(banker) is not int or banker not in range(4) or type(ex_team) is not int or ex_team not in (0, 1):
        raise ValueError(f"{where}: invalid banker or exploiter team")
    plays, tricks = mirror.get("plays"), mirror.get("committed_tricks")
    if (not isinstance(plays, list) or not plays or len(plays) % 4
            or any(not isinstance(play, list) or len(play) != 5 for play in plays)):
        raise ValueError(f"{where}: malformed or incomplete play records")
    if (not isinstance(tricks, list) or len(plays) != 4 * len(tricks)
            or any(not isinstance(trick, list) or len(trick) != 3
                   or any(type(value) is not int for value in trick)
                   or not 1 <= trick[0] <= HAND_SIZE or not 0 <= trick[1] < 4
                   or not 0 <= trick[2] <= 40 * trick[0] or trick[2] % 5
                   for trick in tricks)
            or sum(size for size, _, _ in tricks) != HAND_SIZE):
        raise ValueError(f"{where}: play coverage differs from the completed hand")

    leader = banker
    attacker_trick_points = 0
    for index, (_, winner, points) in enumerate(tricks):
        side = "ex" if leader % 2 == ex_team else "def"
        opponent = "def" if side == "ex" else "ex"
        if [play[0] for play in plays[4 * index:4 * (index + 1)]] != [side, opponent, side, opponent]:
            raise ValueError(f"{where}: play sides disagree with the committed trick order")
        if winner % 2 != banker % 2:
            attacker_trick_points += points
        leader = winner
    if type(mirror.get("last_trick_winner")) is not int or mirror["last_trick_winner"] != leader:
        raise ValueError(f"{where}: last winner disagrees with the committed final trick")

    buried = mirror["bury"].get("buried")
    if (not isinstance(buried, list) or len(buried) != KITTY_SIZE
            or any(not isinstance(card, str) for card in buried)
            or not Counter(buried) <= DECK_COUNTS):
        raise ValueError(f"{where}: invalid buried cards")
    kitty_points = total_points(buried)
    if type(mirror.get("kitty_points")) is not int or mirror["kitty_points"] != kitty_points:
        raise ValueError(f"{where}: kitty points disagree with buried cards")
    if sum(points for _, _, points in tricks) + kitty_points != DECK_POINTS:
        raise ValueError(f"{where}: committed tricks and kitty do not account for all deck points")
    bonus = kitty_points * KITTY_MULTIPLIER * tricks[-1][0] if leader % 2 != banker % 2 else 0
    if type(mirror.get("kitty_bonus")) is not int or mirror["kitty_bonus"] != bonus:
        raise ValueError(f"{where}: kitty bonus disagrees with the final trick")
    if (type(mirror.get("attacker_points")) is not int
            or mirror["attacker_points"] != attacker_trick_points + bonus):
        raise ValueError(f"{where}: attacker points disagree with committed tricks and kitty")


def _deal_count(arm):
    return WIDE_BURY_DEALS if arm in (WIDE_BURY_ARM, PAIRED_BURY_ARM, CAPACITY_ARM, *WINDOWED_DEV_ARMS) else SCREEN_DEALS


def _reservation(arm, seed0, deals, rehearsal, *, confirmation=False):
    if arm not in SCREEN_ARMS:
        raise ValueError(f"unknown matched fit arm {arm!r}")
    if type(seed0) is not int or seed0 < 0 or type(deals) is not int or deals < 1:
        raise ValueError("invalid S175 screen seed reservation")
    if type(rehearsal) is not bool:
        raise ValueError("rehearsal must be a boolean")
    if confirmation:
        if arm not in CONFIRM_ARMS or rehearsal or deals != CONFIRM_DEALS:
            raise ValueError(f"S175 confirmation requires A+ubv or RT6 and all {CONFIRM_DEALS} reserved deals")
        return
    expected = _deal_count(arm)
    if rehearsal and deals >= expected:
        raise ValueError("a full screen cannot be scored as a rehearsal")
    if not rehearsal and deals != expected:
        raise ValueError(f"the S175 screen requires all {expected} reserved deals")


def _validate_paired_bury(bury, seed):
    receipt = bury.get("receipt")
    work = receipt.get("work") if isinstance(receipt, dict) else None
    cap = PAIRED_BURY_CAPS.get(bury.get("side"))
    count = work.get("candidate_count") if isinstance(work, dict) else None
    if (bury["fallback_reason"] is not None or cap is None
            or type(count) is not int or not 1 <= count <= cap
            or any(type(work.get(key)) is not int or work[key] != expected
                   for key, expected in (("candidate_cap", cap), ("model_worlds", 32), ("sampled_model_worlds", 32),
                                         ("belief_fallbacks", 0), ("leaf_fallbacks", 0)))
            or receipt.get("expected_rows") != count * 32):
        raise ValueError(f"seed {seed}: incomplete paired bury work")


def _validate_slot(seed, slot, seed0, *, cohort_allows_fallbacks=False):
    if (type(seed) is not int or not isinstance(slot, dict) or slot.get("schema") != SCHEMA
            or type(slot.get("seed")) is not int or type(slot.get("seed0")) is not int or slot["seed0"] != seed0):
        raise ValueError("wrong S175 slot identity")
    if slot.get("status") != "complete":
        return
    mirrors = slot.get("mirrors")
    if not isinstance(mirrors, list):
        raise ValueError(f"seed {seed}: malformed S175 mirrors")
    kind, rank, banker = duel.round_plan(seed - seed0)
    for mirror in mirrors:
        if not isinstance(mirror, dict) or type(mirror.get("mirror")) is not int:
            raise ValueError(f"seed {seed}: malformed S175 mirror")
        if ("planned_banker" not in mirror
                or (mirror.get("round_kind"), mirror.get("trump_rank"), mirror["planned_banker"])
                != (kind, rank, banker) or type(mirror["planned_banker"]) is not type(banker)
                or (banker is not None and mirror.get("banker") != banker)):
            raise ValueError(f"seed {seed}: round differs from the paired seed plan")
        bury, declares = mirror.get("bury"), mirror.get("declares")
        if (not isinstance(bury, dict) or "fallback_reason" not in bury
                or not isinstance(declares, list)
                or any(not isinstance(d, dict) or "fallback_reason" not in d for d in declares)):
            raise ValueError(f"seed {seed}: missing bury or declaration completion evidence")
        if slot.get("arm") == PAIRED_BURY_ARM:
            _validate_paired_bury(bury, seed)
        if slot.get("arm") == CAPACITY_ARM:
            delivery = mirror.get("capacity_delivery")
            if (not isinstance(delivery, dict) or set(delivery) != {"complete", "short"}
                    or type(delivery["complete"]) is not int or delivery["complete"] <= 0
                    or type(delivery["short"]) is not int or delivery["short"] < 0):
                raise ValueError(f"seed {seed}: missing capacity draw delivery")
        for d in declares:
            reason = d["fallback_reason"]
            if reason is not None and (not cohort_allows_fallbacks or d.get("evaluated") is not False
                                       or not isinstance(reason, str) or not reason):
                raise ValueError(f"seed {seed}: declaration fallback without valid allowance evidence")
        plays = mirror.get("plays")
        if (not isinstance(plays, list) or not plays
                or any(not isinstance(p, list) or len(p) != 5 or not readout._timing(p[4]) for p in plays)):
            raise ValueError(f"seed {seed}: incomplete play timing")
        if slot.get("arm") == CAPACITY_ARM and delivery["short"] and not any(
                play[0] == "ex" and (play[1] == "fallback" or play[3]) for play in plays):
            raise ValueError(f"seed {seed}: short capacity draw without a recorded fault")
        _validate_score(mirror, f"seed {seed} mirror {mirror['mirror']}")


def _names(package_dirs, package_env, arm="A"):
    control, challenger = side_envs(package_dirs, package_env, arm)
    name = challenger["SHENGJI_BOT"]
    return {"def": control["SHENGJI_BOT"], "ex": name + CAPACITY_SUFFIX if arm == CAPACITY_ARM else name}


class CapacitySide:
    def __init__(self, env):
        self.base = duel.Side(env)
        self.env = self.base.env
        self.name = self.base.name + CAPACITY_SUFFIX

    def make(self, seed):
        from dev.s176.capacity_search import _bind_capacity_draw

        bot = self.base.make(seed)
        if bot.worlds != 64:
            raise ValueError("S181 requires 64 requested worlds per draw")
        bot.capacity_draw_receipts = _bind_capacity_draw(bot, max_attempts=CAPACITY_ATTEMPTS)
        if bot.policy_name != self.name:
            raise ValueError("capacity sampler identity differs from the screen arm")
        return bot

    def delivery(self, bots):
        receipts = [row for bot in bots for row in bot.capacity_draw_receipts]
        complete = sum(row["requested"] == row["accepted"] == 64 and row["shortfall"] == 0
                       for row in receipts)
        return dict(complete=complete, short=len(receipts) - complete)


def _site_checks(arm, unified_model):
    if arm not in BURY_ARMS:
        return dict(sites=())
    if arm not in R56_ARMS and (not isinstance(unified_model, str) or len(unified_model) != 8):
        raise ValueError("missing A unified bury model identity")
    checks = dict(sites=("bury",), unified_model=unified_model)
    if arm in PAIRED_ARMS:
        checks["unified_bury_sides"] = readout.SIDES
    if arm == UNIFIED_DECLARE_ARM:
        checks["sites"] = ("bury", "declare")
    return checks


def bury_model(arm, package_env):
    if arm in R56_ARMS:
        baseline = releases.load(56)["env"]["SHENGJI_PV_UNIFIED_SHA256"]
        return {"def": baseline[:8], "ex": package_env["SHENGJI_PV_UNIFIED_SHA256"][:8]}
    if arm in BURY_ARMS:
        return package_env["SHENGJI_PV_UNIFIED_SHA256"][:8]
    return None


def validate_slots(slots, *, arm, seed0, deals, package_dirs, package_env):
    """Check both sides against the reserved comparison before returning outcome rows."""
    _reservation(arm, seed0, deals, deals != _deal_count(arm))
    if not isinstance(slots, dict):
        raise ValueError("S175 slots must be keyed by deal seed")
    names = _names(package_dirs, package_env, arm)
    for seed, slot in slots.items():
        _validate_slot(seed, slot, seed0)
    return readout.validate_mirrors(
        slots, arm=arm, kind=KIND, seed0=seed0, deals=deals, names=names,
        suffix=None, play_cap=PLAY_CAP_SECONDS,
        **_site_checks(arm, bury_model(arm, package_env)),
    )


def _record_times(samples, rows):
    for _, row in rows:
        samples["bury"][row["bury"]["side"]].append(row["bury"]["seconds"])
        if "declare" in samples:
            for declaration in row["declares"]:
                samples["declare"][declaration["side"]].append(declaration["seconds"])
        for side, _, _, _, seconds in row["plays"]:
            samples[side].append(seconds)


def _score_confirmation(result: dict, levels: dict, samples: dict) -> tuple[bool, dict]:
    declare = {side: readout.latency(times) for side, times in samples["declare"].items()}
    result["declare_timing"] = {
        "R56" if result["arm"] == RT6_ARM else "R55": declare["def"], "candidate": declare["ex"],
    }
    bar = dict(mean=readout.CONFIRM_BAR_MEAN, lb95_two_sided=readout.CONFIRM_BAR_LB95)
    passed = levels["ci95"][0] > bar["lb95_two_sided"] and levels["mean"] >= bar["mean"]
    return passed, bar


def _score(result, names, levels, points, samples):
    s208 = result["arm"] == UNIFIED_DECLARE_ARM
    bootstrap = {"ci80": True} if s208 else {}
    if result["arm"] == RT6_ARM and result.get("stage") == "confirmation":
        bootstrap["lb95_one_sided"] = True
    levels, points = readout.boot(levels, **bootstrap), readout.boot(points, **bootstrap)
    timing = {side: readout.latency(samples[side]) for side in readout.SIDES}
    result.update(names=names, outcome=dict(levels=levels, points=points),
                  play_timing=dict(R55=timing["def"], candidate=timing["ex"],
                                   p90_delta_seconds=timing["ex"]["p90"] - timing["def"]["p90"]))
    if result["arm"] in BURY_ARMS:
        result["bury_timing"] = {side: readout.latency(values) for side, values in samples["bury"].items()}
        candidate_bury = result["bury_timing"]["ex"]
        if candidate_bury is None:
            raise ValueError("missing candidate bury timing")
        if not result["rehearsal"] and not s208 and result["arm"] not in (CAPACITY_ARM, *WINDOWED_DEV_ARMS):
            result["bury_bar"] = dict(p99_seconds=3, fallbacks=0)
            if result["arm"] == PAIRED_BURY_ARM:
                result["bury_bar"] = dict(p99_seconds=1.0, fallbacks=0)
            elif "fault_policy" in result:
                share = 0.0 if result["arm"] == RT6_ARM and result.get("stage") == "confirmation" else float(REVISED_FAULT_SHARE)
                result["bury_bar"] = dict(p99_seconds=3, fallback_max_share=share)
    if result["arm"] in (*WINDOWED_DEV_ARMS, RT6_ARM):
        name = "R56" if result["arm"] in R56_ARMS else "A_ubv"
        result["play_timing"][name] = result["play_timing"].pop("R55")
    if result["rehearsal"]:
        return dict(result, verdict="REHEARSAL_VALID")
    if s208:
        declare = {side: readout.latency(times) for side, times in samples["declare"].items()}
        if any(value is None for value in declare.values()):
            raise ValueError("missing an S208 declaration timing arm")
        result["declare_timing"] = dict(A_ubv=declare["def"], A_ubv_udv=declare["ex"])
        result["play_timing"]["A_ubv"] = result["play_timing"].pop("R55")
        return dict(result, verdict="PASS" if levels["ci95"][0] > -0.010 else "FAIL",
                    bar=dict(lb95_two_sided=-0.010))
    if result.get("stage") == "confirmation":
        passed, bar = _score_confirmation(result, levels, samples)
    else:
        minimum_mean = {WIDE_BURY_ARM: WIDE_BURY_MEAN, CAPACITY_ARM: CAPACITY_MEAN,
                        PLAY_RIDER_ARM: 0.010, COMBO_ARM: 0.015}.get(
            result["arm"], readout.SCREEN_BAR_MEAN)
        passed = levels["mean"] >= minimum_mean and levels["lb80"] > readout.SCREEN_BAR_LB80
        bar = dict(mean=minimum_mean, lb80=readout.SCREEN_BAR_LB80)
    if result["arm"] == PAIRED_BURY_ARM:
        result["candidate_caps"] = PAIRED_BURY_CAPS
        result["play_timing"]["control_k64"] = result["play_timing"].pop("R55")
    if "bury_bar" in result:
        passed = passed and candidate_bury["p99"] <= result["bury_bar"]["p99_seconds"]
    return dict(result, verdict="PASS" if passed else "FAIL", bar=bar)


def analyze(slots, *, arm, seed0, deals, package_dirs, package_env, rehearsal):
    """Score one reservation after the caller authenticates the slot bytes."""
    _reservation(arm, seed0, deals, rehearsal)
    if arm == UNIFIED_DECLARE_ARM or (arm in (PAIRED_BURY_ARM, CAPACITY_ARM, *WINDOWED_DEV_ARMS) and not rehearsal):
        raise ValueError("the paired comparison requires the sealed streaming reader")
    validity, rows = validate_slots(slots, arm=arm, seed0=seed0, deals=deals,
                                    package_dirs=package_dirs, package_env=package_env)
    result = dict(schema="s175-screen-result-v1", arm=arm, seed0=seed0, deals=deals,
                  rehearsal=rehearsal, validity=validity)
    if rows is None:
        return dict(result, verdict=validity["verdict"])

    pairs = [slot["mirrors"] for _, slot in sorted(slots.items())]
    samples = {side: array("d") for side in readout.SIDES}
    samples["bury"] = {side: array("d") for side in readout.SIDES}
    _record_times(samples, rows)
    return _score(result, slots[seed0]["names"],
                  [(m0["ex_levels"] + m1["ex_levels"]) / 2 for m0, m1 in pairs],
                  [(m0["ex_attacker_points_signed"] + m1["ex_attacker_points_signed"]) / 2 for m0, m1 in pairs], samples)


def _compare_declares(mirrors):
    first, second = mirrors
    usable = set(make_deck())
    traces = []
    for mirror in mirrors:
        calls, choices = mirror["declare_calls"], mirror.get("declare_comparison")
        if (not isinstance(choices, list) or len(choices) != len(calls)
                or mirror.get("declare_worlds") != {"ex": 64, "def": 64}
                or any(entry.get("evaluated") is not True or entry.get("fallback_reason") is not None
                       or type(entry.get("worlds")) is not int or type(entry.get("completed")) is not int
                       or entry["worlds"] != 64 or entry["completed"] != 64
                       for entry in mirror["declares"])):
            raise ValueError("incomplete S208 declaration evidence")
        for index, (call, choice) in enumerate(zip(calls, choices, strict=True)):
            if not isinstance(choice, list) or len(choice) != 3 or choice[0] != index:
                raise ValueError("S208 declaration trace is not call-aligned")
            _, view, cards = choice
            if (view is None and (call[3] or cards is not None)
                    or view is not None and (not isinstance(view, str) or not re.fullmatch("[a-f0-9]{64}", view))
                    or cards is not None and (not isinstance(cards, list) or not 1 <= len(cards) <= 2
                                               or any(not isinstance(card, str) or card not in usable
                                                      for card in cards))):
                raise ValueError("malformed S208 declaration comparison entry")
        traces.append(choices)
    count = Counter(matched=0, changed=0, unmatched=0)
    for left, right, call, other in zip(*traces, first["declare_calls"], second["declare_calls"], strict=True):
        if left[1] is None and right[1] is None:
            continue
        if call[1:3] != other[1:3] or left[1] != right[1]:
            count["unmatched"] += 1
        else:
            count["matched"] += 1
            count["changed"] += left[2] != right[2]
    return count


def analyze_records(records, *, arm, seed0, deals, names, rehearsal, unified_model=None,
                    fault_policy=None, confirmation=False):
    """Validate one authenticated slot at a time and retain only paired scalars."""
    _reservation(arm, seed0, deals, rehearsal, confirmation=confirmation)
    result = dict(schema="s175-screen-result-v1", arm=arm, seed0=seed0, deals=deals, rehearsal=rehearsal)
    if confirmation:
        result["stage"] = "confirmation"
    cohort = {side: Counter() for side in readout.SIDES}
    levels, points = [], []
    declare_matches = Counter(matched=0, changed=0, unmatched=0)
    differing_levels = []
    capacity_delivery = Counter(complete=0, short=0)
    samples = {side: array("d") for side in readout.SIDES}
    samples["bury"] = {side: array("d") for side in readout.SIDES}
    if confirmation or arm == UNIFIED_DECLARE_ARM:
        samples["declare"] = {side: array("d") for side in readout.SIDES}
    site_checks = _site_checks(arm, unified_model)
    if arm in PAIRED_ARMS and not rehearsal and fault_policy != REVISED_FAULT_POLICY:
        raise ValueError("paired comparison requires the reserved symmetric fault policy")
    if fault_policy is not None:
        if fault_policy != REVISED_FAULT_POLICY:
            raise ValueError("unknown S175 fault policy")
        result["fault_policy"] = fault_policy
    for seed, slot in records:
        if seed != seed0 + len(levels) or len(levels) >= deals:
            raise ValueError("duplicate, out-of-order or unreserved S175 seed")
        _validate_slot(seed, slot, seed0, cohort_allows_fallbacks=fault_policy is not None)
        validity, rows = readout.validate_mirrors(
            {seed: slot}, arm=arm, kind=KIND, seed0=seed, deals=1, names=names,
            suffix=None, play_cap=PLAY_CAP_SECONDS, cohort_counts=cohort,
            cohort_allows_fallbacks=fault_policy is not None, **site_checks,
        )
        if rows is None:
            return dict(result, verdict=validity["verdict"], validity=validity, invalid_seed=seed)
        _record_times(samples, rows)
        if arm == CAPACITY_ARM:
            for _, row in rows:
                capacity_delivery.update(row["capacity_delivery"])
        levels.append(sum(row["ex_levels"] for _, row in rows) / 2)
        if arm == UNIFIED_DECLARE_ARM:
            matched = _compare_declares([row for _, row in rows])
            declare_matches.update(matched)
            if matched["changed"]:
                differing_levels.append(levels[-1])
        points.append(sum(row["ex_attacker_points_signed"] for _, row in rows) / 2)
    if len(levels) != deals:
        raise ValueError(f"incomplete S175 reservation: {len(levels)} of {deals} slots")
    share = 0 if confirmation and arm == RT6_ARM else REVISED_FAULT_SHARE
    ceilings = readout.CEILINGS if fault_policy is None else dict.fromkeys(readout.CEILINGS, share)
    validity = readout.va.arm_fault_ceilings(cohort, ceilings, arms=readout.SIDES)
    result.update(validity=validity, validated_deals=deals)
    if arm == CAPACITY_ARM:
        result["capacity_delivery"] = dict(capacity_delivery)
    if validity["verdict"] != readout.va.VALID:
        return dict(result, verdict=validity["verdict"])
    if arm == UNIFIED_DECLARE_ARM:
        matched_n = declare_matches["matched"]
        if not matched_n:
            raise ValueError("no S208 matched declaration opportunities")
        result["declare_comparison"] = dict(
            **declare_matches, change_rate=declare_matches["changed"] / matched_n,
            differing_deals=len(differing_levels), differing_deal_rate=len(differing_levels) / len(levels),
            paired_levels_on_differing_deals=readout.boot(differing_levels, ci80=True) if differing_levels else None)
    return _score(result, dict(ex=names["ex"], defender=names["def"]), levels, points, samples)


def _apply_rt6_waiver(
    args: argparse.Namespace, parser: argparse.ArgumentParser, options: dict[str, Path | str | bool],
) -> None:
    if args.rt6_screen_waiver:
        waiver = waiver_identity(confirmation=args.confirmation)
        seed0 = 3010010000 if args.confirmation else 3010000000
        if args.arm != RT6_ARM or args.seed0 != seed0 or args.rt6_screen_waiver != waiver["window"]:
            parser.error("the RT6 waiver is restricted to its registered stage and window")
        options["rt6_screen_waiver"] = args.rt6_screen_waiver
        options["confirmation"] = args.confirmation


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-root", required=True, type=Path)
    parser.add_argument("--arm", required=True, choices=SCREEN_ARMS)
    parser.add_argument("--r55-inputs-sha256")
    parser.add_argument("--fit-settings-sha256")
    parser.add_argument("--init-sha256")
    parser.add_argument("--baseline-sha256")
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--heldout-source-root", type=Path)
    parser.add_argument("--initializer-path", type=Path)
    parser.add_argument("--r56-initializer-package", type=Path)
    parser.add_argument("--rt6-screen-waiver", choices=(RT6_WAIVER_WINDOW, RT6_CONFIRM_WINDOW))
    parser.add_argument("--arm-a-only", action="store_true")
    parser.add_argument("--package-dir", action="append", type=Path, required=True,
                        help="directory with control packages by their manifest basenames, repeatable")
    parser.add_argument("--seed0", required=True, type=int, help="first deal seed in the caller's reservation")
    parser.add_argument("--start-seed", type=int, help="first seed in this batch, defaults to --seed0")
    parser.add_argument("--deals", required=True, type=int, help="number of contiguous deal seeds in this batch")
    parser.add_argument("--arm-b-only", action="store_true")
    parser.add_argument("--confirmation", action="store_true")
    args = parser.parse_args(argv)
    if args.arm != COMBO_ARM and not all((args.r55_inputs_sha256, args.fit_settings_sha256,
                                          args.init_sha256, args.baseline_sha256)):
        parser.error("the selected fit requires all four source pins")
    if args.arm_b_only and args.arm != "B":
        parser.error("--arm-b-only requires arm B")
    start = args.seed0 if args.start_seed is None else args.start_seed
    if args.confirmation and args.arm not in CONFIRM_ARMS:
        parser.error("--confirmation requires A+ubv or RT6")
    window = CONFIRM_DEALS if args.confirmation else _deal_count(args.arm)
    if not 0 <= args.seed0 <= start or args.deals < 1 or start + args.deals > args.seed0 + window:
        parser.error("the batch must be nonempty and fit inside the reserved window at nonnegative --seed0")

    # A profile installed at package import can outlive the environment setting.
    if rules_profile.active() != rules_profile.DEFAULT or rules_profile.requested() != rules_profile.DEFAULT:
        parser.error("RT5 screen requires the default R55 rules")
    options = {}
    if args.source_root is not None:
        options["source_root"] = args.source_root
    if args.heldout_source_root is not None:
        options["heldout_source_root"] = args.heldout_source_root
    if args.initializer_path is not None:
        options["initializer_path"] = args.initializer_path
    if args.r56_initializer_package is not None:
        options["r56_initializer_package"] = args.r56_initializer_package
    _apply_rt6_waiver(args, parser, options)
    if args.arm_a_only:
        options["arm_a_only"] = True
    if args.arm_b_only:
        options["arm_b_only"] = True
    package_env = eligible_screen_env(args.out_root, args.arm, args.r55_inputs_sha256,
                                    args.fit_settings_sha256, args.init_sha256, args.baseline_sha256, **options)
    if args.rt6_screen_waiver:
        print(json.dumps(waiver_identity(confirmation=args.confirmation), sort_keys=True), file=sys.stderr, flush=True)
    defender, challenger = side_envs(args.package_dir, package_env, args.arm)
    if not fast.is_active():
        raise ValueError("the paired producer requires the compiled R55 engine (SHENGJI_FAST=1)")
    control = duel.Side(defender)
    candidate = CapacitySide(challenger) if args.arm == CAPACITY_ARM else duel.Side(challenger)
    def report_fault(row):
        print("S175_PLAY_FAULT " + json.dumps(dict(row, arm=args.arm), allow_nan=False),
              file=sys.stderr, flush=True)

    faulted = False
    names = dict(defender=control.name, ex=candidate.name)
    for seed in range(start, start + args.deals):
        slot = dict(schema=SCHEMA, arm=args.arm, kind=KIND, seed=seed, seed0=args.seed0)
        try:
            mirrors = duel.play_deal(seed, args.seed0, control, candidate, PLAY_CAP_SECONDS,
                                     record_tricks=True, declare_compare=args.arm == UNIFIED_DECLARE_ARM,
                                     play_fault_observer=report_fault)
            encoded = json.dumps(dict(slot, status="complete", names=names, mirrors=mirrors), allow_nan=False)
        except Exception as exc:
            faulted = True
            encoded = json.dumps(dict(slot, status="fault", error=type(exc).__name__, detail=str(exc)[:500]))
        print(encoded, flush=True)
    return int(faulted)


if __name__ == "__main__":
    raise SystemExit(main())
