"""Replay the fixed held-out declaration snapshots with paired prefixes of W64."""
from __future__ import annotations

import argparse
from collections import defaultdict
from functools import partial
from hashlib import sha256
import json
import math
from pathlib import Path
from time import perf_counter

from shengji import releases
from shengji.engine import fast, rules_profile
from shengji.luna.atomic_io import publish_exclusive_bytes

from .bot import wrap_with_fast_declare
from .declare_duel import _bd64_baseline
from .denoised_fit import MIN_CALLS, REGRET_CEILING, load_reference
from .distill_pilot import COUNT, SHARD, collect_shard, registered_window, validate_window
from .distill_teacher import teacher_row
from .hybrid_panel import HybridSweep
from .screen import arm_config
from .teacher_repeatability import read_sealed_shards

ARMS = ("w16", "w32", "two_stage")
SHARDS = range(COUNT // SHARD)
MIN_EARLY_SHARE = 0.50


class WidthSide:
    def __init__(self, side, arm):
        self.side = side
        self.arm = arm

    def make(self, seed):
        bot = self.side.make(seed)
        if self.arm == "two_stage":
            return wrap_with_fast_declare(bot, arm_config("early_stop_w16"))
        bot.value_declare_worlds = int(self.arm[1:])
        return bot


def score_for(arm):
    adaptive = arm == "two_stage"
    score = partial(teacher_row, worlds=64 if adaptive else int(arm[1:]), adaptive=adaptive)

    def timed(*args, **kwargs):
        started = perf_counter()
        result = score(*args, **kwargs)
        if result is not None:
            result["seconds"] = perf_counter() - started
        return result

    return timed


def _metrics(rows):
    count = len(rows)
    if not count:
        raise ValueError("no paired width admissions")
    agreed = sum(agree for agree, _ in rows)
    return dict(admitted=count, agreed=agreed, agreement=agreed / count,
                mean_positive_w64_regret=sum(delta for _, delta in rows) / count)


def _regret(row, choice):
    cards = [option["cards"] for option in row["candidates"]]
    a, b = cards.index(row["choice"]), cards.index(choice)
    values = row["values"]
    if len(values) != len(cards) or not all(map(math.isfinite, values)):
        raise ValueError("invalid W64 reference scores")
    return a == b, max(0.0, values[a] - values[b])


def heuristic_reference(rows):
    return _metrics([_regret(row, row["candidates"][0]["cards"]) for row in rows])


def compare(reference, replay, arm, *, model_sha, seed0, hybrid=None):
    groups = defaultdict(list)
    early = continued = saved_continued = 0
    seconds = []
    for shard, left, right in zip(SHARDS, reference, replay, strict=True):
        first = seed0 + shard * SHARD
        for packet in (left, right):
            if ((packet["kind"], packet["shard"], packet["model_sha"]) != ("panel", shard, model_sha)
                    or [deal["seed"] for deal in packet["deals"]] != list(range(first, first + SHARD))):
                raise ValueError("incorrect held-out shard identity or reservation")
        for base, alt in zip(left["deals"], right["deals"], strict=True):
            if base["key"] != alt["key"]:
                raise ValueError("width replay differs from the held-out deal")
            for row_index, (old, new) in enumerate(zip(base["rows"], alt["rows"], strict=True)):
                if (old["actor"], old["candidates"]) != (new["actor"], new["candidates"]):
                    raise ValueError("width replay differs from the held-out actor ballot")
                cards = [option["cards"] for option in old["candidates"]]
                phase = "final" if old["actor"]["final"] else "deal"
                width_result = _regret(old, new["choice"])
                groups[f"{phase}:{len(cards)}"].append(width_result)
                elapsed = new["seconds"]
                if not math.isfinite(elapsed) or elapsed < 0:
                    raise ValueError("invalid declaration timing")
                seconds.append(elapsed)
                if hybrid is not None:
                    hybrid.observe(old, new, width_result, seed=base["seed"], row_index=row_index)
                if arm == "two_stage":
                    if new["completed"] == 16:
                        early += 1
                    else:
                        continued += 1
                        saved_continued += 64 * len(cards) - new["scored_positions"]

    rows = [row for group in groups.values() for row in group]
    result = _metrics(rows)
    result["by_phase_and_candidates"] = {key: _metrics(values) for key, values in sorted(groups.items())}
    ordered = sorted(seconds)
    result["local_seconds_p99"] = ordered[math.ceil(0.99 * len(ordered)) - 1]
    result["passed"] = result["admitted"] >= MIN_CALLS and result["mean_positive_w64_regret"] <= REGRET_CEILING
    if arm == "two_stage":
        share = early / result["admitted"]
        result.update(early_stopped=early, early_stop_share=share, continued=continued,
                      continued_positions_saved=saved_continued)
        result["passed"] &= share >= MIN_EARLY_SHARE and continued > 0 and saved_continued > 0
    if hybrid is not None:
        result["hybrid"] = hybrid.report()
    return result


def main():
    from dev.s175.screen_duel import duel

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rt5-pair", type=Path, required=True)
    parser.add_argument("--packages", type=Path, action="append", required=True)
    parser.add_argument("--panel-dir", type=Path, required=True)
    parser.add_argument("--panel-manifest", type=Path, required=True)
    parser.add_argument("--panel-sha", required=True)
    parser.add_argument("--arm", choices=(*ARMS, "heuristic"), required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--hold", type=Path, action="append", required=True)
    parser.add_argument("--hybrid-student", type=Path)
    parser.add_argument("--hybrid-student-sha")
    parser.add_argument("--student-fly-p99", type=float, help="measured seconds per admitted decision")
    parser.add_argument("--width-fly-scale", type=float, help="Fly/Mini timing calibration for this width")
    args = parser.parse_args()
    hybrid_args = (args.hybrid_student, args.hybrid_student_sha, args.student_fly_p99, args.width_fly_scale)
    hybrid_requested = any(value is not None for value in hybrid_args)
    if hybrid_requested and (args.arm not in ("w16", "w32") or any(value is None for value in hybrid_args)):
        parser.error("hybrid sweep requires W16 or W32 and all student and timing inputs")
    tape = args.report.with_suffix(args.report.suffix + ".ballots.jsonl")
    if args.report.exists() or args.report.is_symlink():
        parser.error("report already exists")
    if hybrid_requested and (tape.exists() or tape.is_symlink()):
        parser.error("hybrid ballot tape already exists")
    if not fast.activate() or rules_profile.active() != rules_profile.DEFAULT:
        parser.error("compiled engine and default rules profile required")
    def hold_guard():
        if any(path.exists() or path.is_symlink() for path in args.hold):
            raise ValueError("HOLD on held-out declaration panel")

    hold_guard()
    sealed = read_sealed_shards(args.panel_dir, args.panel_manifest, args.panel_sha, "panel", SHARDS)
    teacher = _bd64_baseline(args.packages, args.rt5_pair)
    trunk = teacher.make(0).unified_value_model
    model_sha = trunk.package_sha256
    hybrid = None
    if hybrid_requested:
        head = load_reference(args.hybrid_student, args.hybrid_student_sha, model_sha)
        hybrid = HybridSweep(trunk, head, student_fly_p99=args.student_fly_p99,
                             width_fly_scale=args.width_fly_scale)
    _, rows = validate_window(sealed, "panel", model_sha)
    heuristic = heuristic_reference(rows)
    if args.arm == "heuristic":
        report = dict(arm=args.arm, model_sha=model_sha, panel_manifest_sha=args.panel_sha,
                      invalid=0, **heuristic)
        hold_guard()
        publish_exclusive_bytes(args.report, (json.dumps(report, allow_nan=False) + "\n").encode())
        return
    manifest = releases.load(55)
    paths = {}
    for directory in args.packages:
        paths.update(releases.package_paths(manifest, directory))
    incumbent = duel.Side(releases.local_env(manifest, paths))
    side = WidthSide(teacher, args.arm)
    score = score_for(args.arm)
    def replay():
        for shard in SHARDS:
            hold_guard()
            packet = collect_shard("panel", shard, side, incumbent, model_sha, score=score)
            yield json.loads(json.dumps(packet))
            print(f"{args.arm}: shard {shard + 1}/{len(SHARDS)} matched", flush=True)

    report = compare(sealed, replay(), args.arm, model_sha=model_sha, seed0=registered_window("panel"), hybrid=hybrid)
    if hybrid is not None:
        evidence = "".join(json.dumps(row, allow_nan=False) + "\n" for row in hybrid.rows).encode()
        hold_guard()
        publish_exclusive_bytes(tape, evidence)
        report["hybrid"].update(student_report_sha256=args.hybrid_student_sha,
                                ballot_tape=tape.name, ballot_tape_sha256=sha256(evidence).hexdigest())
    report.update(arm=args.arm, model_sha=model_sha, panel_manifest_sha=args.panel_sha,
                  regret_ceiling=REGRET_CEILING, invalid=0, r55_heuristic=heuristic)
    hold_guard()
    publish_exclusive_bytes(args.report, (json.dumps(report, allow_nan=False) + "\n").encode())


if __name__ == "__main__":
    main()
