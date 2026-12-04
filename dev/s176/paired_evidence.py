"""Validate saved capacity-search comparisons for named roots.

With a pinned schedule, reconcile every requested root before attributing moves.
Legacy comparison tapes describe only the rows supplied. Base belief-draw
latencies use the same comparable roots on both arms and retain coverage
counts when a tape omits timing. They describe the tested host and load.
"""

import argparse
from collections import Counter
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re

import numpy as np

from dev.s176.capacity_search import _DEADLINE_FLAGS, _DEADLINE_STAGES, _FORCED_PLAYS

_ARMS = ("recorded", "control", "capacity")
_REJECTIONS = {"history_cap_rejected", "history_rejections", "history_throw_rejections", "refusal_rejections"}
_PADDING = {
    "history_fill_worlds_all_draws": "legacy_filled_worlds",
    "history_unchecked_worlds_all_draws": "unchecked_worlds",
    "history_solver_worlds_all_draws": "solver_worlds",
    "history_resampled_worlds": "last_draw_resampled_worlds",
}


def _count(value, field):
    if type(value) is not int or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _bool(value, field):
    if type(value) is not bool:
        raise ValueError(f"{field} must be boolean")
    return value


def _cards(cards):
    return isinstance(cards, list) and bool(cards) and all(isinstance(card, str) and card for card in cards)


def _seed(value, field):
    if _count(value, field) >= 1 << 63:
        raise ValueError(f"{field} exceeds the proposal seed width")
    return value


def _validate_ballot_play(arm, name):
    played = Counter(arm["played"])
    admitted = [Counter(cards) for cards in arm["admitted"]]
    if played in admitted:
        return False
    # The served lead can replace a doomed throw with its forced component.
    for flag, from_key, to_key in _FORCED_PLAYS:
        before, after = arm.get(from_key), arm.get(to_key)
        if arm.get(flag) is True and isinstance(before, str) and isinstance(after, str):
            throw = Counter(before.split())
            if throw in admitted and Counter(after.split()) == played and played < throw:
                return True
    raise ValueError(f"{name} played outside its admitted ballot without a verified forced component")


def _check_arm(arm, name):
    complete = _bool(arm["work_complete"], f"{name} completion")
    _bool(arm["deadline_hit"], f"{name} deadline")
    seconds = arm["seconds"]
    if type(seconds) not in (float, int) or not isfinite(seconds) or seconds < 0:
        raise ValueError(f"{name} elapsed seconds must be finite and nonnegative")
    if "belief_ms" in arm:
        belief_ms = arm["belief_ms"]
        if type(belief_ms) not in (float, int) or not isfinite(belief_ms) or belief_ms < 0:
            raise ValueError(f"{name} belief milliseconds must be finite and nonnegative")
    if not _cards(arm["played"]):
        raise ValueError(f"{name} has an invalid played action")
    if complete or "admitted" in arm:
        if not isinstance(arm.get("admitted"), list) or not arm["admitted"] or not all(map(_cards, arm["admitted"])):
            raise ValueError(f"{name} has no valid admitted ballot")
    override = _validate_ballot_play(arm, name) if complete else False
    reasons = arm["deadline_reasons"]
    if (not isinstance(reasons, dict) or reasons.keys() - set(_DEADLINE_STAGES)
            or not all(isinstance(reason, str) and reason for reason in reasons.values())):
        raise ValueError(f"{name} has invalid stage abandonments")
    for flag in _DEADLINE_FLAGS:
        if arm.get(flag) is not None:
            _bool(arm[flag], f"{name} {flag}")
    for field in ("worlds", "history_valid_worlds", "history_solver_worlds", "history_proposal_worlds",
                  "exact_follow_completed_count", "exact_follow_skipped_count"):
        if field in arm:
            _count(arm[field], f"{name} {field}")
    completed = arm.get("exact_follow_completed_count")
    available = arm.get("history_valid_worlds") if "history_solver_worlds" in arm else arm.get("worlds")
    partial_follow = (completed is not None and available is not None and completed < available
                      and not reasons.get("exact_follow_abandoned"))
    timeout = (partial_follow or arm.get("reason") == "budget" or any(arm.get(flag) for flag in _DEADLINE_FLAGS)
               or any(reason in ("budget", "soft_budget", "hard_budget", "leaf_deadline") for reason in reasons.values())
               or bool(arm.get("exact_follow_skipped_count"))
               or "skipped_budget" in (arm.get("exact_lead_status"), arm.get("lead_confirm_status")))
    if timeout and not arm["deadline_hit"]:
        raise ValueError(f"{name} hid a deadline")
    if complete and (arm.get("reason") or arm.get("error_stage")):
        raise ValueError(f"{name} reports a fault on a complete arm")
    if name != "recorded":
        checked = arm["snapshot_match"]
        if checked is not True and (checked is not None or complete):
            raise ValueError(f"{name} failed to verify its snapshot")
        if arm["seed"] is not None:
            _seed(arm["seed"], f"{name} seed")
        if checked is True and arm["seed"] is None:
            raise ValueError(f"{name} matched a snapshot without a seed")
        budget, leaf_ms = arm["serving_budget_seconds"], arm["leaf_greedy_deadline_ms"]
        if type(budget) not in (int, float) or not isfinite(budget) or budget <= 0:
            raise ValueError(f"{name} is missing its serving budget")
        _count(leaf_ms, f"{name} leaf deadline")
    for field in ("belief_fallback", "belief_fallback_any", *_PADDING):
        if field in arm:
            _count(arm[field], f"{name} {field}")
    if complete and (not arm.get("worlds") or "history_fill_worlds_all_draws" not in arm):
        raise ValueError(f"{name} completed without delivered worlds and its fill counters")
    return override


def _check_draws(draws, capacity, limit):
    if not isinstance(draws, list) or (not draws and capacity["work_complete"]):
        raise ValueError("complete capacity arm requires draw evidence")
    for i, row in enumerate(draws):
        requested, accepted, attempts, shortfall = (_count(row[key], f"draw {key}")
                                                    for key in ("requested", "accepted", "attempts", "shortfall"))
        rejects = row["rejections"]
        if not isinstance(rejects, dict) or rejects.keys() - _REJECTIONS:
            raise ValueError("invalid capacity rejection counters")
        rejected = sum(_count(value, f"draw {reason}") for reason, value in rejects.items())
        if not requested or accepted + shortfall != requested or accepted + rejected != attempts:
            raise ValueError("capacity draw counts do not conserve evidence")
        if limit is not None and (attempts > limit or (shortfall and attempts != limit)):
            raise ValueError("capacity draw disagrees with its attempt cap")
        if shortfall and i != len(draws) - 1:
            raise ValueError("capacity draw continued after a shortfall")
        _seed(row["seed"], "draw seed")
    delivered = sum(draw["accepted"] for draw in draws)
    if capacity["work_complete"] and delivered < capacity["worlds"]:
        raise ValueError("capacity scored more worlds than it accepted")
    if any(capacity.get(field, 0) > delivered for field in ("history_valid_worlds", "history_proposal_worlds")):
        raise ValueError("capacity evidence exceeds accepted worlds")
    if ("history_valid_worlds" in capacity and "history_proposal_worlds" in capacity
            and capacity["history_valid_worlds"] != capacity["history_proposal_worlds"]):
        raise ValueError("capacity validation and independent proposal counts differ")
    if draws and draws[0]["seed"] != capacity["seed"]:
        raise ValueError("first draw seed differs from the capacity replay seed")
    short = bool(draws and draws[-1]["shortfall"])
    if capacity.get("error_stage") == "capacity_shortfall" and not short:
        raise ValueError("capacity shortfall is missing its draw counters")
    if short and capacity["work_complete"] and not (capacity["deadline_hit"] or capacity["deadline_reasons"]):
        raise ValueError("clean capacity completion contains a draw shortfall")
    if any(capacity.get(field) for field in
           ("belief_fallback", "belief_fallback_any", "history_solver_worlds", *_PADDING)):
        raise ValueError("independent capacity arm reports fallback, fill, or padding")
    return short


def _root(row):
    room = row["room"]
    if not isinstance(room, str) or not room.strip() or room != room.strip():
        raise ValueError("invalid comparison room")
    return room, _count(row["round"], "round"), _count(row["ply"], "ply")


def _summarize(rows):
    arms = {name: Counter() for name in _ARMS}
    draw_counts = Counter(dict.fromkeys(("requested", "accepted", "rejected", "attempts", "shortfall",
                                         "batches", "zero_acceptance_batches", "partial_batches"), 0))
    rejections, comparisons = Counter(), Counter()
    belief_timings = []
    seen = set()
    for row in rows:
        root = _root(row)
        if root in seen:
            raise ValueError(f"duplicate comparison root {root}")
        seen.add(root)
        overrides = {name: _check_arm(row[name], name) for name in _ARMS}
        original, control, capacity = (row[name] for name in _ARMS)
        if (control["serving_budget_seconds"], control["leaf_greedy_deadline_ms"]) != (
                capacity["serving_budget_seconds"], capacity["leaf_greedy_deadline_ms"]):
            raise ValueError("comparison arms use different deadlines")
        seeds = [arm["seed"] for arm in (control, capacity) if arm["seed"] is not None]
        if "belief_seed" in original:
            seeds.append(_seed(original["belief_seed"], "recorded seed"))
        if len(set(seeds)) > 1:
            raise ValueError("comparison arms use different first proposal seeds")
        limit = _count(row["max_attempts"], "attempt cap") if "max_attempts" in row else None
        short = _check_draws(row["draws"], capacity, limit)
        for draw in row["draws"]:
            for field in ("requested", "accepted", "attempts", "shortfall"):
                draw_counts[field] += draw[field]
            rejections.update(draw["rejections"])
            draw_counts["rejected"] += sum(draw["rejections"].values())
            draw_counts["batches"] += 1
            draw_counts["zero_acceptance_batches"] += not draw["accepted"]
            draw_counts["partial_batches"] += bool(draw["accepted"] and draw["shortfall"])
        draw_counts["roots_without_draw_counts"] += not row["draws"]

        for name in _ARMS:
            arm = row[name]
            counts = arms[name]
            counts["completed"] += arm["work_complete"]
            counts["incomplete"] += not arm["work_complete"]
            counts["deadline_hits"] += arm["deadline_hit"]
            counts["stage_abandonments"] += bool(arm["deadline_reasons"])
            counts["off_ballot_forced_plays"] += overrides[name]
            if name != "recorded":
                counts["snapshot_unavailable_roots"] += arm["snapshot_match"] is None
            counts["search_faults"] += (not arm["work_complete"] and arm.get("reason") != "budget"
                                       and arm.get("error_stage") != "capacity_shortfall")
            counts["belief_fallbacks"] += bool(arm.get("belief_fallback") or arm.get("belief_fallback_any"))
            counts["legacy_fill_roots"] += bool(arm.get("history_fill_worlds_all_draws"))
            counts["degraded_draw_roots"] += any(arm.get(field) for field in
                                                 ("belief_fallback", "belief_fallback_any", *_PADDING))
            for source, metric in _PADDING.items():
                if source in arm:
                    counts[metric] += arm[source]
                    counts[f"{metric}_reported_roots"] += 1

        control_matches = control["played"] == original["played"] and control.get("admitted") == original.get("admitted")
        if _bool(row["control_matches_recorded"], "control match") != control_matches:
            raise ValueError("control-match flag disagrees with measured play or admission")
        if (not control_matches and all(arm["work_complete"] and not arm["deadline_hit"] for arm in (original, control))):
            raise ValueError("completed served control differs from the recording")
        comparable = (control_matches and not short and capacity.get("admitted") == control.get("admitted")
                      and all(arm["work_complete"] and not arm["deadline_hit"] and not arm["deadline_reasons"]
                              and not (arm.get("belief_fallback") or arm.get("belief_fallback_any"))
                              for arm in (original, control, capacity)))
        changed = sorted(control["played"]) != sorted(capacity["played"]) if comparable else None
        if _bool(row["comparable"], "comparable flag") != comparable or row["changed"] is not changed:
            raise ValueError("move attribution disagrees with validated comparison")
        comparisons["control_matches"] += control_matches
        comparisons["comparable"] += comparable
        comparisons["changed"] += changed is True
        comparisons["ineligible"] += not comparable
        comparisons["capacity_shortfall_roots"] += short
        if comparable and "belief_ms" in control and "belief_ms" in capacity:
            belief_timings.append((control["belief_ms"], capacity["belief_ms"]))

    if not seen:
        raise ValueError("no attempted comparison records")
    timing = dict(paired_roots=len(belief_timings),
                  comparable_without_both_timings=comparisons["comparable"] - len(belief_timings),
                  noncomparable_roots=comparisons["ineligible"],
                  control=None, capacity=None)
    if belief_timings:
        percentiles = (50, 90, 99)
        values = np.percentile(belief_timings, percentiles, axis=0)
        for index, arm in enumerate(("control", "capacity")):
            timing[arm] = dict(zip((f"p{q}" for q in percentiles), values[:, index].tolist(), strict=True))
    return dict(scope="supplied named roots", attempted=len(seen), arms=arms, comparisons=comparisons,
                capacity_draws=draw_counts, capacity_rejections=rejections, paired_belief_ms=timing)


def summarize(rows):
    """Read completed and incomplete rows without extrapolating to a population."""
    try:
        return _summarize(rows)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"invalid comparison record: {exc}") from exc


def summarize_schedule(schedule, digest, terminals):
    expected = {_root(root): root["max_attempts"] for root in schedule}
    seen = set()
    rows, faults = [], []
    counts = dict.fromkeys(("row", "exit", "timeout", "spawn_error", "invalid_output"), 0)
    execution = None
    for terminal in terminals:
        if not isinstance(terminal, dict):
            raise ValueError("invalid terminal record")
        status = terminal.get("status")
        fields = {"schedule_sha256", "room", "round", "ply", "max_attempts", "status",
                  "row" if status == "row" else "returncode"}
        if "execution_sha256" in terminal:
            fields.add("execution_sha256")
        current = terminal.get("execution_sha256")
        if "execution_sha256" in fields and (not isinstance(current, str) or not re.fullmatch(r"[0-9a-f]{64}", current)):
            raise ValueError("invalid execution SHA256")
        if not seen:
            execution = current
        elif execution != current:
            raise ValueError("mixed execution identities in scheduled tape")
        if not isinstance(status, str) or status not in counts or terminal.keys() != fields:
            raise ValueError("invalid terminal fields or status")
        root = _root(terminal)
        cap = _count(terminal["max_attempts"], "terminal attempt cap")
        if terminal["schedule_sha256"] != digest or expected.get(root) != cap:
            raise ValueError(f"terminal disagrees with pinned schedule at {root}")
        if root in seen:
            raise ValueError(f"duplicate terminal for {root}")
        seen.add(root)
        counts[status] += 1
        if status == "row":
            row = terminal["row"]
            if (not isinstance(row, dict) or not {"room", "round", "ply"} <= row.keys()
                    or _root(row) != root or _count(row.get("max_attempts"), "row attempt cap") != cap):
                raise ValueError(f"comparison row disagrees with terminal at {root}")
            rows.append(row)
        else:
            rc = terminal["returncode"]
            if status in ("exit", "invalid_output"):
                if type(rc) is not int or (rc == 0) != (status == "invalid_output"):
                    raise ValueError(f"invalid returncode for {status}")
            elif rc is not None:
                raise ValueError(f"unexpected returncode for {status}")
            faults.append({key: terminal[key] for key in ("room", "round", "ply", "status", "returncode")})
    missing = expected.keys() - seen
    if missing:
        raise ValueError(f"missing terminal for {len(missing)} scheduled roots, including {min(missing)}")
    report = dict(scope="scheduled named roots", scheduled_roots=len(expected), schedule_sha256=digest,
                  execution=counts, process_faults=len(faults), fault_roots=faults,
                  paired_evidence=summarize(rows) if rows else None)
    if execution is not None:
        report["execution_sha256"] = execution
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rows", type=Path, help="JSON Lines from the paired capacity-search CLI")
    parser.add_argument("--rows-sha256", required=True, help="pinned SHA-256 of the JSON Lines bytes")
    parser.add_argument("--schedule", type=Path, help="scheduled roots for a supervised execution tape")
    parser.add_argument("--schedule-sha256", help="pinned SHA-256 of the scheduled roots")
    args = parser.parse_args(argv)
    if (args.schedule is None) != (args.schedule_sha256 is None):
        parser.error("--schedule and --schedule-sha256 are required together")
    if re.fullmatch(r"[0-9a-f]{64}", args.rows_sha256) is None:
        parser.error("--rows-sha256 must be a lowercase SHA-256 digest")
    raw = args.rows.read_bytes()
    if sha256(raw).hexdigest() != args.rows_sha256:
        raise ValueError("comparison rows SHA-256 mismatch")
    lines = (line for line in raw.splitlines() if line.strip())
    if args.schedule is None:
        result = summarize(json.loads(line) for line in lines)
    else:
        from dev.s176.scheduled_replay import load_schedule, strict_json
        schedule = load_schedule(args.schedule, args.schedule_sha256)
        result = summarize_schedule(schedule, args.schedule_sha256, (strict_json(line) for line in lines))
    print(json.dumps(dict(result, rows_sha256=args.rows_sha256), sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
