"""Compare completed, saved student strength and isolated Fly timing reports."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path

import rt5_udv_cohort as cohort
import rt5_udv_student_room as student

MIN_STRENGTH_DEALS = 3920
MIN_STRENGTH_LB95 = -0.010
MAX_PLAY_FAULT_SHARE = 0.0001
MIN_TIMED_ADMISSIONS = 1000


def _saved(root, identity, receipt_sha=None):
    path = root / "readout/receipt.json"
    raw = (cohort._bytes(path, cohort.META_BYTES) if receipt_sha is None
           else cohort._sealed(path, cohort.META_BYTES, receipt_sha))
    receipt = json.loads(raw)
    if receipt.get("status") != "complete" or receipt.get("identity") != identity:
        raise ValueError("saved result belongs to a different run or reader")
    return json.loads(cohort._sealed(root / "readout/result.json", cohort.META_BYTES,
                                     receipt["result_sha256"]))


def _strength(root, plan_sha, terminal_sha, student_sha, transfer=None, *, joint_loader_sha=None):
    origin, receipt_sha = (str(root), None) if transfer is None else transfer
    if transfer is not None:
        origin_path = Path(origin)
        if not origin_path.is_absolute() or str(origin_path) != origin or ".." in origin_path.parts:
            raise ValueError("expected the original absolute Ultra claim path")
        if receipt_sha is None:
            raise ValueError("transported strength evidence requires the original receipt seal")
    plan = json.loads(cohort._sealed(root / "reservation.json", cohort.META_BYTES, plan_sha))
    terminal = json.loads(cohort._sealed(root / "terminal.json", cohort.META_BYTES, terminal_sha))
    if (plan["root"] != origin or plan.get("student", {}).get("report_sha256") != student_sha
            or terminal.get("status") != "LANE DONE" or terminal.get("reservation_sha256") != plan_sha):
        raise ValueError("strength reservation or terminal differs from the selected student")
    spec = plan["student"]
    if (("joint_artifacts" in spec) != (joint_loader_sha is not None)
            or (joint_loader_sha is not None
                and spec.get("source_sha256", {}).get("joint_candidate") != joint_loader_sha)):
        raise ValueError("strength reservation differs from the joint candidate loader")
    result = _saved(root, dict(root=origin, reservation_sha256=plan_sha,
                               terminal_sha256=terminal_sha, reader=plan["reader"]), receipt_sha)
    interval = result.get("paired_delta")
    bar = plan["bar"]
    if result.get("bar") != bar or (interval is not None and interval.get("n") != plan["deals"]):
        raise ValueError("strength report differs from its full paired reservation")
    vs_r56 = result.get("vs_r56")
    if (joint_loader_sha is not None or student_sha == student.NOMINATED_STUDENT_SHA256) and (
            spec.get("include_r56") is not True
            or not isinstance(vs_r56, dict) or vs_r56.get("paired_delta", {}).get("n") != plan["deals"]):
        raise ValueError("strength report lacks the reserved paired R56 contrast")
    passed = (plan["deals"] >= MIN_STRENGTH_DEALS
              and result.get("verdict") == "PASS" and interval is not None
              and interval["ci95"][0] > MIN_STRENGTH_LB95
              and bar["lb95_min"] >= MIN_STRENGTH_LB95
              and 0 <= bar["max_play_fault_share"] <= MAX_PLAY_FAULT_SHARE)
    return dict(passed=passed, paired_delta=interval, work=result["work"], reservation_sha256=plan_sha,
                deals=plan["deals"], vs_r56=vs_r56)


def _timing(root, plan_sha, student_sha, *, joint_loader_sha=None):
    plan = json.loads(cohort._sealed(root / "plan.json", cohort.META_BYTES, plan_sha))
    if plan.get("mode") != "student" or plan.get("student_sha256") != student_sha:
        raise ValueError("Fly reservation differs from the selected student")
    if plan.get("joint_candidate_sha256") != joint_loader_sha:
        raise ValueError("Fly reservation differs from the joint candidate loader")
    result = _saved(root, dict(root=str(root), cohort_sha256=plan_sha, reader=plan["reader"]))
    if (result.get("mode") != "student" or result.get("cohort_sha256") != plan_sha
            or result.get("deals") != plan["count"]):
        raise ValueError("Fly report differs from its full paired reservation")
    arms = result["timing"]
    if set(arms) != set(student.ARMS):
        raise ValueError("Fly result lacks the paired student, incumbent and full W64 arms")
    rounds = 2 * plan["count"]
    sample_counts = dict(declare_total=rounds, longest_gap=rounds, deal_total=rounds, card_gap=99 * rounds)
    for arm in arms.values():
        for metric in ("admitted", *sample_counts):
            value = arm[metric]
            if (type(value["n"]) is not int or value["n"] < 1
                    or (metric in sample_counts and value["n"] != sample_counts[metric])
                    or not math.isfinite(value["p99"]) or value["p99"] < 0):
                raise ValueError(f"invalid paired Fly metric {metric}")
    candidate = arms[student.STUDENT_ARM]
    incumbent = arms["incumbent"]
    admissions = candidate["admitted"]
    pace_metrics = ("card_gap", "longest_gap", "deal_total")
    measured_pace_ok = (all(candidate[key]["p99"] <= incumbent[key]["p99"] for key in pace_metrics)
                        and candidate["longest_gap"]["p99"] <= cohort.room.CARD_GAP_SECONDS)
    planned = [shard["machine"] for shard in plan["shards"]]
    witnessed = [entry["machine"] for entry in result["timing_cpu_evidence"]]
    choice_comparisons = {key: result[key] for key in ("agreement_vs_full_w64", "agreement_vs_incumbent")}
    for agreement in choice_comparisons.values():
        if (set(agreement) != {"matched", "changed", "unmatched"}
                or any(type(count) is not int or count < 0 for count in agreement.values())
                or agreement["changed"] > agreement["matched"]):
            raise ValueError("invalid paired Fly decision agreement")
    faults = result["faults"]
    incumbent_release = 56 if joint_loader_sha is not None else 55
    pace_key = f"keeps_r{incumbent_release}_deal_pace"
    passed = (bool(planned) and planned == witnessed and result.get("diagnostic_only") is False
              and result.get("clears_150ms") is True and result.get(pace_key) is True
              and admissions["n"] >= MIN_TIMED_ADMISSIONS and admissions["p99"] <= cohort.room.TARGET_SECONDS
              and measured_pace_ok and all(value["matched"] > 0 for value in choice_comparisons.values())
              and faults == dict(incomplete=0, fallbacks=0, abandons=0))
    return dict(passed=passed, timing=arms, comparisons=choice_comparisons, faults=faults,
                cohort_sha256=plan_sha, deals=plan["count"], incumbent_release=incumbent_release)


def compare(pilot, student_sha, strength_root, strength_plan_sha, strength_terminal_sha,
            timing_root, timing_plan_sha, *, strength_transfer=None, joint_artifacts=None):
    for root in (strength_root, timing_root):
        cohort._hold(root)
    student.load_candidate(pilot, student_sha, joint_artifacts)
    joint_loader_sha = None
    if joint_artifacts is not None:
        from dev.bd_declare_speed import joint_candidate

        joint_loader_sha = sha256(Path(joint_candidate.__file__).read_bytes()).hexdigest()
    strength = _strength(strength_root, strength_plan_sha, strength_terminal_sha, student_sha, strength_transfer,
                         joint_loader_sha=joint_loader_sha)
    timing = _timing(timing_root, timing_plan_sha, student_sha, joint_loader_sha=joint_loader_sha)
    for root in (strength_root, timing_root):
        cohort._hold(root)
    return dict(student_sha256=student_sha, passes_strength_and_fly=strength["passed"] and timing["passed"],
                strength=strength, fly=timing)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, required=True)
    parser.add_argument("--pilot-sha256", required=True)
    parser.add_argument("--joint-artifacts", nargs=2, type=Path, metavar=("PACKAGE", "HEAD"))
    parser.add_argument("--strength-root", type=Path, required=True)
    parser.add_argument("--strength-plan-sha256", required=True)
    parser.add_argument("--strength-terminal-sha256", required=True)
    parser.add_argument("--strength-transfer", nargs=2, metavar=("ORIGINAL_ROOT", "RECEIPT_SHA256"),
                        help="verify a summary-only copy of the sealed Ultra readout")
    parser.add_argument("--timing-root", type=Path, required=True)
    parser.add_argument("--timing-plan-sha256", required=True)
    args = parser.parse_args()
    report = compare(args.pilot.absolute(), args.pilot_sha256, args.strength_root.absolute(),
                     args.strength_plan_sha256, args.strength_terminal_sha256,
                     args.timing_root.absolute(), args.timing_plan_sha256, strength_transfer=args.strength_transfer,
                     joint_artifacts=args.joint_artifacts)
    print(json.dumps(report, allow_nan=False))
    raise SystemExit(0 if report["passes_strength_and_fly"] else 1)
