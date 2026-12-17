"""Score paired, actor-only policy recall on named complete harvest ballots."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from dev.s201.cohort_tape import file_version, indexed_records, read_round
from dev.s201.fit_exposure import read_fit_deals
from dev.s201.search_policy_loss import IneligiblePlay, S201_TEMPERATURE, search_policy_example
from shengji.ai.belief_numpy import decision_inputs
from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
from shengji.harvest.legal import enumerate_legal
from shengji.harvest.schema import SCHEMA
from shengji.rl.encode import CARD_INDEX
from shengji.train.belief_labels import iter_decisions
from shengji.train.data import deal_key
from shengji.train.unified_slots import _preferences, policy_from_states

TOP_K = 8
BOOTSTRAP_SAMPLES = 10_000


def action_key(cards):
    if not isinstance(cards, list) or not cards or any(
        not isinstance(card, str) or card not in CARD_INDEX for card in cards
    ):
        raise ValueError("invalid action cards")
    return tuple(sorted(cards))


def _reference(record):
    ref = record["source_ref"]
    group, seat, ply = ref.rsplit(":", 2)
    if (type(record["seat"]) is not int or seat != str(record["seat"])
            or type(record["ply"]) is not int or ply != str(record["ply"])
            or record["ply"] < 0):
        raise ValueError(f"{ref}: source reference disagrees with seat or ply")
    return group, ref


def _verified_round(records):
    previous = []
    deck = records[0]["deck"]
    setup = records[0]["setup"]
    for record in records:
        prefix = [(play["seat"], action_key(play["cards"])) for play in record["plays_prefix"]]
        if (record["deck"] != deck or record["setup"] != setup
                or record["ply"] != len(previous) or prefix != previous):
            raise ValueError(f"{record['source_ref']}: round or committed prefix drift")
        expected = record.get("engine_play", record["action"])
        previous.append((record["seat"], action_key(expected)))


def verified_ballot(decision):
    """Return the complete captured actions and the attempted pick index."""
    record = decision.record
    ref = record["source_ref"]
    allocation = record["allocation"]
    if allocation["searched"] is not True or allocation["work"]["complete"] is not True:
        raise ValueError(f"{ref}: search did not complete")
    actions = record.get("legal_actions")
    count = record.get("legal_actions_count")
    if (record.get("legal_actions_complete") is not True or not isinstance(actions, list)
            or type(count) is not int or count < 1 or count != len(actions)):
        raise ValueError(f"{ref}: a complete captured legal inventory is required")
    keys = [action_key(action) for action in actions]
    if len(set(keys)) != count:
        raise ValueError(f"{ref}: duplicate legal action")
    replay = enumerate_legal(decision.rnd, decision.seat, cap=count)
    if not replay.complete or set(map(action_key, replay.actions)) != set(keys):
        raise ValueError(f"{ref}: captured inventory differs from full engine replay")
    attempted = action_key(record["action"])
    admitted = [action_key(action) for action in record["ballot"]]
    index = allocation["played_index"]
    if (type(index) is not int or not 0 <= index < len(admitted)
            or admitted[index] != attempted or len(set(admitted)) != len(admitted)
            or not set(admitted).issubset(keys)):
        raise ValueError(f"{ref}: attempted action disagrees with search ballot")
    return actions, keys.index(attempted)


def _check_frozen_pair(baseline, candidate):
    if baseline.config != candidate.config or baseline.dtype != candidate.dtype:
        raise ValueError("model configs or dtypes differ")
    if baseline._activation is not candidate._activation:
        raise ValueError("model activations differ")
    temperatures = [model.metadata.get("temperature") for model in (baseline, candidate)]
    if (any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0
            for value in temperatures) or temperatures[0] != temperatures[1]):
        raise ValueError("model serving temperatures are invalid or differ")
    for control, trial, mutable in ((baseline.trunk.w, candidate.trunk.w, ()),
                                    (baseline.h, candidate.h, ("p_head.",)),
                                    (baseline.r, candidate.r, ())):
        if control.keys() != trial.keys():
            raise ValueError("model parameter inventories differ")
        for name in control:
            if not name.startswith(mutable) and not np.array_equal(control[name], trial[name]):
                raise ValueError(f"parameter outside the policy head differs: {name}")


def _rank(model, states, actions, index):
    scores = _preferences(policy_from_states(model, states), actions)
    # Favor earlier captured legal actions on equal scores for both heads.
    return int(np.flatnonzero(np.argsort(-scores, kind="stable") == index)[0]) + 1


def _summary(rows):
    if not rows:
        return {"decisions": 0, "deals": 0, "baseline_hits": 0, "candidate_hits": 0,
                "delta_pp": None, "delta_ci95_pp": None}
    deals = defaultdict(lambda: [0, 0])
    for row in rows:
        group = deals[row["deal"]]
        group[0] += int(row["candidate_rank"] <= TOP_K) - int(row["baseline_rank"] <= TOP_K)
        group[1] += 1
    baseline_hits = sum(row["baseline_rank"] <= TOP_K for row in rows)
    candidate_hits = sum(row["candidate_rank"] <= TOP_K for row in rows)
    interval = None
    if len(deals) >= 2:
        groups = np.asarray([deals[key] for key in sorted(deals)])
        rng = np.random.default_rng(0)
        differences = np.empty(BOOTSTRAP_SAMPLES)
        for idx in range(BOOTSTRAP_SAMPLES):
            delta, count = groups[rng.integers(len(groups), size=len(groups))].sum(axis=0)
            differences[idx] = 100 * delta / count
        interval = np.quantile(differences, [0.025, 0.975]).tolist()
    return {
        "decisions": len(rows), "deals": len(deals), "baseline_hits": baseline_hits,
        "candidate_hits": candidate_hits,
        "delta_pp": 100 * (candidate_hits - baseline_hits) / len(rows),
        "delta_ci95_pp": interval,
    }


def selected_decisions(records, selected):
    """Yield named decisions with live replay states and public refusal history.

    Consume the iterator fully to validate the selected rounds' replay.
    A yielded state is mutable and must be used before advancing.
    """
    pending = set(selected)
    if not pending or len(pending) != len(selected):
        raise ValueError("decision selection must be nonempty and unique")
    groups = defaultdict(list)
    refs = set()
    for record in records:
        if record["decision_kind"] != "play":
            continue
        if record["source"] != "trajectory":
            raise ValueError("expected harvest trajectory records")
        group, ref = _reference(record)
        if ref in refs:
            raise ValueError(f"duplicate harvest decision: {ref}")
        refs.add(ref)
        groups[group].append(record)
    if missing := pending - refs:
        raise ValueError(f"selected decisions absent: {sorted(missing)}")
    for group in sorted({ref.rsplit(":", 2)[0] for ref in selected}):
        yield from _replay_selected_round(groups[group], pending)


def _replay_selected_round(records, selected):
    records_in_round = sorted(records, key=lambda record: record["ply"])
    _verified_round(records_in_round)
    for decision in iter_decisions(records_in_round, ordered=True):
        if decision.record["source_ref"] in selected:
            yield decision


def cohort_selection(records, *, forbidden_deals=()):
    """Account for every play in a prospectively named cohort before ranking."""
    exclusions = Counter()
    selected = []
    deals = set()
    eligible_deals = set()
    singles = 0
    seen = set()
    for row in records:
        if row["decision_kind"] != "play":
            continue
        if row.get("source") != "trajectory" or row.get("schema") != SCHEMA:
            raise ValueError("expected harvest trajectory play")
        _, ref = _reference(row)
        if ref in seen:
            raise ValueError(f"duplicate harvest decision: {ref}")
        seen.add(ref)
        key = deal_key(row["deck"])
        if key in forbidden_deals:
            raise ValueError("held-out cohort contains a deal used to fit the candidate")
        deals.add(key)
        allocation = row["allocation"]
        serving = allocation.get("serving_decision")
        if allocation["searched"] is False:
            reason = allocation["reason"]
        elif not isinstance(serving, dict):
            reason = "missing_serving_decision"
        elif not row["legal_actions_complete"] or not allocation["work"]["complete"]:
            reason = "incomplete_inventory_or_work"
        elif len(row["ballot"]) < 2:
            reason = "single_candidate"
        elif any(mean is None for mean in row["action_values"]["means"]):
            reason = "unpriced_lead_confirmation" if serving.get("lead_confirm_status") else "unpriced_candidate"
        else:
            try:
                search_policy_example(row, temperature=S201_TEMPERATURE)
            except IneligiblePlay as exc:
                reason = exc.reason
            else:
                selected.append(ref)
                eligible_deals.add(key)
                singles += len(row["action"]) == 1
                continue
        if not isinstance(reason, str) or not reason:
            raise ValueError(f"{ref}: missing play exclusion reason")
        exclusions[reason] += 1
    return selected, {"all_plays": len(seen), "deals": len(deals), "eligible": len(selected),
                      "eligible_deals": len(eligible_deals), "eligible_singles": singles,
                      "exclusions": dict(sorted(exclusions.items()))}


def score(records, selected, baseline, candidate):
    recipe = candidate.metadata.get("s201_fit_recipe")
    if recipe is not None and recipe["baseline_sha256"] != baseline.package_sha256:
        raise ValueError("baseline differs from the policy fit")
    _check_frozen_pair(baseline, candidate)
    trained, manifest_sha = read_fit_deals(candidate.metadata)
    records = list(records)
    if recipe is not None:
        if selected is not None:
            raise ValueError("policy fit recall requires the complete held-out cohort")
        if any(deal_key(row["deck"]) in trained for row in records if row["decision_kind"] == "play"):
            raise ValueError("held-out cohort contains a deal used to fit the candidate")
    coverage = None
    if selected is None:
        selected, coverage = cohort_selection(records)
    selected_refs = set(selected)
    for record in records:
        if record.get("source_ref") in selected_refs and deal_key(record["deck"]) in trained:
            raise ValueError("selected deal was used to fit the candidate policy head")
    decisions = () if coverage is not None and not selected else selected_decisions(records, selected)
    return _score_decisions(decisions, coverage, trained, manifest_sha, baseline, candidate)


def _score_decisions(decisions, coverage, trained, manifest_sha, baseline, candidate):
    rows = []
    for decision in decisions:
        actions, index = verified_ballot(decision)
        search_policy_example(decision.record, temperature=S201_TEMPERATURE)
        actor = decision_inputs(decision.rnd, decision.seat, decision.refusals)
        states, _ = baseline.card_states(actor, baseline.trunk.encode_history(actor))
        rows.append({
            "source_ref": decision.record["source_ref"], "deal": deal_key(decision.record["deck"]),
            "legal_count": len(actions), "attempted": decision.record["action"],
            "baseline_rank": _rank(baseline, states, actions, index),
            "candidate_rank": _rank(candidate, states, actions, index),
        })
    return {
        "coverage": coverage,
        "fit_deals_sha256": manifest_sha,
        "fit_deal_count": len(trained),
        "k": TOP_K,
        "all": _summary(rows),
        "single_card_pick": _summary([row for row in rows if len(row["attempted"]) == 1]),
        "legal_count_gt_k": _summary([row for row in rows if row["legal_count"] > TOP_K]),
        "decisions": rows,
    }


def _recall_gate(report):
    overall, singles = report["all"], report["single_card_pick"]
    gain = overall["delta_pp"]
    interval = overall["delta_ci95_pp"]
    single_gain = singles["delta_pp"]
    checks = {
        "gain_at_least_one_point": None if gain is None else gain >= 1.0,
        "positive_ci95_lower_bound": None if interval is None else interval[0] > 0.0,
        "singles_not_worse": None if single_gain is None else single_gain >= 0.0,
    }
    if any(value is None for value in checks.values()):
        verdict = "INSUFFICIENT_EVIDENCE"
    else:
        verdict = "PASS" if all(checks.values()) else "FAIL"
    return {"verdict": verdict, "checks": checks}


def _score_heldout(path, expected_sha256, baseline, candidate):
    _check_frozen_pair(baseline, candidate)
    trained, manifest_sha = read_fit_deals(candidate.metadata)
    with path.open("rb") as source:
        version = file_version(source)
        offsets = defaultdict(list)
        digest = hashlib.sha256()
        selected, coverage = cohort_selection(indexed_records(source, offsets, digest), forbidden_deals=trained)
        if digest.hexdigest() != expected_sha256:
            raise ValueError("trajectory JSONL sha256 mismatch")
        grouped = defaultdict(set)
        for ref in selected:
            grouped[ref.rsplit(":", 2)[0]].add(ref)
        decisions = (
            decision
            for group in sorted(grouped)
            for decision in _replay_selected_round(read_round(source, offsets[group]), grouped[group])
        )
        report = _score_decisions(decisions, coverage, trained, manifest_sha, baseline, candidate)
        if file_version(source) != version:
            raise ValueError("trajectory JSONL changed during replay")
    return report


def main(argv=None, *, emit=True, baseline=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=Path, required=True,
                        help="Immutable trajectory JSONL including all earlier plays of selected rounds")
    parser.add_argument("--records-sha256", required=True)
    parser.add_argument("--all-eligible", action="store_true", required=True,
                        help="Score every eligible play in this pinned cohort")
    for arm in ("baseline", "candidate"):
        parser.add_argument(f"--{arm}", type=Path, required=True)
        parser.add_argument(f"--{arm}-sha256", required=True)
    args = parser.parse_args(argv)
    if baseline is None:
        baseline = load_unified_readout_numpy(args.baseline, args.baseline_sha256)
    elif baseline.package_sha256 != args.baseline_sha256:
        parser.error("supplied baseline differs from the pinned package")
    candidate = load_unified_readout_numpy(args.candidate, args.candidate_sha256)
    recipe = candidate.metadata.get("s201_fit_recipe")
    if not isinstance(recipe, dict) or not recipe.get("heldout_sha256"):
        parser.error("candidate must carry a fit recipe with a pinned held-out cohort")
    if recipe.get("baseline_sha256") != baseline.package_sha256:
        parser.error("baseline differs from the policy fit")
    if recipe["heldout_sha256"] != args.records_sha256:
        parser.error("held-out cohort differs from the policy fit")
    try:
        results = _score_heldout(args.records, args.records_sha256, baseline, candidate)
    except ValueError as exc:
        parser.error(str(exc))
    results["recall_gate"] = _recall_gate(results)
    results["records_sha256"] = args.records_sha256
    results["baseline_sha256"] = baseline.package_sha256
    results["candidate_sha256"] = candidate.package_sha256
    if emit:
        print(json.dumps(results, allow_nan=False, sort_keys=True))
    return results


if __name__ == "__main__":
    main()
