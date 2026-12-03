"""Compare served R55 and BD on matched, alternating blocks of complete rounds."""

import argparse
from hashlib import file_digest
import json
import math
from pathlib import Path
import re
import time

import arms
import duel
import readout

ARMS = ("R55", "BD")
KIND = "bd64-timing"
P99_LIMIT_SECONDS = 0.6
PLAY_CAP_SECONDS = 300


def _validate_cadence(seconds):
    if not math.isfinite(seconds) or not 0 <= seconds < PLAY_CAP_SECONDS:
        raise ValueError("human turn delay must be finite and below the play cap")


def _pace_human_turn(hold, human_seat, seconds, seat):
    remaining = seconds if seat == human_seat else 0
    while True:
        if hold.exists() or hold.is_symlink():
            raise ValueError("timing HOLD before play")
        if remaining <= 0:
            return
        step = min(remaining, 1)
        time.sleep(step)
        remaining -= step


def collect(seed0, deals, baseline, bd, hold, *, human_turn_seconds=0):
    if seed0 < 0 or deals < 1:
        raise ValueError("expected a nonnegative seed and positive deal count")
    _validate_cadence(human_turn_seconds)
    candidates = {"R55": baseline, "BD": bd}
    for index in range(deals):
        seed = seed0 + index
        order = ARMS if index % 2 == 0 else ARMS[::-1]
        for arm in order:
            if hold.exists() or hold.is_symlink():
                raise ValueError("timing HOLD before next arm")
            side = candidates[arm]
            def before_play(seat):
                _pace_human_turn(hold, index % 4, human_turn_seconds, seat)

            mirrors = duel.play_deal(
                seed, seed0, baseline, side, PLAY_CAP_SECONDS,
                record_deal=True, before_play=before_play if human_turn_seconds else None,
            )
            row = dict(seed=seed, arm=arm, kind=KIND, status="complete",
                       names=dict(ex=side.name, defender=baseline.name), mirrors=mirrors)
            if human_turn_seconds:
                row["pacing"] = dict(seat=index % 4, human_turn_seconds=human_turn_seconds)
            yield row


def summarize(records, seed0, deals, *, human_turn_seconds=0):
    if seed0 < 0 or deals < 1:
        raise ValueError("expected a nonnegative seed and positive deal count")
    _validate_cadence(human_turn_seconds)
    slots = {arm: {} for arm in ARMS}
    for index, row in enumerate(records):
        deal_index, arm_index = divmod(index, 2)
        order = ARMS if deal_index % 2 == 0 else ARMS[::-1]
        seed, arm = seed0 + deal_index, order[arm_index]
        if deal_index >= deals or (row.get("seed"), row.get("arm")) != (seed, arm):
            raise ValueError("timing tape differs from its reserved alternating schedule")
        pacing = dict(seat=deal_index % 4, human_turn_seconds=human_turn_seconds) if human_turn_seconds else None
        if row.get("pacing") != pacing:
            raise ValueError("timing tape differs from its reviewed cadence")
        slots[arm][seed] = row
    bd_names = arms.expected_names("BD")
    names = {"R55": dict.fromkeys(readout.SIDES, bd_names["def"]), "BD": bd_names}
    for arm in ARMS:
        sites = arms.enabled_sites("BD") if arm == "BD" else frozenset()
        verdict, _ = readout.validate_mirrors(
            slots[arm], arm=arm, kind=KIND, seed0=seed0, deals=deals,
            names=names[arm], sites=sites, suffix=None, play_cap=PLAY_CAP_SECONDS,
        )
        if verdict["verdict"] != "VALID":
            raise ValueError(f"{arm} timing evidence invalid: {verdict['reasons']}")
    for index in range(deals):
        rows = [m for arm in ARMS for m in slots[arm][seed0 + index]["mirrors"]]
        keys = {m.get("deal_key") for m in rows}
        if len(keys) != 1 or not isinstance(key := next(iter(keys)), str) or not re.fullmatch(
            r"deck:[0-9a-f]{64}", key
        ):
            raise ValueError(f"timing arms and mirrors have different deck evidence at index {index}")
        plan = duel.round_plan(index)
        if any((m.get("round_kind"), m.get("trump_rank"), m.get("planned_banker")) != plan for m in rows):
            raise ValueError(f"timing round differs from its paired plan at index {index}")
    report = {}
    for arm in ARMS:
        samples = dict(declare=[], bury=[], play=[])
        for row in slots[arm].values():
            for mirror in row["mirrors"]:
                samples["declare"].extend(d["seconds"] for d in mirror["declares"] if d["side"] == "ex")
                if mirror["bury"]["side"] == "ex":
                    samples["bury"].append(mirror["bury"]["seconds"])
                samples["play"].extend(p[4] for p in mirror["plays"] if p[0] == "ex")
        for site, values in samples.items():
            if not values or any(not readout._timing(value) for value in values):
                raise ValueError(f"{arm} lacks valid {site} timings")
        report[arm] = {site: readout.latency(values) for site, values in samples.items()}
    return dict(
        deals=deals, human_turn_seconds=human_turn_seconds, p99_limit_seconds=P99_LIMIT_SECONDS, timing=report,
        play_p90_delta_seconds=report["BD"]["play"]["p90"] - report["R55"]["play"]["p90"],
        play_p99_within_limit={arm: report[arm]["play"]["p99"] <= P99_LIMIT_SECONDS for arm in ARMS},
        bd_declare_bury_within_limit=all(
            report["BD"][site]["p99"] <= P99_LIMIT_SECONDS for site in ("declare", "bury")
        ),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("collect", "read"):
        sub = commands.add_parser(command)
        sub.add_argument("--seed0", type=int, required=True)
        sub.add_argument("--deals", type=int, required=True)
        sub.add_argument("--tape", type=Path, required=True)
        sub.add_argument("--hold", type=Path, required=True)
        sub.add_argument("--human-turn-seconds", type=float, default=0,
                         help="Delay before each play by one rotating seat, symmetrically across arms.")
        if command == "collect":
            sub.add_argument("--inputs", type=Path, action="append", required=True)
        else:
            sub.add_argument("--tape-sha256", required=True)
    args = parser.parse_args(argv)
    if args.hold.exists() or args.hold.is_symlink():
        parser.error("timing HOLD")
    if args.command == "read":
        with args.tape.open("rb") as source:
            if file_digest(source, "sha256").hexdigest() != args.tape_sha256:
                raise ValueError("timing tape differs from its reviewed digest")
            source.seek(0)
            result = summarize((json.loads(line) for line in source), args.seed0, args.deals,
                               human_turn_seconds=args.human_turn_seconds)
        print(json.dumps(result, allow_nan=False))
        return 0
    baseline, bd, _ = arms.side_envs("BD", args.inputs)
    with args.tape.open("x") as output:
        for row in collect(args.seed0, args.deals, duel.Side(baseline), duel.Side(bd), args.hold,
                           human_turn_seconds=args.human_turn_seconds):
            print(json.dumps(row, allow_nan=False), file=output, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
