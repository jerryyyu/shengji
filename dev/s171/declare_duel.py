"""Paired DEV comparison of the S171 declaration gate with BD and served R55.

Both mirrors reuse the S170 rank plan, seat seeds and served-budget runner.
BD and A play R55 on the same fresh deal keys. The planner also constructs
B for capacity checks. Its nested evaluation must fit the serving deadline.
"""
import argparse
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "dev/s170")]

import arms as s170_arms
import duel
import readout
from shengji import releases, seeds
from shengji.engine import fast
from shengji.eval import served_config

BD = s170_arms.ARMS["BD"][0]
ARMS = {"BD": BD, "A": (*BD, "vde"), "B": (*BD, "vde", "lpft", "vdsb")}
DEV_ARMS = ("BD", "A")
SEED0 = 2724000000
WINDOW = "s171-declare-duel-2724000000"
DEALS = 1000
SLOT_SCHEMA = "s171-declare-duel-v1"
SITES = frozenset(("bury", "declare"))
BAR_MEAN = 0.01
BAR_DECLARE_P99 = 0.6
_SIDES = {}


def check_seed_window(seed0):
    registry = seeds.load()
    registration = seeds.find(registry, WINDOW)
    if (seed0 != SEED0 or registration is None or registration["purpose"] != "screen"
            or seeds.span_of(registration) != seeds.window(seed0, DEALS)):
        raise ValueError("the S171 paired reservation does not match its registered window")
    seeds.require_disjoint(registry, seed0, DEALS, exclude_name=WINDOW)


def control_env(directories):
    """Resolve the release packages once for a cohort of paired arms."""
    manifest = releases.load(s170_arms.RELEASE)
    reference_env = manifest["env"]
    maps = s170_arms.mappings(directories)
    defender = served_config.served_env(base_env=reference_env, mappings=maps)
    if (defender["SHENGJI_BOT"] != manifest["bot_name"]
            or served_config.registry_name(defender) != defender["SHENGJI_BOT"]
            or served_config.unexplained_diff(defender, base_env=reference_env, mappings=maps)):
        raise ValueError("defender environment does not match R55")
    return defender, maps


A_NAME = (
    "pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm-la-dtr-dtrx-"
    "vd-vdef-vde-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-r3cc711a7-bury-hybrid-bwv-"
    "bbw-2822aaa70ede-sc8-usharee2951d35-uvaluee2951d35-ureplye2951d35-ufast-ubv-udv"
)


def expected_names():
    bd = s170_arms.expected_names("BD")
    return {"BD": bd, "A": {"def": bd["def"], "ex": A_NAME}}


def candidate_env(arm, defender, maps):
    """Construct each arm through the same production registry as R55."""
    overrides = ARMS[arm]
    reference_env = releases.load(s170_arms.RELEASE)["env"]
    candidate = served_config.served_env(base_env=reference_env, mappings=maps, overrides=overrides)
    expected = sorted(served_config.override_keys(overrides) | {"SHENGJI_BOT"})
    if (served_config.unexplained_diff(candidate, base_env=reference_env, mappings=maps, overrides=overrides)
            or served_config.env_diff(candidate, defender) != expected):
        raise ValueError(f"{arm}: the environment does not match the R55 comparison plan")
    if arm in DEV_ARMS and names(defender, candidate) != expected_names()[arm]:
        raise ValueError(f"{arm}: the registry returned a different R55 recipe")
    tokens = set(candidate["SHENGJI_BOT"].split("-"))
    if not set(overrides) <= tokens:
        raise ValueError(f"{arm}: recipe name does not represent all overrides")
    return candidate


def names(defender, candidate):
    return {"def": defender["SHENGJI_BOT"], "ex": candidate["SHENGJI_BOT"]}


def plan(directories):
    defender, maps = control_env(directories)
    result = {}
    for arm, overrides in ARMS.items():
        candidate = candidate_env(arm, defender, maps)
        result[arm] = {"overrides": list(overrides), "names": names(defender, candidate),
                       "duel_enabled": arm in DEV_ARMS}
    return result


def write_deal(arm, seed, defender, candidate, out):
    """Write both mirrors as one resumable deal for a preflighted launcher."""
    if arm not in DEV_ARMS or type(seed) is not int or not SEED0 <= seed < SEED0 + DEALS:
        raise ValueError("unrecognized arm or unreserved deal")
    directory = Path(out).resolve() / arm
    directory.mkdir(parents=True, exist_ok=True)
    if directory.resolve() != directory or not directory.is_dir():
        raise ValueError(f"{directory}: expected canonical arm directory")
    path = directory / f"{seed}.json"
    row = dict(schema=SLOT_SCHEMA, seed=seed, arm=arm, kind="duel",
               names={"defender": defender["SHENGJI_BOT"], "ex": candidate["SHENGJI_BOT"]})
    if path.exists() or path.is_symlink():
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"{path}: expected canonical deal file")
        saved = json.loads(path.read_bytes())
        if (not isinstance(saved, dict) or any(saved.get(key) != value for key, value in row.items())
                or saved.get("status") != "complete"):
            raise ValueError(f"{path}: existing deal does not match this comparison")
        mirrors = saved.get("mirrors")
        if (not isinstance(mirrors, list) or len(mirrors) != 2
                or any(not isinstance(mirror, dict)
                       or mirror.get("mirror") != team or mirror.get("ex_team") != team
                       or mirror.get("names") != names(defender, candidate)
                       for team, mirror in enumerate(mirrors))):
            raise ValueError(f"{path}: existing deal does not contain both named mirrors")
        return seed
    key = (arm, tuple(sorted(defender.items())), tuple(sorted(candidate.items())))
    if key not in _SIDES:
        if fast.is_active() != (defender.get("SHENGJI_FAST") == "1"):
            raise ValueError("engine mode differs from the pinned R55 environment")
        _SIDES[key] = duel.Side(defender), duel.Side(candidate)
    mirrors = duel.play_deal(seed, SEED0, *_SIDES[key], declare_details=True)
    encoded = json.dumps(dict(row, status="complete", mirrors=mirrors), allow_nan=False) + "\n"
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                            prefix=".slot-", suffix=".tmp", delete=False) as target:
        temporary = Path(target.name)
        try:
            target.write(encoded)
            target.close()
            path.hardlink_to(temporary)
        finally:
            temporary.unlink()
    return seed


def _declare_timing_reasons(arm, where, mirror):
    details = mirror.get("declare_details")
    if not isinstance(details, list) or len(details) != len(mirror["declare_calls"]):
        yield f"{where}: missing timing or options for declaration calls"
        return
    declarations = {row["call"]: row for row in mirror["declares"]}
    for call, detail in zip(mirror["declare_calls"], details, strict=True):
        index, seat, final, admitted = call
        expected_side = "ex" if seat % 2 == mirror["ex_team"] else "def"
        if (not isinstance(detail, dict) or detail.get("call") != index or detail.get("seat") != seat
                or detail.get("side") != expected_side or detail.get("final") is not final
                or type(detail.get("has_option")) is not bool or not readout._timing(detail.get("seconds"))):
            yield f"{where}: malformed declaration call detail at {index}"
            continue
        gate = detail.get("expected_gate")
        if (gate not in (None, "every", "every_first", "final", "heuristic")
                or admitted != (gate is not None) or (admitted and not detail["has_option"])):
            yield f"{where}: admission and legal option disagree at call {index}"
        if arm == "A" and expected_side == "ex" and admitted != detail["has_option"]:
            yield f"{where}: the candidate did not check every legal declaration chance at call {index}"
        if gate == "every" and (arm != "A" or expected_side != "ex" or final or mirror["round_kind"] != "fixed_banker"):
            yield f"{where}: the new gate fired outside the fixed-banker arm at call {index}"
        if admitted:
            declaration = declarations[index]
            if (declaration.get("gate") != gate
                    or declaration["seconds"] != round(detail["seconds"], 4)
                    or declaration.get("leaf_first_trick") != "heuristic"
                    or declaration.get("leaf_first_trick_fallbacks") != 0
                    or declaration.get("served_bury") is not None):
                yield f"{where}: declaration timing or execution does not match call {index}"


def _timing_reasons(arm, rows):
    for where, mirror in rows:
        bury = mirror["bury"]
        if bury.get("leaf_first_trick") != "heuristic" or bury.get("leaf_first_trick_fallbacks") != 0:
            yield f"{where}: bury first-trick mode is wrong or fell back"
        yield from _declare_timing_reasons(arm, where, mirror)


def _latencies(rows):
    by_side = {side: {"calls": [], "admitted": [], "per_round": []} for side in readout.SIDES}
    for _, mirror in rows:
        totals = dict.fromkeys(readout.SIDES, 0.0)
        for detail in mirror["declare_details"]:
            side, seconds = detail["side"], detail["seconds"]
            by_side[side]["calls"].append(seconds)
            if detail["expected_gate"] is not None:
                by_side[side]["admitted"].append(seconds)
            totals[side] += seconds
        for side, total in totals.items():
            by_side[side]["per_round"].append(total)
    return {side: {label: readout.latency(values) for label, values in timings.items()}
            for side, timings in by_side.items()}


def analyze(slots_by_arm, names_by_arm, seed0):
    """Validate BD and A completely before deriving the two-arm DEV comparison."""
    if set(slots_by_arm) != set(DEV_ARMS) or set(names_by_arm) != set(DEV_ARMS):
        raise ValueError("expected BD and A on the same paired seeds")
    if names_by_arm != expected_names():
        return {"verdict": "DEV_INVALID", "reason": "policy names differ from the pinned R55 arms"}
    out = {"validity": {}}
    rows_by_arm = {}
    for arm in DEV_ARMS:
        slots = slots_by_arm[arm]
        if any(row.get("schema") != SLOT_SCHEMA for row in slots.values()):
            raise ValueError(f"{arm}: unexpected deal schema")
        issues = []
        check, rows = readout.validate_mirrors(slots, arm=arm, kind="duel", seed0=seed0,
                                              deals=DEALS, names=names_by_arm[arm], sites=SITES,
                                              suffix=None, play_cap=None)
        out["validity"][arm] = check
        if rows is not None:
            issues.extend(_timing_reasons(arm, rows))
            for seed, slot in slots.items():
                kind, rank, banker = duel.round_plan(seed - seed0)
                for mirror in slot["mirrors"]:
                    if ((mirror.get("round_kind"), mirror.get("trump_rank"), mirror.get("planned_banker"))
                            != (kind, rank, banker) or (banker is not None and mirror["banker"] != banker)):
                        issues.append(f"seed {seed}: round does not match the paired deal plan")
            if not issues:
                rows_by_arm[arm] = rows
        if issues:
            check.update(verdict="DEV_INVALID", detail_reasons=issues[:30])
    if len(rows_by_arm) != len(DEV_ARMS):
        return dict(out, verdict="DEV_INVALID")
    if not any(detail["expected_gate"] == "every" for _, row in rows_by_arm["A"]
               for detail in row["declare_details"]):
        return dict(out, verdict="DEV_INVALID", reason="the fixed-banker declare gate never fired")
    seed_range = range(seed0, seed0 + DEALS)
    values = {arm: [sum(row["ex_levels"] for row in slots[s]["mirrors"]) / 2 for s in seed_range]
              for arm, slots in slots_by_arm.items()}
    outcome = {f"{arm}_minus_R55": readout.boot(values[arm]) for arm in DEV_ARMS}
    outcome["A_minus_BD"] = readout.boot(
        [a - b for a, b in zip(values["A"], values["BD"], strict=True)])
    timing = {arm: _latencies(rows) for arm, rows in rows_by_arm.items()}
    levels = outcome["A_minus_R55"]
    p99 = timing["A"]["ex"]["admitted"]
    strength_bar_met = (levels["mean"] >= BAR_MEAN and levels["lb80"] > 0
                        and outcome["A_minus_BD"]["mean"] > 0)
    return dict(out, verdict="VALID", outcome=outcome, timing=timing, strength_bar_met=strength_bar_met,
                declare_p99_within_limit=p99 is not None and p99["p99"] <= BAR_DECLARE_P99)



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, action="append", type=Path)
    args = parser.parse_args()
    check_seed_window(SEED0)
    print(json.dumps(plan(args.inputs), allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
