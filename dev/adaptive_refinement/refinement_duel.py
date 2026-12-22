"""Capture and score pinned, rank-mixed DEV duel tapes for Adaptive Refinement vs the served release."""
from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable, Mapping, Sequence
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np

from dev.adaptive_refinement.bot import wrap_with_adaptive_refinement
from dev.adaptive_refinement.refinement import ARMS, SCHEMA, arm_config, validate_tape_identity
from dev.s175 import screen_duel
from dev.s198 import role_replacements as matched
from shengji import releases, seeds
from shengji.engine import fast, rules_profile
from shengji.engine.round import HAND_SIZE
from shengji.train.pv_search_policy import FALLBACK_SCHEMA, PVSearchBot, PVSearchBudgetExceeded
from shengji.train.seed_clearance import key_for_seed

BASELINE_RELEASE = 57
DEALS = 1_000
PLAY_CAP = 300
INVALID_EXIT = 5
MIN_MEAN = 0.015
MAX_P90_GAP = 0.5
#: A play timeout plays the served heuristic answer, so each side may have the same small share of them.  A belief
#: fallback stays at zero: the bot re-raises a budget expiry from its belief draw, so one always means another error.
FAULT_CEILINGS = {"play_fallback": screen_duel.REVISED_FAULT_SHARE, "belief_fallback": 0}
MAX_SIDE_PLAYS_PER_DEAL = 2 * 2 * HAND_SIZE  # two seats, two mirrors, at most one play per card
_TELEMETRY = (
    "decisions",
    "applied",
    "triggered",
    "winner_changed",
    "extra_worlds",
    "extra_evals",
    "cached_proposal_draws",
    "fallback_world_draws",
    "lead_confirm_attempted",
    "lead_confirm_completed",
    "lead_confirm_applied",
    "lead_confirm_independent_worlds",
    "soft_stops",
    "errors",
    "fallbacks",
)


class Candidate:
    def __init__(self, baseline: Any, arm: str) -> None:  # noqa: ANN401
        self.baseline = baseline
        self.env = baseline.env
        self.name = baseline.name
        self.arm = arm
        self.bots: list[Any] = []

    def make(self, seed: int) -> Any:  # noqa: ANN401
        bot = wrap_with_adaptive_refinement(self.baseline.make(seed), arm_config(self.arm))
        self.bots.append(bot)
        return bot

    def take_telemetry(self) -> dict[str, int]:
        totals = dict.fromkeys(_TELEMETRY, 0)
        for bot in self.bots:
            bot_totals = getattr(bot, "_ref_totals", None) or {}
            for key in _TELEMETRY:
                totals[key] += int(bot_totals.get(key, 0))
        self.bots.clear()
        return totals


class BeliefErrorLatch:
    """Remember, for one play decision, that the belief draw failed and recovered.

    The bot's own sampling record is lost when a budget expiry follows, so the error is taken at recovery entry:
    ``_belief_worlds`` reads its draw options once inside its try block and again only while handling a belief error.
    """

    def __init__(self, bot: Any, refuse: Callable[[str], None]) -> None:  # noqa: ANN401
        self.error: str | None = None
        self._entered_under: BaseException | None = None
        self._options = bot._history_throws_kw
        self._decide_play = bot.decide_play
        self._refuse = refuse
        bot._history_throws_kw = self._read_options
        bot.decide_play = self._decide

    def _read_options(self) -> dict[str, Any]:
        handled = sys.exception()
        if handled is not None and handled is not self._entered_under and self.error is None:
            self.error = type(handled).__name__
        return self._options()

    def _decide(self, rnd: Any, seat: int) -> Any:  # noqa: ANN401
        self.error = None
        self._entered_under = sys.exception()
        cards = self._decide_play(rnd, seat)
        if self.error is not None:
            self._refuse(self.error)
        return cards


class SeatedSide:
    """One side of the duel whose bots are latched and listed by seat."""

    def __init__(self, side: Any, label: str, log: PlayFaultLog) -> None:  # noqa: ANN401
        self._side = side
        self._label = label
        self._log = log
        self.env = side.env
        self.name = side.name

    def make(self, seed: int) -> Any:  # noqa: ANN401
        return self._log.seat(self._side.make(seed), self._label)


def fault_problem(fault: Mapping[str, Any], policy: Mapping[str, Any]) -> str | None:
    """Why this fault is not a recorded play timeout of the served models, or None when it is one."""
    timing = screen_duel.readout._timing
    checks = {
        "fallback record": fault.get("schema") == FALLBACK_SCHEMA and fault.get("fallback") is True,
        "belief fallback": fault.get("belief_fallback") is False and "belief_error" not in fault
        and "belief_error_latched" in fault and fault["belief_error_latched"] is None,
        "reason": fault.get("reason") == "budget" and fault.get("error_class") == PVSearchBudgetExceeded.__name__,
        "error stage": "error_stage" not in fault,
        "models": fault.get("model_ids") == policy["play_models"],
        "budget": fault.get("budget_seconds") == policy["play_budget"],
        "timing": timing(fault.get("cpu_seconds")) and timing(fault.get("elapsed_seconds"))
        and fault["elapsed_seconds"] >= policy["play_budget"],
    }
    failed = [name for name, ok in checks.items() if not ok]
    return ", ".join(failed) or None


class PlayFaultLog:
    """Record each faulted play decision, write it to stderr, and refuse at once anything but a play timeout.

    ``cpu_seconds`` far below ``elapsed_seconds`` means the process was not running (host stall, swapping);
    near-equal values mean the decision itself computed past its budget.  No card, value or score is written.
    """

    def __init__(self, seed: int, policy: Mapping[str, Any]) -> None:
        self._seed = seed
        self._policy = policy
        self._seated: list[tuple[Any, BeliefErrorLatch]] = []
        self._seat = 0
        self._cpu_started = time.process_time()
        self.faults: list[dict[str, Any]] = []

    def seat(self, bot: Any, side: str) -> Any:  # noqa: ANN401
        """Take the next bot of the mirror; each mirror makes its four bots in seat order."""
        mirror, seat = divmod(len(self._seated), 4)
        where = {"seed": self._seed, "mirror": mirror, "seat": seat, "side": side}

        def refuse(error: str) -> None:
            self._print(dict(where, belief_error_latched=error, tolerated=False))
            raise ValueError(f"seed {self._seed} mirror {mirror}: play fault on side {side} "
                             f"is not a recorded timeout (belief error {error} at seat {seat})")

        self._seated.append((bot, BeliefErrorLatch(bot, refuse)))
        return bot

    @staticmethod
    def _print(row: dict[str, Any]) -> None:
        print("S213_PLAY_FAULT " + json.dumps(row, allow_nan=False, sort_keys=True), file=sys.stderr, flush=True)

    def before_play(self, seat: int) -> None:
        self._seat = seat
        self._cpu_started = time.process_time()

    def report(self, fault: dict[str, Any]) -> None:
        cpu = time.process_time() - self._cpu_started
        bot, latch = self._seated[-4:][self._seat]
        record = bot.last_decision_record or {}
        row = dict(
            fault, seat=self._seat, cpu_seconds=round(cpu, 4), at=round(time.time(), 1),
            load1=round(os.getloadavg()[0], 2), model_ids=record.get("model_ids"),
            budget_seconds=record.get("budget_seconds"), belief_error_latched=latch.error,
        )
        problem = fault_problem(row, self._policy)
        self._print(dict(row, tolerated=problem is None))
        if problem is not None:
            raise ValueError(f"seed {row['seed']} mirror {row['mirror']}: play fault on side {row['side']} "
                             f"is not a recorded timeout ({problem})")
        self.faults.append(row)


def load_policy(release: int = BASELINE_RELEASE) -> dict[str, Any]:
    """The release's readout policy plus the models and budget every play record must carry."""
    manifest, _ = matched.load_manifest(release)
    models = releases.expected_model_ids(manifest)
    if models["lead"] != models["follow"]:
        raise ValueError(f"R{release} leads and follows with different models")
    return dict(
        matched.load_policy(release), play_models=models["lead"],
        play_budget=float(manifest["env"]["SHENGJI_PV_SERVING_BUDGET_SECONDS"]),
    )


def baseline_side(directories: Sequence[Path], *, release: int = BASELINE_RELEASE) -> Any:  # noqa: ANN401
    """Build the served comparator side from its release manifest and verify its ``PVSearchBot`` play path."""
    manifest, _ = matched.load_manifest(release)
    paths: dict[str, Path] = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, Path(directory).resolve()))
    missing = sorted(set(manifest["packages"]) - set(paths))
    if missing:
        raise ValueError(f"R{release} is missing local packages: {missing}")
    env = releases.local_env(manifest, paths)
    side = screen_duel.duel.Side(env)
    probe = side.make(0)
    if not isinstance(probe, PVSearchBot):
        raise TypeError(f"R{release} play bot is {type(probe).__name__}, expected PVSearchBot")
    return side


def _row(arm: str, seed: int, seed0: int, *, baseline: Any, policy: dict[str, Any]) -> dict[str, Any]:  # noqa: ANN401
    candidate = Candidate(baseline, arm)
    log = PlayFaultLog(seed, policy)
    mirrors = screen_duel.duel.play_deal(
        seed, seed0, SeatedSide(baseline, "def", log), SeatedSide(candidate, "ex", log), PLAY_CAP,
        record_tricks=True, record_deal=True,
        play_fault_observer=log.report, before_play=log.before_play,
    )
    return {
        "schema": SCHEMA,
        "arm": arm,
        "seed": seed,
        "seed0": seed0,
        "release_sha256": policy["manifest_sha256"],
        "mirrors": mirrors,
        "faults": log.faults,
        "candidate": candidate.take_telemetry(),
    }


def _validate_receipt(where: str, stage: str, report: Any, *, policy: dict[str, Any]) -> None:  # noqa: ANN401
    receipt = report.get("receipt") if isinstance(report, dict) else None
    expected_model = policy["models"][stage]
    common = screen_duel.readout
    basic_ok = (
        isinstance(report, dict)
        and common._timing(report.get("seconds"))
        and "fallback_reason" in report and report["fallback_reason"] is None
        and isinstance(receipt, dict) and "fault" not in receipt
        and receipt.get("stage") == stage and receipt.get("model") == expected_model
        and "fallback" in receipt and receipt["fallback"] is None
        and type(receipt.get("expected_rows")) is int and receipt["expected_rows"] > 0
    )
    if not basic_ok:
        raise ValueError(f"{where}: missing or invalid {stage} completion receipt")
    val = receipt.get("value")
    if stage == "declare":
        if val is not None:
            raise ValueError(f"{where}: unexpected declare value receipt")
        return
    # The unified bury (ubv) records its own-frame value package receipt.
    ubv_ok = (
        isinstance(val, dict)
        and val.get("package") == expected_model
        and val.get("rows") == receipt["expected_rows"]
        and val.get("error") is None
        and type(val.get("trunk_forwards")) is int and val["trunk_forwards"] > 0
    )
    if not ubv_ok:
        raise ValueError(f"{where}: missing or invalid unified bury value receipt")


def _acting_seats(mirror: dict[str, Any]) -> list[int]:
    """The seat of every play, from the banker's first lead and each committed trick's winner."""
    seats, leader = [], mirror["banker"]
    for _, winner, _ in mirror["committed_tricks"]:
        seats += [(leader + offset) % 4 for offset in range(4)]
        leader = winner
    return seats


def _validate_plays(
    mirror: dict[str, Any], where: str, *, faults: Sequence[dict[str, Any]], policy: dict[str, Any],
) -> list[tuple[str, str, Any]]:
    """Every play is a completed search or one recorded timeout; every recorded fault belongs to one play."""
    seats = _acting_seats(mirror)
    for fault in faults:
        ply, seat = fault.get("ply"), fault.get("seat")
        if type(ply) is not int or type(seat) is not int or not 0 <= ply < len(seats) or seat != seats[ply]:
            raise ValueError(f"{where}: fault record names ply {ply!r}, seat {seat!r}, not a play and its acting seat")
        if fault.get("side") != ("ex" if seat % 2 == mirror["ex_team"] else "def"):
            raise ValueError(f"{where}: fault record side {fault.get('side')!r} differs from its seat's team")
    by_ply = {fault["ply"]: fault for fault in faults}
    if len(by_ply) != len(faults):
        raise ValueError(f"{where}: two fault records for one play")
    plays = []
    for ply, (side, status, worlds, belief, seconds) in enumerate(mirror["plays"]):
        fault = by_ply.pop(ply, None)
        cell = (f"incomplete play or play/belief fallback on side {side}: "
                f"status={status!r}, worlds={worlds!r}, belief_fallback={belief!r}, seconds={seconds!r}")
        searched = fault is None and status == "search" and type(belief) is int and belief == 0
        timed_out = (
            fault is not None and status == "fallback" and worlds is None and belief is None
            and fault.get("side") == side and fault.get("elapsed_seconds") == seconds
        )
        if not (searched or timed_out) or not screen_duel.readout._timing(seconds):
            raise ValueError(f"{where}: {cell}")
        problem = None if fault is None else fault_problem(fault, policy)
        if problem is not None:
            raise ValueError(f"{where}: {cell}; not a recorded timeout ({problem})")
        plays.append((side, status, worlds))
    return plays


def _validate_execution(
    mirror: dict[str, Any], where: str, *, policy: dict[str, Any], faults: Sequence[dict[str, Any]] = (),
) -> None:
    common = screen_duel.readout
    checks = common._declare_accounting(where, mirror)
    if checks:
        raise ValueError("; ".join(checks))
    declare_worlds = {"ex": policy["declare_worlds"], "def": policy["declare_worlds"]}
    if mirror.get("declare_worlds") != declare_worlds:
        raise ValueError(f"{where}: configured declare worlds differ from the release manifest")
    records = []
    for declare in mirror["declares"]:
        side = "ex" if declare["seat"] % 2 == mirror["ex_team"] else "def"
        if declare.get("side") != side or declare.get("evaluated") is not True:
            raise ValueError(f"{where}: declaration side or completion differs")
        _validate_receipt(where, "declare", declare, policy=policy)
        if declare["receipt"]["expected_rows"] % policy["declare_worlds"]:
            raise ValueError(f"{where}: declare receipt does not cover complete worlds")
        records.append(dict(declare, arm=side))
    _validate_receipt(where, "bury", mirror["bury"], policy=policy)
    wall, cap = mirror.get("play_wall"), mirror.get("play_cap")
    if not common._timing(wall) or not common._timing(cap) or wall > cap:
        raise ValueError(f"{where}: malformed play wall or cap")
    plays = _validate_plays(mirror, where, faults=faults, policy=policy)
    play_worlds = {"ex": policy["play_worlds"], "def": policy["play_worlds"]}
    result = common.va.combine([
        common.va.worlds_delivered(plays, play_worlds),
        common.va.completion_shape(records, expected_worlds_by_arm=declare_worlds),
    ])
    if result["verdict"] != common.va.VALID:
        raise ValueError(f"{where}: {result['reasons']}")


def _validate_mirror_header(
    mirror: Any, index: int, *, seed: int, plan: tuple[str, str, int | None], names: dict[str, str],  # noqa: ANN401
) -> None:
    where = f"seed {seed} mirror {index}"
    kind, rank, fixed = plan
    header_ok = (
        isinstance(mirror, dict)
        and all(type(mirror.get(k)) is int and mirror[k] == index for k in ("mirror", "ex_team"))
        and mirror.get("names") == names
        and (mirror.get("round_kind"), mirror.get("trump_rank")) == (kind, rank)
        and "planned_banker" in mirror and type(mirror["planned_banker"]) is type(fixed)
        and mirror["planned_banker"] == fixed and (fixed is None or mirror.get("banker") == fixed)
    )
    if not header_ok:
        raise ValueError(f"{where}: mirror, sides or banker differ from the reserved round plan")
    bury = mirror.get("bury")
    if (not isinstance(bury, dict) or type(bury.get("seat")) is not int
            or bury["seat"] != mirror.get("banker")
            or bury.get("side") != ("ex" if bury["seat"] % 2 == index else "def")):
        raise ValueError(f"{where}: bury role differs from the banker's")
    if "declaration" not in mirror:
        raise ValueError(f"{where}: missing committed declaration")


def _validate_mirrors(
    seed: int, seed0: int, mirrors: Any, *, policy: dict[str, Any], faults: Any = (),  # noqa: ANN401
) -> list[dict[str, Any]]:
    if not isinstance(mirrors, list) or len(mirrors) != 2:
        raise ValueError(f"seed {seed}: expected two ordered mirrors")
    if not isinstance(faults, (list, tuple)) or not all(
        isinstance(fault, dict) and fault.get("seed") == seed
        and type(fault.get("mirror")) is int and fault["mirror"] in (0, 1) for fault in faults
    ):
        raise ValueError(f"seed {seed}: missing or malformed fault records")
    names = {"ex": policy["bot_name"], "def": policy["bot_name"]}
    plan = screen_duel.duel.round_plan(seed - seed0)
    for index, mirror in enumerate(mirrors):
        _validate_mirror_header(mirror, index, seed=seed, plan=plan, names=names)
        screen_duel._validate_score(mirror, f"seed {seed} mirror {index}")
        _validate_execution(mirror, f"seed {seed} mirror {index}", policy=policy,
                            faults=[fault for fault in faults if fault["mirror"] == index])
    validity = screen_duel.readout.va.outcome_consistency(mirrors, require=screen_duel.readout.ROW_FIELDS)
    if validity["verdict"] != screen_duel.readout.va.VALID:
        raise ValueError(f"seed {seed}: inconsistent role or score: {validity['reasons']}")
    return mirrors


def _valid_telemetry(telemetry: Any, *, arm: str, observed: int, timeouts: int) -> bool:  # noqa: ANN401
    if not isinstance(telemetry, dict) or set(telemetry) != set(_TELEMETRY):
        return False
    if any(type(n) is not int or n < 0 for n in telemetry.values()):
        return False
    counts_ok = (
        telemetry["decisions"] == observed
        and telemetry["triggered"] <= telemetry["applied"] <= observed
        and telemetry["winner_changed"] <= telemetry["triggered"]
    )
    confirm_ok = (
        telemetry["lead_confirm_applied"]
        <= telemetry["lead_confirm_completed"]
        <= telemetry["lead_confirm_attempted"]
    )
    faults_ok = not telemetry["errors"] and telemetry["fallbacks"] == timeouts
    arm_ok = arm != "contender_w256" or not (
        telemetry["lead_confirm_attempted"]
        or telemetry["lead_confirm_completed"]
        or telemetry["lead_confirm_applied"]
    )
    return counts_ok and confirm_ok and faults_ok and arm_ok


def _validate(row: dict[str, Any], arm: str, seed: int, *, seed0: int, policy: dict[str, Any]) -> list[dict[str, Any]]:
    validate_tape_identity(row, arm, seed, seed0=seed0, policy=policy)
    mirrors = _validate_mirrors(seed, seed0, row.get("mirrors"), policy=policy, faults=row.get("faults"))
    if any(mirror.get("deal_key") != key_for_seed(seed) for mirror in mirrors):
        raise ValueError(f"seed {seed}: deal differs from the reserved generator")
    if any(mirror.get("play_cap") != PLAY_CAP for mirror in mirrors):
        raise ValueError(f"seed {seed}: wrong play cap")
    observed = sum(play[0] == "ex" for mirror in mirrors for play in mirror["plays"])
    timeouts = sum(fault["side"] == "ex" for fault in row["faults"])
    if not _valid_telemetry(row.get("candidate"), arm=arm, observed=observed, timeouts=timeouts):
        raise ValueError(f"seed {seed}: invalid adaptive-refinement telemetry or fault evidence")
    return mirrors


def fault_counts(mirrors: Iterable[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Per side, the decisions, completed searches and faults of validated mirrors."""
    keys = ("decisions", "search", "play_fallback", "belief_fallback")
    counts = {side: dict.fromkeys(keys, 0) for side in screen_duel.readout.SIDES}
    for mirror in mirrors:
        for side, status, _, belief, _ in mirror["plays"]:
            counts[side]["decisions"] += 1
            counts[side]["search" if status == "search" else "play_fallback"] += 1
            counts[side]["belief_fallback"] += int(belief or 0)
    return counts


def add_counts(total: dict[str, dict[str, int]], part: Mapping[str, Mapping[str, int]]) -> None:
    for side, counts in total.items():
        for key in counts:
            counts[key] += part[side][key]


def fault_validity(counts: Mapping[str, Mapping[str, int]]) -> dict[str, Any]:
    """The same ceilings on both sides, each against its own play count."""
    readout = screen_duel.readout
    return readout.va.arm_fault_ceilings(counts, FAULT_CEILINGS, arms=readout.SIDES)


def summarize(
    slots: Iterable[dict[str, Any]],
    arm: str,
    seed0: int,
    *,
    deals: int,
    policy: dict[str, Any],
) -> dict[str, Any]:
    deltas, baseline, candidate = [], [], []
    totals = dict.fromkeys(_TELEMETRY, 0)
    counts = fault_counts(())
    validated = []
    for seed, row in zip(range(seed0, seed0 + deals), slots, strict=True):
        mirrors = _validate(row, arm, seed, seed0=seed0, policy=policy)
        add_counts(counts, fault_counts(mirrors))
        validated.append((row, mirrors))
    validity = fault_validity(counts)
    if validity["verdict"] != screen_duel.readout.va.VALID:
        return {"arm": arm, "deals": deals, "verdict": "INVALID", "validity": validity}
    for row, mirrors in validated:
        deltas.append(sum(mirror["ex_levels"] for mirror in mirrors) / 2.0)
        for mirror in mirrors:
            for side, _, _, _, seconds in mirror["plays"]:
                (candidate if side == "ex" else baseline).append(seconds)
        for key in _TELEMETRY:
            totals[key] += row["candidate"][key]
    if not totals["applied"] or not totals["triggered"] or not totals["extra_worlds"]:
        raise ValueError("candidate did not exercise its required contender refinement stage")
    if arm == "contender_w256_lcc32" and not totals["lead_confirm_completed"]:
        raise ValueError("contender_w256_lcc32 did not complete a held-out lead confirmation batch")
    levels = screen_duel.readout.boot(deltas)
    base_p90, cand_p90 = (float(np.quantile(samples, 0.9)) for samples in (baseline, candidate))
    passed = (
        levels["mean"] >= MIN_MEAN
        and levels["lb80"] > 0.0
        and cand_p90 <= base_p90 + MAX_P90_GAP
    )
    return {
        "arm": arm,
        "deals": deals,
        "validity": validity,
        "levels": levels,
        "baseline_p90_seconds": base_p90,
        "candidate_p90_seconds": cand_p90,
        "telemetry": totals,
        "dev_pass": passed if deals == DEALS else None,
    }


def capture(
    arm: str,
    seed_range: tuple[int, int, int],
    *,
    baseline: Any,  # noqa: ANN401
    policy: dict[str, Any],
    out: Path,
) -> None:
    seed0, start, count = seed_range
    # the counts file carries no outcome, so a running lane can watch the ceilings without opening a tape
    with out.open("xb") as tape, out.with_suffix(".counts").open("x") as counts:
        for seed in range(start, start + count):
            row = _row(arm, seed, seed0, baseline=baseline, policy=policy)
            mirrors = _validate(row, arm, seed, seed0=seed0, policy=policy)
            tape.write((json.dumps(row, allow_nan=False, sort_keys=True) + "\n").encode())
            tape.flush()
            os.fsync(tape.fileno())
            counts.write(json.dumps(fault_counts(mirrors), sort_keys=True) + "\n")
            counts.flush()


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("mode", choices=("capture", "read"))
    parser.add_argument("--arm", choices=ARMS, required=True)
    parser.add_argument("--window", required=True)
    parser.add_argument("--registry", type=Path, default=seeds.DEFAULT_REGISTRY)
    parser.add_argument("--start", type=int, help="first seed in the chunk")
    parser.add_argument("--count", type=int)
    parser.add_argument("--package-dir", action="append", type=Path)
    parser.add_argument("--tape", type=Path, required=True)
    parser.add_argument("--tape-sha256")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.mode == "capture" and not fast.is_active():
        raise ValueError("capture requires the compiled engine (SHENGJI_FAST=1)")
    if args.mode == "capture" and (
        rules_profile.active() != rules_profile.DEFAULT or rules_profile.requested() != rules_profile.DEFAULT
    ):
        raise ValueError("capture requires the default served rules")
    seed0, length = matched.reservation(args.window, args.registry)
    if length < DEALS:
        raise ValueError(f"{args.window}: needs at least {DEALS} reserved seeds")
    policy = load_policy()
    if args.mode == "capture":
        if args.start is None or args.count is None or args.count < 1:
            raise ValueError("capture requires --start and positive --count")
        if not (seed0 <= args.start and args.start + args.count <= seed0 + DEALS):
            raise ValueError("chunk outside the reserved window")
        baseline = baseline_side(args.package_dir or [], release=BASELINE_RELEASE)
        capture(args.arm, (seed0, args.start, args.count), baseline=baseline, policy=policy, out=args.tape)
        return 0
    if not args.tape_sha256:
        raise ValueError("read requires --tape-sha256")
    rows = list(matched._pinned_slots(args.tape, args.tape_sha256))
    result = summarize(rows, args.arm, seed0, deals=len(rows), policy=policy)
    print(json.dumps(result, indent=2, sort_keys=True))
    return INVALID_EXIT if result.get("verdict") == "INVALID" else 0


if __name__ == "__main__":
    raise SystemExit(main())
