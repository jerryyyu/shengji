"""Read a historical-vs-R55 tape and the same-deal R55-vs-R55 control."""

import argparse
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re

from dev.s175 import screen_duel
from shengji import releases, seeds


SCHEMA = "s198-role-replacements-v1"
TAPE_SCHEMA = "s198-matched-deal-v2"
TAPE_KIND = "historical-replacement"
BASELINE_RELEASE = 55
HISTORICAL_RELEASES = (46, 48, 49, 50, 51, 52, 53, 54)
DEV_DEALS = 1000
DEV_ROLE_MEAN = -0.02


def release_dev_bar(deals, roles):
    """Apply the point-estimate bar for one completed historical arm."""
    qualifying = None
    if deals == DEV_DEALS:
        qualifying = [role for role, summary in roles.items() if summary["mean"] >= DEV_ROLE_MEAN]
    return dict(required_deals=DEV_DEALS, minimum_role_mean=DEV_ROLE_MEAN, qualifying_roles=qualifying)


def reservation(name, registry):
    registry = seeds.load(registry)
    entry = seeds.find(registry, name)
    if (entry is None or entry["purpose"] != "screen" or type(entry["seed0"]) is not int
            or type(entry["clusters"]) is not int or entry["seed0"] < 0):
        raise ValueError("expected an exact registered screen window")
    conflicts = seeds.overlaps(registry, entry["seed0"], entry["clusters"], purposes=("trajectory",))
    if conflicts:
        raise ValueError("replacement window overlaps a registered training trajectory")
    return entry["seed0"], entry["clusters"]


def load_manifest(release):
    path = releases.manifest_path(release)
    raw = path.read_bytes()
    manifest = json.loads(raw)
    releases.validate(manifest)
    if manifest["release"] != release:
        raise ValueError("release manifest belongs to another release")
    return manifest, sha256(raw).hexdigest()


def load_policy(release):
    manifest, digest = load_manifest(release)
    env = manifest["env"]
    return dict(
        release=release, bot_name=manifest["bot_name"], manifest_sha256=digest,
        play_worlds=int(env["SHENGJI_PV_WORLDS"]),
        declare_worlds=int(env.get("SHENGJI_PV_VALUE_DECLARE_WORLDS", screen_duel.readout.DECLARE_WORLDS)),
        models={stage: manifest["packages"][manifest["stages"][stage]["value"]]["sha256"][:8]
                for stage in ("declare", "bury")},
    )


def _validate_receipt(where, stage, report, policy):
    receipt = report.get("receipt")
    if (not screen_duel.readout._timing(report.get("seconds"))
            or "fallback_reason" not in report or report["fallback_reason"] is not None
            or not isinstance(receipt, dict) or "fault" in receipt
            or receipt.get("stage") != stage or receipt.get("model") != policy["models"][stage]
            or "fallback" not in receipt or receipt["fallback"] is not None
            or "value" not in receipt or receipt["value"] is not None
            or type(receipt.get("expected_rows")) is not int or receipt["expected_rows"] <= 0):
        raise ValueError(f"{where}: missing or invalid {stage} completion receipt")


def _validate_execution(mirror, where, policies):
    common = screen_duel.readout
    checks = common._declare_accounting(where, mirror)
    if checks:
        raise ValueError("; ".join(checks))
    declare_worlds = {side: policy["declare_worlds"] for side, policy in policies.items()}
    if mirror.get("declare_worlds") != declare_worlds:
        raise ValueError(f"{where}: configured declare worlds differ from the release manifests")

    records = []
    for declare in mirror["declares"]:
        side = "ex" if declare["seat"] % 2 == mirror["ex_team"] else "def"
        if declare.get("side") != side or declare.get("evaluated") is not True:
            raise ValueError(f"{where}: declaration side or completion differs")
        _validate_receipt(where, "declare", declare, policies[side])
        if declare["receipt"]["expected_rows"] % declare_worlds[side]:
            raise ValueError(f"{where}: declare receipt does not cover complete worlds")
        records.append(dict(declare, arm=side))
    _validate_receipt(where, "bury", mirror["bury"], policies[mirror["bury"]["side"]])

    wall, cap = mirror.get("play_wall"), mirror.get("play_cap")
    if not common._timing(wall) or not common._timing(cap) or wall > cap:
        raise ValueError(f"{where}: malformed play wall or cap")
    plays = []
    for side, status, worlds, belief, seconds in mirror["plays"]:
        if status != "search" or type(belief) is not int or belief != 0 or not common._timing(seconds):
            raise ValueError(f"{where}: incomplete play or play/belief fallback on side {side}")
        plays.append((side, status, worlds))
    result = common.va.combine([
        common.va.worlds_delivered(plays, {side: policy["play_worlds"] for side, policy in policies.items()}),
        common.va.completion_shape(records, expected_worlds_by_arm=declare_worlds),
    ])
    if result["verdict"] != common.va.VALID:
        raise ValueError(f"{where}: {result['reasons']}")


def policy_identity(release, manifest_sha256):
    return dict(release=release, manifest_sha256=manifest_sha256)


def _validate_pair(slot, seed, seed0, policies, arm):
    identities = {side: policy_identity(policy["release"], policy["manifest_sha256"])
                  for side, policy in policies.items()}
    names = {side: policy["bot_name"] for side, policy in policies.items()}
    if (not isinstance(slot, dict)
            or (slot.get("schema"), slot.get("kind"), slot.get("status"), slot.get("arm"))
            != (TAPE_SCHEMA, TAPE_KIND, "complete", arm)
            or slot.get("policies") != identities
            or type(slot.get("seed")) is not int or slot["seed"] != seed
            or type(slot.get("seed0")) is not int or slot["seed0"] != seed0
            or slot.get("names") != {"defender": names["def"], "ex": names["ex"]}):
        raise ValueError(f"seed {seed}: incompatible release, names, arm, seed or incomplete S198 slot")
    return validate_mirrors(seed, seed0, slot.get("mirrors"), policies)


def validate_mirrors(seed, seed0, mirrors, policies):
    """Validate the rank-mixed two-seat producer's exact mirrors before scoring."""
    names = {side: policy["bot_name"] for side, policy in policies.items()}
    if not isinstance(mirrors, list) or len(mirrors) != 2:
        raise ValueError(f"seed {seed}: expected two ordered mirrors")
    deal_keys = [mirror.get("deal_key") if isinstance(mirror, dict) else None for mirror in mirrors]
    if any(not isinstance(key, str) or not re.fullmatch(r"deck:[0-9a-f]{64}", key) for key in deal_keys):
        raise ValueError(f"seed {seed}: missing or malformed deal identity")
    if deal_keys[0] != deal_keys[1]:
        raise ValueError(f"seed {seed}: deal identity differs between mirrors")
    kind, rank, fixed = screen_duel.duel.round_plan(seed - seed0)
    for index, mirror in enumerate(mirrors):
        where = f"seed {seed} mirror {index}"
        if (not isinstance(mirror, dict)
                or any(type(mirror.get(k)) is not int or mirror[k] != index for k in ("mirror", "ex_team"))
                or mirror.get("names") != names
                or (mirror.get("round_kind"), mirror.get("trump_rank")) != (kind, rank)
                or "planned_banker" not in mirror or type(mirror["planned_banker"]) is not type(fixed)
                or mirror["planned_banker"] != fixed or (fixed is not None and mirror.get("banker") != fixed)):
            raise ValueError(f"{where}: mirror, sides or banker differ from the reserved round plan")
        bury = mirror.get("bury")
        if (not isinstance(bury, dict) or type(bury.get("seat")) is not int
                or bury["seat"] != mirror.get("banker")
                or bury.get("side") != ("ex" if bury["seat"] % 2 == index else "def")):
            raise ValueError(f"{where}: bury role differs from the banker's")
        if "declaration" not in mirror:
            raise ValueError(f"{where}: missing committed declaration")
        screen_duel._validate_score(mirror, where)
        _validate_execution(mirror, where, policies)
    validity = screen_duel.readout.va.outcome_consistency(mirrors, require=screen_duel.readout.ROW_FIELDS)
    if validity["verdict"] != screen_duel.readout.va.VALID:
        raise ValueError(f"seed {seed}: inconsistent role or score: {validity['reasons']}")
    return mirrors


def analyze(historical, baseline, *, seed0, deals, historical_policy, baseline_policy, historical_arm, baseline_arm):
    """Compute replacement minus R55 control signed engine levels per role.

    The tape producer randomizes by the common deal seed and fixed schedule.
    First-round banker selection can depend on the treatment, so its realized
    roles are outside the fixed-banker comparison.
    """
    if type(deals) is not int or deals <= 0 or type(seed0) is not int or seed0 < 0:
        raise ValueError("invalid seed reservation")
    if historical_policy["bot_name"] == baseline_policy["bot_name"]:
        raise ValueError("expected a distinct historical policy and R55 control")
    roles = {"banker": [], "attacker": []}
    first = first_banker_switches = total = 0
    for offset, (replacement, control) in enumerate(zip(historical, baseline, strict=True)):
        if offset >= deals:
            raise ValueError("unexpected seed beyond the reservation")
        seed = seed0 + offset
        matched = _validate_pair(replacement, seed, seed0, {"ex": historical_policy, "def": baseline_policy}, historical_arm)
        same_deal = _validate_pair(control, seed, seed0, {"ex": baseline_policy, "def": baseline_policy}, baseline_arm)
        if matched[0]["deal_key"] != same_deal[0]["deal_key"]:
            raise ValueError(f"seed {seed}: deal identity differs between tapes")
        for index, (trial, reference) in enumerate(zip(matched, same_deal, strict=True)):
            if trial["play_cap"] != reference["play_cap"]:
                raise ValueError(f"seed {seed} mirror {index}: play caps differ between tapes")
        total += 1
        if screen_duel.duel.round_plan(offset)[0] == "first":
            first += 1
            first_banker_switches += sum(x["banker"] != y["banker"]
                                         for x, y in zip(matched, same_deal, strict=True))
            continue
        for x, y in zip(matched, same_deal, strict=True):
            if x["ex_role"] != y["ex_role"]:
                raise ValueError(f"seed {seed}: fixed banker roles do not match")
            roles[x["ex_role"]].append(x["ex_levels"] - y["ex_levels"])
    if total != deals:
        raise ValueError(f"incomplete reservation: {total} of {deals} paired slots")
    if not roles["banker"] or len(roles["banker"]) != len(roles["attacker"]):
        raise ValueError("expected one comparison per fixed role and deal")
    summaries = {role: screen_duel.readout.boot(values) for role, values in roles.items()}
    return dict(schema=SCHEMA, seed0=seed0, deals=deals, fixed_banker_deals=deals - first,
                first_round_deals_excluded=first, first_round_mirrors_with_banker_change=first_banker_switches,
                level_contrast="historical side minus same mirrored R55 side",
                roles=summaries, release_dev_bar=release_dev_bar(deals, summaries))


def _pinned_slots(path, digest):
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("expected a lowercase duel tape SHA-256")
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"duel tape SHA-256 differs: {path}")
        stream.seek(0)
        for line in stream:
            yield json.loads(line)
        after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError(f"duel tape changed during read: {path}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--historical-release", type=int, choices=HISTORICAL_RELEASES, required=True)
    parser.add_argument("--historical-tape", type=Path, required=True)
    parser.add_argument("--historical-sha256", required=True)
    parser.add_argument("--historical-arm", required=True)
    parser.add_argument("--baseline-tape", type=Path, required=True)
    parser.add_argument("--baseline-sha256", required=True)
    parser.add_argument("--baseline-arm", required=True)
    parser.add_argument("--window", required=True, help="shared registered screen window name")
    parser.add_argument("--registry", type=Path, default=seeds.DEFAULT_REGISTRY)
    args = parser.parse_args(argv)
    if args.historical_sha256 == args.baseline_sha256:
        parser.error("the two tapes must be independent artifacts")
    seed0, deals = reservation(args.window, args.registry)
    historical = load_policy(args.historical_release)
    baseline = load_policy(BASELINE_RELEASE)
    result = analyze(_pinned_slots(args.historical_tape, args.historical_sha256),
                     _pinned_slots(args.baseline_tape, args.baseline_sha256),
                     seed0=seed0, deals=deals, historical_policy=historical,
                     baseline_policy=baseline, historical_arm=args.historical_arm,
                     baseline_arm=args.baseline_arm)
    report = dict(result, window=args.window, historical_policy=historical, baseline_policy=baseline,
                  historical_sha256=args.historical_sha256, baseline_sha256=args.baseline_sha256)
    print(json.dumps(report, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
