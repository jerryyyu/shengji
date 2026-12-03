"""Score-free S206 profile of repeated declaration decisions."""
import argparse
from collections import Counter
import json
from pathlib import Path

import arms
import duel
import readout
import site_evidence
from shengji import seeds
from shengji.engine import fast, rules_profile
from shengji.train.seed_clearance import key_for_seed


def capture(seed0, deals, baseline, bd):
    for seed in range(seed0, seed0 + deals):
        mirrors = [duel.play_mirror(seed, seed0, mirror, baseline, bd, declaration_only=True,
                                    declare_profile=True, record_deal=True) for mirror in (0, 1)]
        expected = key_for_seed(seed)
        if any(mirror["deal_key"] != expected for mirror in mirrors):
            raise ValueError(f"seed {seed}: wrong deck in declaration profile")
        yield mirrors


def summarize(pairs):
    counts = {side: Counter() for side in readout.SIDES}
    durations = {side: [] for side in readout.SIDES}
    all_durations = {side: [] for side in readout.SIDES}
    deals = 0
    for mirrors in pairs:
        if (len(mirrors) != 2 or [m["ex_team"] for m in mirrors] != [0, 1]
                or not mirrors[0]["deal_key"] or mirrors[0]["deal_key"] != mirrors[1]["deal_key"]):
            raise ValueError("expected two ordered mirrors of the same deal")
        deals += 1
        for mirror in mirrors:
            reasons = readout._declare_accounting(f"deal {deals}", mirror)
            if reasons:
                raise ValueError(reasons[0])
            admits = {row["call"]: row for row in mirror["declares"]}
            previous = {}
            last_public = 0
            for call, detail in zip(mirror["declare_calls"], mirror["declare_details"], strict=True):
                i, seat, final, admitted = call
                side = "ex" if seat % 2 == mirror["ex_team"] else "def"
                options, public, choice = (detail[key] for key in ("options", "public_declares", "choice"))
                if ((detail["call"], detail["seat"], detail["final"], detail["side"]) != (i, seat, final, side)
                        or not readout._timing(detail["seconds"]) or type(public) is not int
                        or public != last_public or not isinstance(options, list)
                        or (choice is not None and choice not in options)):
                    raise ValueError(f"bad declaration detail at call {i}")
                last_public = public + int(choice is not None)
                counts[side]["calls"] += 1
                all_durations[side].append(detail["seconds"])
                if admitted:
                    counts[side]["model_calls"] += 1
                    durations[side].append(detail["seconds"])
                    record = admits[i]
                    if (record["evaluated"] is not True or record["fallback_reason"] is not None
                            or record["worlds"] != 64 or record["completed"] != 64):
                        raise ValueError(f"call {i}: incomplete declaration")
                    site_evidence.validate(record["receipt"], "declare", side == "ex")
                prior = previous.get(seat)
                if admitted and not final and prior is not None:
                    counts[side]["consecutive_model_calls"] += 1
                    prior_options, prior_public, prior_choice = prior
                    if (options, public) == (prior_options, prior_public):
                        counts[side]["same_options_no_declaration"] += 1
                        counts[side]["verdict_changes"] += int(choice != prior_choice)
                previous[seat] = (options, public, choice) if admitted and not final else None
    if not deals:
        raise ValueError("empty declaration profile")
    return dict(deals=deals, sides={
        side: dict(calls=c["calls"], model_calls=c["model_calls"],
                   model_calls_per_deal=c["model_calls"] / deals,
                   consecutive_model_calls=c["consecutive_model_calls"],
                   same_options_no_declaration=c["same_options_no_declaration"],
                   same_options_share=(c["same_options_no_declaration"] / c["consecutive_model_calls"]
                                       if c["consecutive_model_calls"] else None),
                   verdict_changes=c["verdict_changes"],
                   conditional_verdict_change_rate=(c["verdict_changes"] / c["same_options_no_declaration"]
                                                    if c["same_options_no_declaration"] else None),
                   timing_all=readout.latency(all_durations[side]),
                   timing_model=readout.latency(durations[side]))
        for side, c in counts.items()
    })


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window", required=True)
    parser.add_argument("--package-dir", action="append", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not fast.is_active() or rules_profile.active() != rules_profile.DEFAULT:
        parser.error("compiled engine and default rules required")
    entry = seeds.find(seeds.load(seeds.DEFAULT_REGISTRY), args.window)
    if entry is None or entry["purpose"] != "screen" or entry["clusters"] != 50:
        parser.error("expected a registered 50-deal profile window")
    baseline, bd, _ = arms.side_envs("BD", args.package_dir)
    with args.out.open("x") as output:
        report = summarize(capture(entry["seed0"], entry["clusters"], duel.Side(baseline), duel.Side(bd)))
        print(json.dumps(dict(report, window=args.window), allow_nan=False, sort_keys=True), file=output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
