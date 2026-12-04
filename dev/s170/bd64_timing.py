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
from shengji import releases
from shengji.eval import served_config

ARMS = ("R55", "BD")
KIND = "bd64-timing"
RT5_ARM = "A-ubv"
RT5_KIND = "rt5-paced-timing"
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


def rt5_envs(directories, pair):
    manifest = releases.load(55)
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, directory))
    if paths.keys() != manifest["packages"].keys():
        raise ValueError("timing requires every served R55 package")
    keys = {f"SHENGJI_PV_{model}_{field}" for model in ("UNIFIED", "BELIEF") for field in ("CKPT", "SHA256")}
    if not isinstance(pair, dict) or pair.keys() != keys:
        raise ValueError("expected exactly the RT5 unified and belief package pins")
    for model in ("UNIFIED", "BELIEF"):
        pin = pair[f"SHENGJI_PV_{model}_SHA256"]
        path = Path(pair[f"SHENGJI_PV_{model}_CKPT"])
        if not path.is_absolute() or path.is_symlink() or not re.fullmatch(r"[0-9a-f]{64}", pin):
            raise ValueError("expected a local pinned RT5 package")
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != pin:
                raise ValueError("RT5 package digest differs")
    baseline = releases.local_env(manifest, paths)
    challenger = served_config.apply_overrides(dict(baseline, **pair), ("ubv",))
    challenger["SHENGJI_BOT"] = served_config.registry_name(challenger)
    return baseline, challenger


def _span(seed0, deals, start, count):
    end = deals if count is None else start + count
    if seed0 < 0 or not 0 <= start < end <= deals:
        raise ValueError("expected a nonempty timing shard inside the reserved deals")
    return range(start, end)


def collect(seed0, deals, baseline, bd, hold, *, human_turn_seconds=0, rt5=False, start=0, count=None):
    span = _span(seed0, deals, start, count)
    _validate_cadence(human_turn_seconds)
    labels = ("R55", RT5_ARM) if rt5 else ARMS
    kind = RT5_KIND if rt5 else KIND
    candidates = dict(zip(labels, (baseline, bd), strict=True))
    for index in span:
        seed = seed0 + index
        order = labels if index % 2 == 0 else labels[::-1]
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
            row = dict(seed=seed, arm=arm, kind=kind, status="complete",
                       names=dict(ex=side.name, defender=baseline.name), mirrors=mirrors)
            if human_turn_seconds:
                row["pacing"] = dict(seat=index % 4, human_turn_seconds=human_turn_seconds)
            yield row


def summarize(records, seed0, deals, *, human_turn_seconds=0, rt5_env=None, start=0, count=None):
    span = _span(seed0, deals, start, count)
    _validate_cadence(human_turn_seconds)
    candidate = RT5_ARM if rt5_env else "BD"
    labels = ("R55", candidate)
    kind = RT5_KIND if rt5_env else KIND
    slots = {arm: {} for arm in labels}
    for index, row in enumerate(records):
        deal_index, arm_index = divmod(index, 2)
        deal_index += span.start
        order = labels if deal_index % 2 == 0 else labels[::-1]
        seed, arm = seed0 + deal_index, order[arm_index]
        if deal_index >= span.stop or (row.get("seed"), row.get("arm")) != (seed, arm):
            raise ValueError("timing tape differs from its reserved alternating schedule")
        pacing = dict(seat=deal_index % 4, human_turn_seconds=human_turn_seconds) if human_turn_seconds else None
        if row.get("pacing") != pacing:
            raise ValueError("timing tape differs from its reviewed cadence")
        slots[arm][seed] = row
    if rt5_env:
        baseline, challenger = rt5_env
        pair = dict(ex=challenger["SHENGJI_BOT"], **{"def": baseline["SHENGJI_BOT"]})
        site_options = dict(sites=("bury",), unified_model=challenger["SHENGJI_PV_UNIFIED_SHA256"][:8])
    else:
        pair = arms.expected_names("BD")
        site_options = dict(sites=arms.enabled_sites("BD"))
    names = {"R55": dict.fromkeys(readout.SIDES, pair["def"]), candidate: pair}
    for arm in labels:
        options = site_options if arm == candidate else dict(sites=())
        verdict, _ = readout.validate_mirrors(
            slots[arm], arm=arm, kind=kind, seed0=seed0 + span.start, deals=len(span),
            names=names[arm], suffix=None, play_cap=PLAY_CAP_SECONDS, **options,
        )
        if verdict["verdict"] != "VALID":
            raise ValueError(f"{arm} timing evidence invalid: {verdict['reasons']}")
    for index in span:
        rows = [m for arm in labels for m in slots[arm][seed0 + index]["mirrors"]]
        keys = {m.get("deal_key") for m in rows}
        if len(keys) != 1 or not isinstance(key := next(iter(keys)), str) or not re.fullmatch(
            r"deck:[0-9a-f]{64}", key
        ):
            raise ValueError(f"timing arms and mirrors have different deck evidence at index {index}")
        plan = duel.round_plan(index)
        if any((m.get("round_kind"), m.get("trump_rank"), m.get("planned_banker")) != plan for m in rows):
            raise ValueError(f"timing round differs from its paired plan at index {index}")
    report = {}
    for arm in labels:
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
    result = dict(
        deals=len(span), human_turn_seconds=human_turn_seconds, p99_limit_seconds=P99_LIMIT_SECONDS, timing=report,
        play_p90_delta_seconds=report[candidate]["play"]["p90"] - report["R55"]["play"]["p90"],
        play_p99_within_limit={arm: report[arm]["play"]["p99"] <= P99_LIMIT_SECONDS for arm in labels},
    )
    if len(span) != deals:
        result["shard"] = dict(start_index=span.start, reservation_seed0=seed0, reservation_deals=deals)
    if rt5_env:
        result["candidate_bury_within_budget"] = report[candidate]["bury"]["p99"] <= 3.0
    else:
        result["bd_declare_bury_within_limit"] = all(
            report[candidate][site]["p99"] <= P99_LIMIT_SECONDS for site in ("declare", "bury"))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("collect", "read"):
        sub = commands.add_parser(command)
        sub.add_argument("--seed0", type=int, required=True)
        sub.add_argument("--deals", type=int, required=True, help="Deal count in the full reservation.")
        sub.add_argument("--start-index", type=int, default=0, help="First deal index in the full reservation.")
        sub.add_argument("--count", type=int, help="Deal count in this shard, defaults to the rest of the reservation.")
        sub.add_argument("--tape", type=Path, required=True)
        sub.add_argument("--hold", type=Path, required=True)
        sub.add_argument("--human-turn-seconds", type=float, default=0,
                         help="Delay before each play by one rotating seat, symmetrically across arms.")
        sub.add_argument("--rt5-bury-pair", type=Path)
        sub.add_argument("--inputs", type=Path, action="append", required=command == "collect")
        if command == "read":
            sub.add_argument("--tape-sha256", required=True)
    args = parser.parse_args(argv)
    _span(args.seed0, args.deals, args.start_index, args.count)
    if args.hold.exists() or args.hold.is_symlink():
        parser.error("timing HOLD")
    if args.rt5_bury_pair and (not args.inputs or args.human_turn_seconds <= 0):
        parser.error("RT5 timing requires staged inputs and a positive human pace")
    rt5 = rt5_envs(args.inputs, json.loads(args.rt5_bury_pair.read_text())) if args.rt5_bury_pair else None
    if args.command == "read":
        with args.tape.open("rb") as source:
            if file_digest(source, "sha256").hexdigest() != args.tape_sha256:
                raise ValueError("timing tape differs from its reviewed digest")
            source.seek(0)
            result = summarize((json.loads(line) for line in source), args.seed0, args.deals,
                               human_turn_seconds=args.human_turn_seconds, rt5_env=rt5,
                               start=args.start_index, count=args.count)
        print(json.dumps(result, allow_nan=False))
        return 0
    if rt5:
        baseline, bd = rt5
    else:
        baseline, bd, _ = arms.side_envs("BD", args.inputs)
    with args.tape.open("x") as output:
        for row in collect(args.seed0, args.deals, duel.Side(baseline), duel.Side(bd), args.hold,
                           human_turn_seconds=args.human_turn_seconds, rt5=rt5 is not None,
                           start=args.start_index, count=args.count):
            print(json.dumps(row, allow_nan=False), file=output, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
