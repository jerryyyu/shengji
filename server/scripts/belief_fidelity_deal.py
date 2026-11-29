"""Score a selected mirrored deal or summarize a complete cohort of saved deal reports."""
import argparse
import hashlib
from collections import Counter
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import belief_debug as debug
from shengji.train.belief_labels import iter_decisions
from shengji.train.data import deal_key


FILL_FREE_POPULATION = "zero_base_draw_fill"
COVERAGE_FIELDS = {"scored", "forced_without_draw", "no_hidden_copies", "missing_replay", "unverified_replay"}


def score_deal(records, cohort, model, policy, *, fill_free=False):
    if model.package_sha256 != cohort["belief_sha256"]:
        raise ValueError("belief package differs from cohort")
    plays = [row for row in records if row["decision_kind"] == "play"]
    if not plays:
        raise ValueError("no play decisions")
    seed = plays[0]["round_seed"]
    deck = plays[0]["deck"]
    key = deal_key(deck)
    selected = [deal for deal in cohort["deals"] if deal["seed"] == seed or deal["deal_key"] == key]
    if (selected != [{"seed": seed, "deal_key": key, "rows": len(plays)}]
            or seed == cohort["source"]["excluded_timing_seed"]):
        raise ValueError("deal identity or row count differs from the research cohort")

    plies = {0: set(), 1: set()}
    setups = {}
    for row in plays:
        _, _, mirror, seat, ply = row["source_ref"].rsplit(":", 4)
        mirror, seat, ply = int(mirror), int(seat), int(ply)
        if (row["round_seed"] != seed or row["deck"] != deck or row["policy"] != policy
                or seat != row["seat"] or ply != row["ply"] or ply != len(row["plays_prefix"])
                or mirror not in plies or ply in plies[mirror]
                or row["setup"] != setups.setdefault(mirror, row["setup"])):
            raise ValueError("inconsistent play identity")
        plies[mirror].add(ply)
    if any(not ids or ids != set(range(len(ids))) for ids in plies.values()):
        raise ValueError("incomplete mirrored play sequence")

    failures = []
    coverage = Counter()
    scores = Counter()
    last_state = {}
    for d in iter_decisions(plays):
        last_state[d.round_index] = d.rnd
        record = d.record
        try:
            fields = debug.shard_fields(record)
        except debug.BeliefDebugError:
            reason = record["allocation"].get("reason")
            if reason in ("single_candidate", "tractor_lock") and not record["allocation"].get("serving_decision"):
                coverage["forced_without_draw"] += 1
            else:
                coverage["missing_replay"] += 1
            continue
        if fields.get("worlds") != 64 or "belief_snapshot" not in fields:
            coverage["missing_replay"] += 1
            continue
        proposal, worlds, stats, _ = debug.regenerate(model, d.rnd, d.seat, fields, 64)
        truth = debug.truth_counts(d.rnd, d.seat, proposal.inp)
        reproduced = debug.bn.encode_snapshot(proposal.P)
        logged = fields["belief_snapshot"]
        mismatch = reproduced != logged
        checks = debug.replay_checks(fields, proposal, stats)
        if (fill_free and 0 < stats["history_fill_worlds"] <= len(worlds)
                and debug.replay_metadata_matches(worlds, fields, mismatch, checks)):
            coverage["excluded_filled_draw"] += 1
            continue
        if not debug.base_draw_matches(worlds, stats, fields, mismatch, checks):
            detail = {"source_ref": record["source_ref"], "requested": fields["worlds"],
                      "delivered": len(worlds), "fill": stats["history_fill_worlds"],
                      "snapshot_matches": not mismatch,
                      "different_counters": [k for k, ok in checks.items() if ok is False],
                      "missing_required_counters": [k for k in ("belief_proposed", "history_fill_worlds")
                                                    if checks[k] is None]}
            if mismatch and isinstance(logged, dict) and all(
                    logged.get(k) == reproduced[k] for k in ("v", "rows")):
                try:
                    old = debug.bn.decode_snapshot(logged)
                except (ValueError, TypeError, KeyError):
                    pass
                else:
                    delta = np.rint(255 * np.abs(debug.bn.decode_snapshot(reproduced) - old))
                    detail.update(different_cells=int(np.count_nonzero(delta)),
                                  max_quantized_difference=int(delta.max()))
            failures.append(detail)
            coverage["unverified_replay"] += 1
            continue
        score = debug.draw_fidelity(proposal, worlds, d.seat, truth)
        if score is None:
            coverage["no_hidden_copies"] += 1
            continue
        coverage["scored"] += 1
        for name in ("model_true_mass", "projected_true_mass", "delivered_true_mass",
                     "projected_minus_delivered", "copy_weighted_tv"):
            scores[name] += score[name]
    if len(last_state) != 2 or any(rnd.phase != "round_end" for rnd in last_state.values()):
        raise ValueError("incomplete mirrored rounds")
    complete = coverage["scored"] > 0 and not (coverage["missing_replay"] or coverage["unverified_replay"])
    return {"policy": policy, "belief_sha256": model.package_sha256, "seed": seed, "deal_key": key,
            "rows": len(plays), "coverage": dict(coverage),
            **({"population": FILL_FREE_POPULATION} if fill_free else {}),
            **({"unverified_decisions": failures} if failures else {}),
            "decision_mean": {k: v / coverage["scored"] for k, v in scores.items()} if complete else None}


def summarize(reports, cohort, policy, *, fill_free=False):
    """Bootstrap whole deals, keeping both mirrors and all their decisions together."""
    expected = {d["seed"]: d for d in cohort["deals"]}
    if (len(expected) != len(cohort["deals"]) or len({d["deal_key"] for d in expected.values()}) != len(expected)
            or cohort["source"]["excluded_timing_seed"] in expected or len(expected) < 2):
        raise ValueError("invalid research cohort")
    totals = Counter()
    pairs = {}
    allowed_coverage = COVERAGE_FIELDS | {"excluded_filled_draw"} if fill_free else COVERAGE_FIELDS
    population = FILL_FREE_POPULATION if fill_free else None
    for report in reports:
        seed = report["seed"]
        coverage = report["coverage"]
        if (seed in pairs or seed not in expected or report["deal_key"] != expected[seed]["deal_key"]
                or report["rows"] != expected[seed]["rows"] or report["policy"] != policy
                or report["belief_sha256"] != cohort["belief_sha256"]
                or report.get("population") != population or set(coverage) - allowed_coverage
                or any(type(n) is not int or n < 0 for n in coverage.values())
                or sum(coverage.values()) != report["rows"]):
            raise ValueError("report differs from cohort or replay coverage")
        totals.update(coverage)
        count = coverage.get("scored", 0)
        means = report["decision_mean"]
        complete = count > 0 and not (coverage.get("missing_replay") or coverage.get("unverified_replay"))
        if complete != (means is not None):
            raise ValueError("inconsistent deal result")
        gap = 0. if means is None else means["projected_minus_delivered"]
        if means is not None and (not 0 <= means["projected_true_mass"] <= 1
                                  or not 0 <= means["delivered_true_mass"] <= 1
                                  or not np.isclose(gap, means["projected_true_mass"] - means["delivered_true_mass"],
                                                    atol=1e-12, rtol=0)):
            raise ValueError("invalid paired difference")
        pairs[seed] = (count * gap, count)
    if pairs.keys() != expected.keys():
        raise ValueError("missing deal reports")
    result = {"deals": len(pairs), "coverage": dict(totals), "paired_gap": None}
    unverified = totals["missing_replay"] or totals["unverified_replay"]
    representative = True
    if fill_free:
        filled = totals["excluded_filled_draw"]
        base_draws = totals["scored"] + totals["no_hidden_copies"] + filled
        complete_share = bool(base_draws) and not unverified
        representative = complete_share and filled * 50 <= base_draws
        result.update(population=population, fill={
            "filled_draws": filled,
            "verified_base_draws": base_draws,
            "share_of_base_draws": filled / base_draws if complete_share else None,
            "share_of_plays": filled / sum(totals.values()) if complete_share else None,
            "representative": representative if complete_share else None,
        })
    if unverified or any(not n for _, n in pairs.values()):
        return result
    sums, counts = np.array([pairs[k] for k in sorted(pairs)]).T
    sampled = np.random.default_rng(164).integers(len(sums), size=(10000, len(sums)))
    delta = sums[sampled].sum(1) / counts[sampled].sum(1)
    lower, upper = np.quantile(delta, [0.025, 0.975]).tolist()
    mean = float(sums.sum() / counts.sum())
    result["paired_gap"] = {"decision_mean": mean, "deal_bootstrap_95": [lower, upper],
                            "build_bar_pass": representative and mean >= 0.010 and lower > 0.005}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--shard", help="one selected trajectory shard")
    src.add_argument("--reports", help="JSONL of per-deal reports from --shard runs")
    parser.add_argument("--cohort", required=True)
    parser.add_argument("--belief-package")
    parser.add_argument("--shard-sha256", help="selected member digest from the sealed run manifest")
    parser.add_argument("--policy", required=True)
    parser.add_argument("--fill-free", action="store_true",
                        help="score zero-fill base draws and report the verified filled-draw share")
    args = parser.parse_args()
    cohort = json.loads(Path(args.cohort).read_bytes())
    if args.shard:
        if not args.belief_package or not args.shard_sha256:
            parser.error("--shard requires --belief-package and --shard-sha256")
        model = debug.bn.load_belief_numpy(args.belief_package, cohort["belief_sha256"])
        raw = Path(args.shard).read_bytes()
        if hashlib.sha256(raw).hexdigest() != args.shard_sha256:
            raise ValueError("shard differs from the sealed member")
        result = score_deal(map(json.loads, raw.splitlines()), cohort, model, args.policy, fill_free=args.fill_free)
    else:
        with open(args.reports) as stream:
            result = summarize(map(json.loads, stream), cohort, args.policy, fill_free=args.fill_free)
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
