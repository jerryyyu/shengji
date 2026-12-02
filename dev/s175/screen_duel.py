"""Play both mirrors of caller-supplied deals with an eligible RT5 arm and served R55."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "server/scripts"), str(ROOT / "dev/s170")]

import duel
import readout
from arms import PLAY_CAP_SECONDS
from shengji import releases
from shengji.engine import fast, rules_profile
from shengji.engine.cards import make_deck, total_points
from shengji.engine.round import HAND_SIZE, KITTY_MULTIPLIER, KITTY_SIZE
from shengji.eval import served_config

if __package__:
    from .screen_export import verified_duel_env
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from screen_export import verified_duel_env


SCHEMA = "s175-paired-deal-v2"
KIND = "screen"
SCREEN_DEALS = 3_920
DECK_COUNTS = Counter(make_deck())
PAIR_KEYS = {f"SHENGJI_PV_{model}_{field}" for model in ("UNIFIED", "BELIEF") for field in ("CKPT", "SHA256")}


def side_envs(directories, package_env):
    manifest = releases.load(55)
    if set(package_env) != PAIR_KEYS:
        raise ValueError("the challenger must supply exactly one unified and belief package pair")
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, Path(directory).resolve()))
    if set(paths) != set(manifest["packages"]):
        raise ValueError(f"missing release 55 packages: {sorted(set(manifest['packages']) - set(paths))}")
    control = releases.local_env(manifest, paths)
    challenger = dict(control, **package_env)
    name = served_config.registry_name(challenger)
    if name == control["SHENGJI_BOT"]:
        raise ValueError("the challenger and release 55 registered the same policy name")
    challenger["SHENGJI_BOT"] = name
    return control, challenger


def _validate_kitty(mirror, buried, last_trick_size, where):
    if (not isinstance(buried, list) or len(buried) != KITTY_SIZE
            or any(not isinstance(card, str) for card in buried)
            or not Counter(buried) <= DECK_COUNTS):
        raise ValueError(f"{where}: invalid buried cards")
    points = total_points(buried)
    if type(mirror.get("kitty_points")) is not int or mirror["kitty_points"] != points:
        raise ValueError(f"{where}: kitty points disagree with buried cards")
    banker, winner = mirror.get("banker"), mirror.get("last_trick_winner")
    if any(type(seat) is not int or not 0 <= seat < 4 for seat in (banker, winner)):
        raise ValueError(f"{where}: invalid banker or last-trick winner")
    bonus = points * KITTY_MULTIPLIER * last_trick_size if winner % 2 != banker % 2 else 0
    if type(mirror.get("kitty_bonus")) is not int or mirror["kitty_bonus"] != bonus:
        raise ValueError(f"{where}: kitty bonus disagrees with the final trick")


def validate_slots(slots, *, arm, seed0, deals, package_dirs, package_env):
    """Check both sides against R55 and the matched export before returning outcome rows."""
    if arm not in ("A", "B"):
        raise ValueError(f"unknown matched fit arm {arm!r}")
    if type(seed0) is not int or seed0 < 0 or type(deals) is not int or not 1 <= deals <= SCREEN_DEALS:
        raise ValueError("invalid S175 screen seed reservation")
    if not isinstance(slots, dict):
        raise ValueError("S175 slots must be keyed by deal seed")
    control, challenger = side_envs(package_dirs, package_env)
    for seed, slot in slots.items():
        if (type(seed) is not int or not isinstance(slot, dict) or slot.get("schema") != SCHEMA
                or type(slot.get("seed")) is not int
                or type(slot.get("seed0")) is not int or slot["seed0"] != seed0):
            raise ValueError("wrong S175 slot identity")
        if slot.get("status") != "complete":
            continue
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
            plays, bury, declares = mirror.get("plays"), mirror.get("bury"), mirror.get("declares")
            if (not isinstance(plays, list) or not plays or len(plays) % 4
                    or any(not isinstance(play, list) or len(play) != 5 for play in plays)):
                raise ValueError(f"seed {seed}: malformed or incomplete play records")
            sizes = mirror.get("committed_trick_sizes")
            if (not isinstance(sizes, list) or any(type(size) is not int or size <= 0 for size in sizes)
                    or sum(sizes) != HAND_SIZE or len(plays) != 4 * len(sizes)):
                raise ValueError(f"seed {seed}: play coverage differs from the completed hand")
            teams = [play[0] for play in plays]
            for start in range(0, len(teams), 4):
                first, second, third, fourth = teams[start:start + 4]
                if first != third or second != fourth or first == second:
                    raise ValueError(f"seed {seed}: play sides do not alternate within a trick")
            if (not isinstance(bury, dict) or "fallback_reason" not in bury
                    or not isinstance(declares, list)
                    or any(not isinstance(d, dict) or "fallback_reason" not in d for d in declares)):
                raise ValueError(f"seed {seed}: missing bury or declaration completion evidence")
            if any(d["fallback_reason"] is not None for d in declares):
                raise ValueError(f"seed {seed}: declaration fallback")
            _validate_kitty(mirror, bury.get("buried"), sizes[-1], f"seed {seed} mirror {mirror['mirror']}")
    return readout.validate_mirrors(
        slots, arm=arm, kind=KIND, seed0=seed0, deals=deals,
        names={"def": control["SHENGJI_BOT"], "ex": challenger["SHENGJI_BOT"]}, sites=(), suffix=None,
        play_cap=PLAY_CAP_SECONDS,
    )


def analyze(slots, *, arm, seed0, deals, package_dirs, package_env, rehearsal):
    """Score one reservation after validity checks. The caller authenticates
    the slot bytes against seals, including the full recorded set of tricks."""
    if type(rehearsal) is not bool:
        raise ValueError("rehearsal must be a boolean")
    if rehearsal and deals == SCREEN_DEALS:
        raise ValueError("a full screen cannot be scored as a rehearsal")
    if not rehearsal and deals != SCREEN_DEALS:
        raise ValueError(f"the S175 screen requires all {SCREEN_DEALS} reserved deals")
    validity, rows = validate_slots(slots, arm=arm, seed0=seed0, deals=deals,
                                    package_dirs=package_dirs, package_env=package_env)
    result = dict(schema="s175-screen-result-v1", arm=arm, seed0=seed0, deals=deals,
                  rehearsal=rehearsal, validity=validity)
    if rows is None:
        return dict(result, verdict=validity["verdict"])

    pairs = [slot["mirrors"] for _, slot in sorted(slots.items())]
    levels = readout.boot([(m0["ex_levels"] + m1["ex_levels"]) / 2 for m0, m1 in pairs])
    points = readout.boot([
        (m0["ex_attacker_points_signed"] + m1["ex_attacker_points_signed"]) / 2 for m0, m1 in pairs
    ])
    outcome = dict(levels=levels, points=points)
    result["names"] = slots[seed0]["names"]
    if rehearsal:
        return dict(result, verdict="REHEARSAL_VALID", outcome=outcome)
    passed = levels["mean"] >= readout.SCREEN_BAR_MEAN and levels["lb80"] > readout.SCREEN_BAR_LB80
    return dict(result, verdict="PASS" if passed else "FAIL", outcome=outcome,
                bar=dict(mean=readout.SCREEN_BAR_MEAN, lb80=readout.SCREEN_BAR_LB80))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-root", required=True, type=Path)
    parser.add_argument("--arm", required=True, choices=("A", "B"))
    parser.add_argument("--r55-inputs-sha256", required=True)
    parser.add_argument("--fit-settings-sha256", required=True)
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--baseline-sha256", required=True)
    parser.add_argument("--package-dir", action="append", type=Path, required=True,
                        help="directory with R55 packages by their manifest basenames, repeatable")
    parser.add_argument("--seed0", required=True, type=int, help="first deal seed in the caller's reservation")
    parser.add_argument("--start-seed", type=int, help="first seed in this batch, defaults to --seed0")
    parser.add_argument("--deals", required=True, type=int, help="number of contiguous deal seeds in this batch")
    args = parser.parse_args(argv)
    start = args.seed0 if args.start_seed is None else args.start_seed
    if not 0 <= args.seed0 <= start or args.deals < 1 or start + args.deals > args.seed0 + SCREEN_DEALS:
        parser.error("the batch must be nonempty and fit inside the screen reservation at nonnegative --seed0")

    # A profile installed at package import can outlive the environment setting.
    if rules_profile.active() != rules_profile.DEFAULT or rules_profile.requested() != rules_profile.DEFAULT:
        parser.error("RT5 screen requires the default R55 rules")
    package_env = verified_duel_env(args.out_root, args.arm, args.r55_inputs_sha256,
                                    args.fit_settings_sha256, args.init_sha256, args.baseline_sha256)
    defender, challenger = side_envs(args.package_dir, package_env)
    if not fast.is_active():
        raise ValueError("the paired producer requires the compiled R55 engine (SHENGJI_FAST=1)")
    control, candidate = duel.Side(defender), duel.Side(challenger)
    faulted = False
    names = dict(defender=control.name, ex=candidate.name)
    for seed in range(start, start + args.deals):
        slot = dict(schema=SCHEMA, arm=args.arm, kind=KIND, seed=seed, seed0=args.seed0)
        try:
            mirrors = duel.play_deal(seed, args.seed0, control, candidate, PLAY_CAP_SECONDS, record_trick_sizes=True)
            encoded = json.dumps(dict(slot, status="complete", names=names, mirrors=mirrors), allow_nan=False)
        except Exception as exc:
            faulted = True
            encoded = json.dumps(dict(slot, status="fault", error=type(exc).__name__, detail=str(exc)[:500]))
        print(encoded, flush=True)
    return int(faulted)


if __name__ == "__main__":
    raise SystemExit(main())
