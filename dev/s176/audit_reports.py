"""Combine truth-audit reports for the fixed primary R55 cohort."""

import argparse
import hashlib
import json
import re
from pathlib import Path


PRIMARY_LEGS = frozenset(
    f"codex-r55-tranche{tranche}-leg{leg:02d}-v1"
    for tranche, last_leg in enumerate((10, 10, 10, 4), start=1)
    for leg in range(1, last_leg + 1)
)
LEG_ROUNDS = 10_000
PRIMARY_DECISIONS = 21_708_688
PRIMARY_INVENTORY = Path(__file__).with_name("primary_inventory.json")
PRIMARY_INVENTORY_SHA256 = "c9a2975ed4bbaaaf53d9575066d988a0369a389532e2309f7673f4aea945c309"
IDENTITY = ("manifest_sha256", "run_id", "policy", "rounds", "play_decisions")
SCOPE = "accepted_throw_forbidden"
COUNT_FIELDS = {
    SCOPE: ("play_decisions_with_exclusions", "truth_violating_decisions",
            "truth_forbidden_assignments"),
    "refusal_replay": ("refused_throws", "decisions_with_refusals", "engine_checks",
                       "failed_engine_checks"),
    "banker_declaration": ("decisions_with_bounds", "bound_assignments",
                           "legacy_false_hand_pins", "decisions_with_legacy_false_hand_pins",
                           "truth_violating_decisions"),
    "follow_bounds": ("void_checks", "void_violations", "pair_checks", "pair_violations",
                      "tractor_checks", "tractor_violations", "truth_violating_decisions"),
    "pair_witness": ("play_decisions", "decisions_with_pair_refusals", "pair_refusal_checks",
                     "decisions_with_pins", "pins", "excluded_receivers",
                     "truth_violating_decisions", "truth_excluded_copies",
                     "base_truth_violating_decisions", "base_false_pinned_copies",
                     "base_truth_excluded_copies"),
}
S180_COUNT_FIELDS = {
    "accepted_bounds": ("decisions", "with_events", "with_copy_caps", "with_tractor_clauses",
                        "with_replay_fallback", "oracle_mismatches", "truth_exclusions"),
    "refusal_clauses": ("single_clause_checks", "pair_clause_checks", "residual_checks", "oracle_mismatches", "truth_exclusions"),
}
FAILURE_COUNTS = {
    **{section: {"first_violation": ("oracle_mismatches", "truth_exclusions")}
       for section in S180_COUNT_FIELDS},
    SCOPE: {"first_violation": ("truth_violating_decisions", "truth_forbidden_assignments")},
    "refusal_replay": {"first_violation": ("failed_engine_checks",)},
    "banker_declaration": {"first_violation": ("truth_violating_decisions",)},
    "follow_bounds": {"first_violation": ("truth_violating_decisions", "void_violations",
                                          "pair_violations", "tractor_violations")},
    "pair_witness": {
        "first_violation": ("truth_violating_decisions", "truth_excluded_copies"),
        "first_base_violation": ("base_truth_violating_decisions", "base_false_pinned_copies",
                                 "base_truth_excluded_copies"),
    },
}
COUNT_LIMITS = {
    "accepted_bounds": (
        ("with_events", "decisions"),
        ("with_copy_caps", "with_events"),
        ("with_tractor_clauses", "with_events"),
        ("with_replay_fallback", "with_events"),
        ("oracle_mismatches", "with_events"),
        ("truth_exclusions", "with_events"),
    ),
    "refusal_clauses": (
        ("oracle_mismatches", "engine_checks"),
        ("truth_exclusions", "engine_checks"),
    ),
    SCOPE: (
        ("play_decisions_with_exclusions", "play_decisions"),
        ("truth_violating_decisions", "play_decisions_with_exclusions"),
    ),
    "refusal_replay": (
        ("refused_throws", "play_decisions"),
        ("decisions_with_refusals", "play_decisions"),
        ("failed_engine_checks", "engine_checks"),
    ),
    "banker_declaration": (
        ("decisions_with_bounds", "play_decisions"),
        ("decisions_with_legacy_false_hand_pins", "decisions_with_bounds"),
        ("legacy_false_hand_pins", "bound_assignments"),
        ("truth_violating_decisions", "decisions_with_bounds"),
    ),
    "follow_bounds": (
        ("void_violations", "void_checks"),
        ("pair_violations", "pair_checks"),
        ("tractor_violations", "tractor_checks"),
        ("truth_violating_decisions", "play_decisions"),
    ),
    "pair_witness": (
        ("decisions_with_pair_refusals", "play_decisions"),
        ("decisions_with_pins", "decisions_with_pair_refusals"),
        ("pins", "pair_refusal_checks"),
        ("truth_violating_decisions", "decisions_with_pins"),
        ("truth_violating_decisions", "excluded_receivers"),
        ("base_truth_violating_decisions", "decisions_with_pair_refusals"),
    ),
}
# Decisions counted here contribute at least one event to the corresponding totals.
EVENT_TOTALS = {
    SCOPE: (("truth_violating_decisions", ("truth_forbidden_assignments",)),),
    "refusal_replay": (("decisions_with_refusals", ("engine_checks",)),),
    "banker_declaration": (
        ("decisions_with_bounds", ("bound_assignments",)),
        ("decisions_with_legacy_false_hand_pins", ("legacy_false_hand_pins",)),
    ),
    "follow_bounds": (
        ("truth_violating_decisions", ("void_violations", "pair_violations", "tractor_violations")),
    ),
    "pair_witness": (
        ("decisions_with_pair_refusals", ("pair_refusal_checks",)),
        ("decisions_with_pins", ("pins",)),
        ("truth_violating_decisions", ("truth_excluded_copies",)),
        ("base_truth_violating_decisions", ("base_false_pinned_copies", "base_truth_excluded_copies")),
    ),
}


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON object key")
    return result


def _read(path, pin=None):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path}: expected a regular JSON file")
    raw = path.read_bytes()
    if pin is not None and hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError(f"{path}: inventory differs from its SHA-256 pin")
    value = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return value


def _count(data, name):
    value = data[name]
    if type(value) is not int or value < 0:
        raise ValueError(f"{name}: expected a nonnegative integer")
    return value


def _index_inventory(inventory):
    if inventory.keys() != PRIMARY_LEGS:
        missing = sorted(PRIMARY_LEGS - inventory.keys())
        extra = sorted(inventory.keys() - PRIMARY_LEGS)
        raise ValueError(f"wrong primary leg inventory: missing {missing}, extra {extra}")
    indexed = {}
    run_ids = set()
    for leg, entry in sorted(inventory.items()):
        if not isinstance(entry, dict) or entry.keys() != set(IDENTITY):
            raise ValueError(f"{leg}: invalid inventory entry")
        digest = entry["manifest_sha256"]
        run_id, policy = entry["run_id"], entry["policy"]
        if (not isinstance(digest, str) or re.fullmatch("[0-9a-f]{64}", digest) is None
                or not isinstance(run_id, str) or not run_id
                or not isinstance(policy, str) or not policy):
            raise ValueError(f"{leg}: invalid manifest identity")
        if digest in indexed or run_id in run_ids:
            raise ValueError(f"{leg}: duplicate manifest or run")
        if _count(entry, "rounds") != LEG_ROUNDS or _count(entry, "play_decisions") <= 0:
            raise ValueError(f"{leg}: wrong round or decision denominator")
        indexed[digest] = leg, entry
        run_ids.add(run_id)
    if sum(entry["play_decisions"] for entry in inventory.values()) != PRIMARY_DECISIONS:
        raise ValueError("wrong primary play decision denominator")
    return indexed


def _leg_counts(report, entry, fields_by_section):
    if report["scope"] != SCOPE or any(report[key] != entry[key] for key in IDENTITY):
        raise ValueError("report identity or denominator differs from inventory")
    decisions = _count(report, "play_decisions")
    _count(report, "rounds")
    if _count(report["pair_witness"], "play_decisions") != decisions:
        raise ValueError("pair witness decision denominator differs from inventory")
    counts = {}
    for section, fields in fields_by_section.items():
        source = report if section == SCOPE else report[section]
        if not isinstance(source, dict):
            raise ValueError(f"{section}: expected check results")
        if section == "refusal_clauses":
            # Older producers accounted for single refusals in residual_checks.
            source = {"single_clause_checks": 0, **source}
        values = {field: _count(source, field) for field in fields}
        denominators = {"play_decisions": decisions, **values}
        if section == "refusal_clauses":
            denominators["engine_checks"] = counts["refusal_replay"]["engine_checks"]
        for field, limit in COUNT_LIMITS[section]:
            if values[field] > denominators[limit]:
                raise ValueError(f"{section}: {field} exceeds {limit}")
        for field, events in EVENT_TOTALS.get(section, ()):
            event_count = sum(values[event] for event in events)
            if values[field] > event_count or bool(values[field]) != bool(event_count):
                raise ValueError(f"{section}: {field} disagrees with {' + '.join(events)}")
        for field, counters in FAILURE_COUNTS[section].items():
            ref = source[field]
            if any(values[key] for key in counters):
                if not isinstance(ref, str) or not ref.startswith(entry["run_id"] + ":"):
                    raise ValueError(f"{section}: invalid {field} for nonzero violations")
            elif ref is not None:
                raise ValueError(f"{section}: unexpected {field} with zero violations")
            values[field] = ref
        counts[section] = values
    pair, refusal = counts["pair_witness"], counts["refusal_replay"]
    if refusal["decisions_with_refusals"] and not refusal["refused_throws"]:
        raise ValueError("refusal_replay: refusal ledger without any refused throws")
    if (pair["decisions_with_pair_refusals"] > refusal["decisions_with_refusals"]
            or pair["pair_refusal_checks"] > refusal["engine_checks"]):
        raise ValueError("pair_witness: pair refusal counts exceed refusal_replay counts")
    if "accepted_bounds" in counts:
        accepted, clauses = counts["accepted_bounds"], counts["refusal_clauses"]
        if accepted["decisions"] != decisions:
            raise ValueError("accepted_bounds: decision denominator differs from inventory")
        covered = clauses["single_clause_checks"] + clauses["pair_clause_checks"] + clauses["residual_checks"]
        if covered != refusal["engine_checks"]:
            raise ValueError("refusal_clauses: checks do not cover refusal replay")
    return counts


def summarize(inventory, report_paths, *, producer_head=None, require_s180=False, replay_head=None):
    if producer_head is not None and re.fullmatch(r"[0-9a-f]{40}", producer_head) is None:
        raise ValueError("expected a full producer head")
    if require_s180 and producer_head is None:
        raise ValueError("S180 requires a full producer head")
    if replay_head is not None and (not require_s180 or re.fullmatch(r"[0-9a-f]{40}", replay_head) is None):
        raise ValueError("historical replay requires a full replay head and the S180 audit")
    fields_by_section = COUNT_FIELDS | S180_COUNT_FIELDS if require_s180 else COUNT_FIELDS
    expected = _index_inventory(inventory)
    by_leg = {}
    for path in report_paths:
        try:
            report = _read(path)
            if producer_head is None and "producer_head" in report:
                raise ValueError("a tagged report requires an expected producer head")
            if producer_head is not None and report.get("producer_head") != producer_head:
                raise ValueError("report producer head differs from the expected head")
            if report.get("replay_head") != replay_head:
                raise ValueError("report replay head differs from the expected replay engine")
            leg, entry = expected[report["manifest_sha256"]]
            if leg in by_leg:
                raise ValueError(f"duplicate report for {leg}")
            by_leg[leg] = _leg_counts(report, entry, fields_by_section)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{path}: invalid or unapproved leg report ({exc})") from exc
    if missing := sorted(inventory.keys() - by_leg.keys()):
        raise ValueError(f"missing leg reports: {missing}")

    totals = {}
    failed = False
    for section, fields in fields_by_section.items():
        legs = [by_leg[leg][section] for leg in sorted(by_leg)]
        counts = {field: sum(row[field] for row in legs) for field in fields}
        for field in FAILURE_COUNTS[section]:
            counts[field] = next((row[field] for row in legs if row[field] is not None), None)
            failed |= counts[field] is not None
        totals[section] = counts
    result = {"status": "FAIL" if failed else "PASS", "legs": sorted(by_leg),
              "rounds": len(by_leg) * LEG_ROUNDS, "play_decisions": PRIMARY_DECISIONS,
              "checks": totals}
    if replay_head is not None:
        result["replay_head"] = replay_head
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, default=PRIMARY_INVENTORY)
    parser.add_argument("--inventory-sha256", default=PRIMARY_INVENTORY_SHA256,
                        help="must match the fixed primary inventory digest")
    parser.add_argument("--producer-head", help="full Git commit required on every input report")
    parser.add_argument("--replay-head", help="full historical replay commit required on every input report")
    parser.add_argument("--require-s180", action="store_true",
                        help="require accepted bounds and refusal clause coverage from every leg")
    parser.add_argument("reports", type=Path, nargs="+")
    args = parser.parse_args(argv)
    try:
        if args.inventory_sha256 != PRIMARY_INVENTORY_SHA256:
            raise ValueError("supplied inventory digest differs from the fixed primary inventory pin")
        inventory = _read(args.inventory, PRIMARY_INVENTORY_SHA256)
        result = summarize(inventory, args.reports, producer_head=args.producer_head,
                           require_s180=args.require_s180, replay_head=args.replay_head)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"REFUSED: {exc}\n")
    result["inventory_sha256"] = PRIMARY_INVENTORY_SHA256
    if args.producer_head is not None:
        result["producer_head"] = args.producer_head
    print(json.dumps(result, sort_keys=True))
    return int(result["status"] == "FAIL")


if __name__ == "__main__":
    raise SystemExit(main())
