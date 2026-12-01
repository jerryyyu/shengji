"""Validate and summarize the paired R55 stack without retaining the full round logs."""
from array import array
from collections import Counter, defaultdict

import arms
import readout
from dev.r55stack import stack_round


def analyze(records, *, first_seed, deals, names, kind, rehearsal, arm=arms.STACK_ARM):
    if arm not in arms.STACK_ARMS:
        raise ValueError("wrong stack arm")
    expected_seed, reserved = arms.reservation(arm, kind)
    if (rehearsal != (kind == "capacity") or first_seed != expected_seed or names != arms.expected_names(arm)
            or not 1 <= deals <= reserved or (deals < reserved and not rehearsal)):
        raise ValueError("wrong stack reservation, names or count")
    served_belief = arm == arms.REDUCED_STACK_ARM
    options = {"faithful_exploiter": False} if served_belief else {}
    times = {side: defaultdict(lambda: array("d")) for side in readout.SIDES}
    counts = {side: defaultdict(Counter) for side in readout.SIDES}
    cohort_counts = {side: Counter() for side in readout.SIDES}
    levels, points = [], []
    every = 0
    for seed, record in records:
        if seed != first_seed + len(levels) or len(levels) >= deals:
            raise ValueError("out-of-sequence stack seed")
        try:
            check, rows = readout.validate_mirrors(
                {seed: record}, arm=arm, kind=kind, seed0=seed, deals=1, names=names,
                sites={"bury", "declare"}, suffix=None, play_cap=arms.PLAY_CAP_SECONDS,
                cohort_counts=cohort_counts)
            if rows is None:
                return dict(verdict="DEV_INVALID", validity=check, seed=seed)
            for _, row in rows:
                diagnostics = stack_round.validate_diagnostics(row, seed, first_seed, **options)
                for side in readout.SIDES:
                    for stage, samples in diagnostics[side]["seconds"].items():
                        times[side][stage].extend(samples)
                    for field in ("abandoned", "fallbacks"):
                        counts[side][field].update(diagnostics[side][field])
                    if served_belief:
                        counts[side]["belief_sampling"].update(diagnostics[side]["belief_sampling"])
                    if counts[side]["abandoned"]["declare"] or any(counts[side]["fallbacks"].values()):
                        raise ValueError(f"{side}: declaration abandon or fallback")
                every += sum(call["expected_gate"] == "every" for call in row["declare_details"])
            levels.append(sum(row["ex_levels"] for _, row in rows) / 2)
            points.append(sum(row["ex_attacker_points_signed"] for _, row in rows) / 2)
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            return dict(verdict="DEV_INVALID", seed=seed, reason=str(exc))
    if len(levels) != deals or not every:
        return dict(verdict="DEV_INVALID", reason="incomplete reservation or no fixed-banker gate calls")
    faults = readout.va.arm_fault_ceilings(cohort_counts, readout.CEILINGS, arms=readout.SIDES)
    if faults["verdict"] != readout.va.VALID:
        return dict(verdict="DEV_INVALID", validity=faults)
    report = dict(valid=True, fault_ceilings=faults, names=names, deals=deals, every_calls=every, counts=counts,
                  timing={s: {k: readout.latency(v) for k, v in stages.items()} for s, stages in times.items()})
    if rehearsal:
        return dict(report, verdict="REHEARSAL_VALID")
    level_result = readout.boot(levels)
    if kind == "confirmation":
        bar = dict(mean=readout.CONFIRM_BAR_MEAN, lb95_two_sided=readout.CONFIRM_BAR_LB95)
        passed = level_result["mean"] >= bar["mean"] and level_result["ci95"][0] > bar["lb95_two_sided"]
    else:
        bar = dict(mean=readout.SCREEN_BAR_MEAN, lb80=readout.SCREEN_BAR_LB80)
        passed = level_result["mean"] >= bar["mean"] and level_result["lb80"] > bar["lb80"]
    return dict(report, verdict="PASS" if passed else "FAIL",
                outcome=dict(levels=level_result, points=readout.boot(points)),
                bar=bar)
