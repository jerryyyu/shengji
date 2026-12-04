"""Audit public play constraints against the true trajectory hands and burial."""

import argparse
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

import shengji
from dev.s176 import banker_support, historical_replay, pair_witness
from shengji.ai import belief_numpy
from shengji.ai.belief_constraints import (PairRefusalConstraints, RefusalReplay, SingleRefusalConstraints,
                                            compile_accepted_throws, compile_refusal)
from shengji.ai.history_legality import accepted_throw_forbidden, draw_constraints, first_throw_violation, throw_events
from shengji.ai.memory import Memory
from shengji.ai.refusal import refusal_consistent
from shengji.engine.cards import make_deck
from shengji.engine.combos import decompose, pair_count
from shengji.engine.legal import IllegalPlay
from shengji.harvest.common import sha256_bytes
from shengji.harvest.trajectory import MANIFEST_SCHEMA, SCHEMA, SOURCE, shard_paths
from shengji.train.belief_labels import belief_labels, game_order, iter_decisions


CARD_CODES = frozenset(make_deck())


def _verified(path, digest, *, size=None):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path}: expected a regular input file")
    raw = path.read_bytes()
    if (size is not None and len(raw) != size) or sha256_bytes(raw) != digest:
        raise ValueError(f"{path}: manifest or shard bytes differ from the pin")
    return raw


def _check_plays(records, run_id, cluster, seed, policy):
    plays = game_order(records)
    if not plays:
        raise ValueError(f"cluster {cluster}: missing all recorded plays")
    deck = plays[0]["deck"]
    mirrors = ([], [])
    for record in plays:
        ref = record["source_ref"]
        _, _, mirror, _, _ = ref.split(":")
        if mirror not in ("0", "1"):
            raise ValueError(f"{ref}: invalid mirror")
        mirror_plays = mirrors[int(mirror)]
        ply = len(mirror_plays)
        expected_ref = f"{run_id}:{cluster}:{mirror}:{record['seat']}:{ply}"
        if (ref != expected_ref or record["schema"] != SCHEMA or record["source"] != SOURCE
                or record["round_seed"] != seed or record["policy"] != policy
                or record["ply"] != ply or len(record["plays_prefix"]) != ply
                or record["deck"] != deck
                or (mirror_plays and record["setup"] != mirror_plays[0]["setup"])):
            raise ValueError(f"{ref}: play identity, sequence, or setup drift")
        mirror_plays.append(record)
    if not all(mirrors):
        raise ValueError(f"cluster {cluster}: missing a mirror")
    return mirrors


def _check_refusals(decision, expected, report, clauses=None):
    rnd, record = decision.rnd, decision.record
    ledger = [(r.trick_index, r.seat, sorted(r.attempted), sorted(r.forced))
              for r in decision.refusals]
    if ledger != expected:
        raise ValueError(f"{record['source_ref']}: refusal ledger differs from committed plays")
    if ledger:
        report["decisions_with_refusals"] += 1
        report["engine_checks"] += len(ledger)
        for refusal in decision.refusals:
            oracle = refusal_consistent(rnd, rnd.hands, refusal)
            report["failed_engine_checks"] += not oracle
            if not oracle and report["first_violation"] is None:
                report["first_violation"] = record["source_ref"]
            if clauses is not None:
                constraint = compile_refusal(rnd, refusal)
                feasible = constraint.accepts(rnd.hands)
                clauses["single_clause_checks"] += isinstance(constraint, SingleRefusalConstraints)
                clauses["pair_clause_checks"] += isinstance(constraint, PairRefusalConstraints)
                clauses["residual_checks"] += isinstance(constraint, RefusalReplay)
                clauses["oracle_mismatches"] += feasible != oracle
                clauses["truth_exclusions"] += not feasible
                if (not feasible or not oracle) and clauses["first_violation"] is None:
                    clauses["first_violation"] = record["source_ref"]
    forced = record.get("engine_play")
    if forced is not None and sorted(forced) != sorted(record["action"]):
        expected.append((len(rnd.history), decision.seat, sorted(record["action"]), sorted(forced)))
        report["refused_throws"] += 1


def _check_banker_declaration(decision, banker_plays, report, mem=None):
    rnd, record = decision.rnd, decision.record
    banker, declaration = rnd.banker, rnd.declaration
    if declaration is None or banker is None or declaration["seat"] != banker:
        return
    if decision.seat == banker:
        banker_plays.update(record.get("engine_play") or record["action"])
        return

    expected = Counter(declaration["cards"]) - banker_plays
    if mem is None:
        mem = Memory(rnd, decision.seat)
    bounds = banker_support.banker_kitty_bounds(rnd, decision.seat, mem)
    if bounds != dict(expected):
        raise ValueError(f"{record['source_ref']}: banker declaration bounds differ from committed plays")
    if not bounds:
        return

    pins = {code: count for code, (holder, count) in mem.known.items() if holder == banker}
    if pins != bounds:
        raise ValueError(f"{record['source_ref']}: banker declaration pins differ from the bounds")
    report["decisions_with_bounds"] += 1
    report["bound_assignments"] += len(bounds)
    false_pins = sum(rnd.hands[banker].count(code) < count for code, count in pins.items())
    report["legacy_false_hand_pins"] += false_pins
    report["decisions_with_legacy_false_hand_pins"] += bool(false_pins)
    if not banker_support._matches(rnd.hands, rnd.buried, banker, bounds):
        report["truth_violating_decisions"] += 1
        if report["first_violation"] is None:
            report["first_violation"] = record["source_ref"]


def _check_follow_bounds(decision, mem, shown_voids, report):
    rnd, record = decision.rnd, decision.record
    if mem.voids != shown_voids:
        raise ValueError(f"{record['source_ref']}: voids differ from earlier committed follows")
    violated = False
    for other, hand in enumerate(rnd.hands):
        if other == decision.seat:
            continue
        for suit in mem.voids[other] | mem.pair_cap[other].keys() | mem.run_cap[other].keys():
            held = [card for card in hand if rnd.ordering.eff_suit(card) == suit]
            if suit in mem.voids[other]:
                report["void_checks"] += 1
                report["void_violations"] += bool(held)
                violated |= bool(held)
            pairs = mem.max_pairs(other, suit)
            if pairs is not None:
                report["pair_checks"] += 1
                exceeded = pair_count(held) > pairs
                report["pair_violations"] += exceeded
                violated |= exceeded
            run = mem.max_run(other, suit)
            if run is not None:
                report["tractor_checks"] += 1
                exceeded = bool(held) and decompose(held, rnd.ordering).max_pair_run() > run
                report["tractor_violations"] += exceeded
                violated |= exceeded
    if violated:
        report["truth_violating_decisions"] += 1
        if report["first_violation"] is None:
            report["first_violation"] = record["source_ref"]
    if rnd.trick.plays:
        led = rnd.ordering.eff_suit(rnd.trick.plays[0].cards[0])
        committed = record.get("engine_play") or record["action"]
        if any(rnd.ordering.eff_suit(card) != led for card in committed):
            shown_voids[decision.seat].add(led)


def _check_pair_witnesses(decision, report):
    report["play_decisions"] += 1
    pair_checks = sum(len(refusal.forced) == 2 for refusal in decision.refusals)
    if not pair_checks:
        return
    report["decisions_with_pair_refusals"] += 1
    report["pair_refusal_checks"] += pair_checks

    rnd, seat = decision.rnd, decision.seat
    mem = belief_numpy.belief_memory(rnd, seat, decision.refusals)
    inp = belief_numpy.decision_inputs(rnd, seat, decision.refusals, mem=mem)
    base_mask = belief_numpy.draw_mask(inp, rnd, seat, draw_constraints(rnd, seat))
    belief_numpy._condition_accepted_throws(base_mask, rnd, seat)
    belief_numpy._condition_single_refusals(inp, base_mask, rnd, seat, decision.refusals)
    mask = base_mask.copy()
    pins = pair_witness.condition_pair_witnesses(rnd, seat, decision.refusals, inp, mask)
    report["pins"] += pins
    report["decisions_with_pins"] += bool(pins)

    # Reconstruct the true residual hand and burial independently of
    # conditioning. Keep inherited errors visible alongside pair exclusions.
    hidden = belief_labels(rnd, seat, mem).astype("int64") - inp["K"]
    false_pins = int(-hidden[hidden < 0].sum())
    actual = hidden > 0
    base_excluded = int(hidden[actual & ~base_mask].sum())
    if false_pins or base_excluded:
        report["base_truth_violating_decisions"] += 1
        report["base_false_pinned_copies"] += false_pins
        report["base_truth_excluded_copies"] += base_excluded
        if report["first_base_violation"] is None:
            report["first_base_violation"] = decision.record["source_ref"]

    removed = base_mask & ~mask
    report["excluded_receivers"] += int(removed.sum())
    violations = int(hidden[actual & removed].sum())
    if violations:
        report["truth_excluded_copies"] += violations
        report["truth_violating_decisions"] += 1
        if report["first_violation"] is None:
            report["first_violation"] = decision.record["source_ref"]


def _trajectory_manifest(store, manifest_sha256):
    manifest = json.loads(_verified(store / "manifest.json", manifest_sha256))
    if (manifest["schema"] != MANIFEST_SCHEMA or manifest["record_schema"] != SCHEMA
            or manifest["source"] != SOURCE or not manifest["shards"]
            or manifest["clusters"] != len(manifest["shards"])
            or manifest["rounds"] != 2 * manifest["clusters"]):
        raise ValueError("expected a complete mirrored trajectory manifest")
    if (store / "shards").is_symlink():
        raise ValueError("expected a regular shard directory")
    return manifest


def _trajectory_plays(store, manifest, cluster):
    shard = manifest["shards"][cluster]
    path, _ = shard_paths(store, cluster)
    seed = manifest["seed0"] + cluster
    if (shard["cluster"] != cluster or shard["seed"] != seed
            or shard["path"] != path.relative_to(store).as_posix()):
        raise ValueError(f"cluster {cluster}: manifest schedule drift")
    raw = _verified(path, shard["sha256"], size=shard["bytes"])
    records = [json.loads(line) for line in raw.splitlines()]
    if len(records) != shard["records"]:
        raise ValueError(f"cluster {cluster}: missing records")
    return _check_plays(records, manifest["run_id"], cluster, seed, manifest["config"]["policy"])


def locate_replay_refusal(store, manifest_sha256, start, count, *, historical_tree=None):
    """Check only the replay contract in an explicit cluster span."""
    manifest = _trajectory_manifest(store, manifest_sha256)
    if start < 0 or not 0 < count <= manifest["clusters"] - start:
        raise ValueError("replay diagnostic span is outside the pinned manifest")
    factory = None if historical_tree is None else historical_replay.round_factory(historical_tree, manifest)
    decisions = 0
    for cluster in range(start, start + count):
        for plays in _trajectory_plays(store, manifest, cluster):
            for _ in iter_decisions(plays, ordered=True, round_factory=factory):
                decisions += 1
    result = dict(scope="replay_only", run_id=manifest["run_id"], start=start, count=count,
                  play_decisions=decisions)
    if factory is not None:
        result["replay_head"] = historical_replay.R55_HEAD
    return result


def audit_store(store, manifest_sha256, *, check_refusals=False, check_banker_declarations=False,
                check_follow_bounds=False, check_pair_witnesses=False, check_accepted_bounds=False,
                check_refusal_clauses=False, historical_tree=None):
    """Read one pinned trajectory leg and replay every play in both mirrors."""
    check_refusals = check_refusals or check_pair_witnesses or check_refusal_clauses
    manifest = _trajectory_manifest(store, manifest_sha256)
    factory = None if historical_tree is None else historical_replay.round_factory(historical_tree, manifest)
    policy = manifest["config"]["policy"]
    report = dict(scope="accepted_throw_forbidden", manifest_sha256=manifest_sha256,
                  run_id=manifest["run_id"], policy=policy, rounds=0, play_decisions=0,
                  play_decisions_with_exclusions=0, truth_violating_decisions=0,
                  truth_forbidden_assignments=0, first_violation=None)
    if factory is not None:
        report["replay_head"] = historical_replay.R55_HEAD
    if check_accepted_bounds:
        report["accepted_bounds"] = dict(decisions=0, with_events=0, with_copy_caps=0,
                                         with_tractor_clauses=0, with_replay_fallback=0, oracle_mismatches=0,
                                         truth_exclusions=0, first_violation=None)
    if check_pair_witnesses:
        report["pair_witness"] = dict(
            play_decisions=0, decisions_with_pair_refusals=0, pair_refusal_checks=0,
            decisions_with_pins=0, pins=0, excluded_receivers=0,
            truth_violating_decisions=0, truth_excluded_copies=0, first_violation=None,
            base_truth_violating_decisions=0, base_false_pinned_copies=0,
            base_truth_excluded_copies=0, first_base_violation=None)
    if check_refusals:
        report["refusal_replay"] = dict(refused_throws=0, decisions_with_refusals=0,
                                        engine_checks=0, failed_engine_checks=0, first_violation=None)
    if check_refusal_clauses:
        report["refusal_clauses"] = dict(single_clause_checks=0, pair_clause_checks=0, residual_checks=0,
                                         oracle_mismatches=0, truth_exclusions=0, first_violation=None)
    if check_banker_declarations:
        report["banker_declaration"] = dict(
            decisions_with_bounds=0, bound_assignments=0, legacy_false_hand_pins=0,
            decisions_with_legacy_false_hand_pins=0, truth_violating_decisions=0, first_violation=None)
    if check_follow_bounds:
        report["follow_bounds"] = dict(void_checks=0, void_violations=0, pair_checks=0,
                                       pair_violations=0, tractor_checks=0, tractor_violations=0,
                                       truth_violating_decisions=0, first_violation=None)
    for cluster in range(manifest["clusters"]):
        for plays in _trajectory_plays(store, manifest, cluster):
            shown_voids = {seat: set() for seat in range(4)}
            expected_refusals = []
            banker_plays = Counter() if check_banker_declarations else None
            for decision in iter_decisions(plays, ordered=True, round_factory=factory):
                rnd = decision.rnd
                if check_accepted_bounds:
                    counts = report["accepted_bounds"]
                    events = throw_events(rnd)
                    constraints = compile_accepted_throws(events, rnd.ordering)
                    feasible = constraints.accepts(rnd.hands)
                    oracle = first_throw_violation(events, rnd.hands, rnd.ordering) is None
                    counts["decisions"] += 1
                    counts["with_events"] += bool(events)
                    counts["with_copy_caps"] += bool(constraints.upper)
                    counts["with_tractor_clauses"] += bool(constraints.forbidden_tractors)
                    counts["with_replay_fallback"] += bool(constraints.residual)
                    counts["oracle_mismatches"] += feasible != oracle
                    counts["truth_exclusions"] += not feasible
                    if (not feasible or not oracle) and counts["first_violation"] is None:
                        counts["first_violation"] = decision.record["source_ref"]
                if check_refusals:
                    _check_refusals(decision, expected_refusals, report["refusal_replay"],
                                    report.get("refusal_clauses"))
                if check_pair_witnesses:
                    _check_pair_witnesses(decision, report["pair_witness"])
                mem = None
                if check_follow_bounds:
                    mem = Memory(rnd, decision.seat)
                    _check_follow_bounds(decision, mem, shown_voids, report["follow_bounds"])
                if banker_plays is not None:
                    _check_banker_declaration(decision, banker_plays, report["banker_declaration"], mem)
                exclusions = accepted_throw_forbidden(rnd, decision.seat, CARD_CODES)
                violations = sum(len(codes.intersection(rnd.hands[seat]))
                                 for seat, codes in exclusions.items())
                report["play_decisions"] += 1
                report["play_decisions_with_exclusions"] += any(exclusions.values())
                if violations:
                    report["truth_violating_decisions"] += 1
                    report["truth_forbidden_assignments"] += violations
                    if report["first_violation"] is None:
                        report["first_violation"] = decision.record["source_ref"]
            if rnd.phase != "round_end":
                raise ValueError(f"{plays[-1]['source_ref']}: truncated mirror")
            report["rounds"] += 1
    if (check_pair_witnesses
            and report["pair_witness"]["play_decisions"] != manifest["counts"]["decisions"]):
        raise ValueError("pair witness replay total disagrees with the trajectory manifest")
    if (report["rounds"] != manifest["rounds"]
            or report["play_decisions"] != manifest["counts"]["decisions"]):
        raise ValueError("replay totals disagree with the trajectory manifest")
    return report


def _verify_producer_head(expected):
    checkout = Path(__file__).resolve().parents[2]
    if Path(shengji.__file__).resolve() != checkout / "server/shengji/__init__.py":
        raise ValueError("audit and replay code must come from the same checkout")
    git = ["git", "-C", str(checkout)]
    if re.fullmatch(r"[0-9a-f]{40}", expected) is None or subprocess.check_output(
        [*git, "rev-parse", "HEAD"], text=True
    ).strip() != expected:
        raise ValueError("audit checkout differs from the expected producer head")
    if subprocess.check_output([*git, "status", "--porcelain"], text=True):
        raise ValueError("audit checkout has local changes")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store", type=Path)
    parser.add_argument("--manifest-sha256", required=True,
                        help="manifest digest from the accepted trajectory leg seal")
    parser.add_argument("--producer-head", help="full Git commit of the reviewed audit checkout")
    parser.add_argument("--check-refusals", action="store_true",
                        help="also validate the refusal ledger and replay its engine constraints")
    parser.add_argument("--check-banker-declarations", action="store_true",
                        help="also check banker declarations against the true hand and burial")
    parser.add_argument("--check-follow-bounds", action="store_true",
                        help="check public void, pair and tractor bounds against true opponent hands")
    parser.add_argument("--check-pair-witnesses", action="store_true",
                        help="check unique refused-pair pins against the true residual copies")
    parser.add_argument("--check-accepted-bounds", action="store_true",
                        help="check accepted-throw copy bounds and tractor clauses against true hands and replay")
    parser.add_argument("--check-refusal-clauses", action="store_true",
                        help="check forced-single and forced-pair clauses against true hands and engine replay")
    parser.add_argument("--locate-replay-refusal", nargs=2, type=int, metavar=("START", "COUNT"),
                        help="check replay only for a pinned cluster span and report its first refusal")
    parser.add_argument("--historical-r55-tree", type=Path,
                        help="replay a pinned R55 manifest under the rules of its exact producer")
    args = parser.parse_args(argv)
    if args.locate_replay_refusal is not None and any((
        args.check_refusals, args.check_banker_declarations, args.check_follow_bounds,
        args.check_pair_witnesses, args.check_accepted_bounds, args.check_refusal_clauses,
    )):
        parser.error("replay diagnostics cannot be combined with audit checks")
    try:
        if args.producer_head is not None:
            _verify_producer_head(args.producer_head)
        if args.locate_replay_refusal is not None:
            result = locate_replay_refusal(args.store, args.manifest_sha256, *args.locate_replay_refusal,
                                           historical_tree=args.historical_r55_tree)
            print(json.dumps(result, sort_keys=True))
            return 0
        report = audit_store(args.store, args.manifest_sha256, check_refusals=args.check_refusals,
                             check_banker_declarations=args.check_banker_declarations,
                             check_follow_bounds=args.check_follow_bounds,
                             check_pair_witnesses=args.check_pair_witnesses,
                             check_accepted_bounds=args.check_accepted_bounds,
                             check_refusal_clauses=args.check_refusal_clauses,
                             historical_tree=args.historical_r55_tree)
    except (IllegalPlay, KeyError, OSError, subprocess.CalledProcessError, TypeError, ValueError) as exc:
        parser.exit(2, f"REFUSED: {exc}\n")
    if args.producer_head is not None:
        report["producer_head"] = args.producer_head
    print(json.dumps(report, sort_keys=True))
    pair_witnesses = report.get("pair_witness", {})
    refusal_clauses = report.get("refusal_clauses", {})
    return int(bool(report.get("accepted_bounds", {}).get("oracle_mismatches") or
                    report.get("accepted_bounds", {}).get("truth_exclusions") or
                    refusal_clauses.get("oracle_mismatches") or
                    refusal_clauses.get("truth_exclusions") or
                    report["truth_violating_decisions"] or
                    report.get("refusal_replay", {}).get("failed_engine_checks") or
                    report.get("follow_bounds", {}).get("truth_violating_decisions") or
                    pair_witnesses.get("truth_violating_decisions") or
                    pair_witnesses.get("base_truth_violating_decisions") or
                    report.get("banker_declaration", {}).get("truth_violating_decisions")))


if __name__ == "__main__":
    raise SystemExit(main())
