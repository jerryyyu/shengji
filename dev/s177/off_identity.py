"""Compare complete R55 decision tapes before and after adding the disabled fallback."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import fcntl
from hashlib import sha256
from itertools import count
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

FLAG = "SHENGJI_PV_POLICY_FALLBACK"
SCHEMA = "s177-off-identity-v2"
CLOCK_STEP_SECONDS = 2 ** -20
PLAY_BUDGET_SECONDS = {"normal": 3.0, "short": 512 * CLOCK_STEP_SECONDS}
MIN_DEALS = 150
CARDS_PER_SEAT = 25
DEAL_CALLS = 4 * CARDS_PER_SEAT
DECLARE_CALLS = DEAL_CALLS + 4


def _source(source, head):
    git = ["git", "-C", str(source)]
    if not re.fullmatch("[0-9a-f]{40}", head) or subprocess.check_output(
        [*git, "rev-parse", "HEAD"], text=True
    ).strip() != head:
        raise ValueError("checkout does not match the requested source head")
    if subprocess.check_output(
        [*git, "status", "--porcelain", "--", "server/shengji", "dev/s171", "fly.toml", "server/releases"],
        text=True,
    ):
        raise ValueError("gameplay source has local changes")
    sys.path[:0] = [str(source), str(source / "server")]


def _load_side(source, inputs, arm):
    from dev.s171 import census
    from shengji.engine import legal
    from shengji.train import pv_search_policy

    if Path(census.__file__).resolve() != source / "dev/s171/census.py" or Path(
        pv_search_policy.__file__
    ).resolve() != source / "server/shengji/train/pv_search_policy.py":
        raise ValueError("the census and served bot must come from the selected checkout")
    if legal.validate_follow.__module__ != "shengji.engine._fast":
        raise ValueError("identity recording requires the compiled gameplay engine")
    env = census.served_env(inputs)
    if float(env["SHENGJI_PV_SERVING_BUDGET_SECONDS"]) != PLAY_BUDGET_SECONDS["normal"]:
        raise ValueError("the identity clock requires the canonical R55 play budget")
    if FLAG in env:
        raise ValueError("R55 control must omit the policy fallback flag")
    if arm == "off":
        env[FLAG] = "0"
    side = census.Side(env)
    supported = "policy_fallback" in pv_search_policy.PVSearchConfig.__dataclass_fields__
    if supported != (arm == "off"):
        raise ValueError("control needs pre-change source and off needs post-change source")
    if supported and getattr(side.make(0), "policy_fallback", None) is not False:
        raise ValueError("the served factory did not build the disabled policy fallback")
    return census, side, pv_search_policy.PVSearchBot


def _check_tape(tape, seed):
    if tape["seed"] != seed:
        raise ValueError(f"wrong deal identity for seed {seed}")
    if (tape.get("schema") != "s171-census-deal-v1"
            or not re.fullmatch(r"deck:[a-f0-9]{64}", tape.get("deal_key") or "")
            or type(tape.get("winner_team")) is not int or tape["winner_team"] not in (0, 1)
            or type(tape.get("level_change")) is not int or tape["level_change"] < 0):
        raise ValueError(f"seed {seed}: missing deal identity or round outcome")
    moves = tape["moves"]
    declarations = moves[:DECLARE_CALLS]
    if len(moves) <= DECLARE_CALLS + 1 or [call[:3] for call in declarations] != [
        ["declare", seat % 4, seat >= DEAL_CALLS] for seat in range(DECLARE_CALLS)
    ] or moves[DECLARE_CALLS][:2] != ["bury", tape["bury"]["seat"]]:
        raise ValueError(f"seed {seed}: incomplete declare or bury tape")
    plays = tape["plays"]
    if any("seconds" in row for row in plays):
        raise ValueError(f"seed {seed}: timing remains in the decision tape")
    if moves[DECLARE_CALLS + 1:] != [["play", row["seat"], row["played"]] for row in plays]:
        raise ValueError(f"seed {seed}: move and decision receipts disagree")
    committed = tape["committed"]
    if [seat for seat, _ in committed] != [play["seat"] for play in plays]:
        raise ValueError(f"seed {seed}: committed play receipts disagree")
    cards = Counter()
    for (seat, play), request in zip(committed, plays, strict=True):
        consumed = Counter(play.split())
        if not consumed or consumed - Counter(request["played"].split()):
            raise ValueError(f"seed {seed}: committed cards absent from requested play")
        cards[seat] += consumed.total()
    if cards != {seat: CARDS_PER_SEAT for seat in range(4)}:
        raise ValueError(f"seed {seed}: incomplete play tape")
    if (tape["bury"]["fallback_reason"] is not None
            or any(row.get("fallback_reason") is not None for row in tape["declares"])):
        raise ValueError(f"seed {seed}: declare or bury fallback")
    if any(
        (row["fallback"] and row.get("reason") != "budget")
        or (not row["fallback"] and (type(row.get("legal")) is not int or row["legal"] < 1))
        for row in plays
    ):
        raise ValueError(f"seed {seed}: fault or missing decision receipt")
    searched = sum(not row["fallback"] and not row["forced"] and row.get("worlds") == 64 for row in plays)
    if not searched:
        raise ValueError(f"seed {seed}: no completed competitive R55 search")
    return searched


def _capture(census, side, bot_type, seed, seed0, clock_mode):
    from shengji.ai import env
    from shengji.train.data import deal_key

    committed = []
    key = None
    notify = env.observe_committed_play

    def observe(rnd, bots):
        nonlocal key
        notify(rnd, bots)
        if key is None:
            key = deal_key(rnd.deck)
        trick = rnd.trick if rnd.trick is not None and rnd.trick.plays else rnd.last_trick
        play = trick.plays[-1]
        committed.append([play.seat, " ".join(sorted(play.cards))])

    ticks = count()
    decide_play = bot_type.decide_play

    def clock():
        return next(ticks) * CLOCK_STEP_SECONDS

    def play_with_budget(bot, rnd, seat):
        with patch.object(bot, "serving_budget_seconds", PLAY_BUDGET_SECONDS[clock_mode]):
            return decide_play(bot, rnd, seat)

    # The play budget is the only budget override. Declare and bury still run
    # with their served budgets and the same deterministic time base.
    play = decide_play if clock_mode == "normal" else play_with_budget
    with (patch.object(env, "observe_committed_play", observe),
          patch.object(time, "perf_counter", clock),
          patch.object(time, "monotonic", clock),
          patch.object(time, "process_time", clock),
          patch.object(bot_type, "decide_play", play)):
        tape = census.play_deal(seed, seed0, side, dd=False)
    tape.update(committed=committed, deal_key=key)
    return tape


def _clock_scope(clock_mode):
    return dict(clock_mode=clock_mode, clock_step_seconds=CLOCK_STEP_SECONDS,
                play_budget_seconds=PLAY_BUDGET_SECONDS[clock_mode])


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return sha256(_canonical(value).encode("utf-8")).hexdigest()


def _resume_cursor(stream, header):
    first = stream.readline()
    if not first.endswith("\n") or json.loads(first) != header:
        raise ValueError("resume requires the exact saved tape header")
    start = header["seed0"]
    end = start + header["deals"]
    keys = set()
    for seed, line in enumerate(stream, start):
        if seed >= end or not line.endswith("\n"):
            raise ValueError("extra or partial row in saved identity tape")
        tape = json.loads(line)
        _check_tape(tape, seed)
        key = tape["deal_key"]
        if key in keys:
            raise ValueError(f"duplicate deal key at seed {seed}")
        keys.add(key)
    return start + len(keys)


def record(out, source, head, arm, seed0, deals, inputs, clock_mode, *, resumable=False):
    _source(source, head)
    census, side, bot_type = _load_side(source, inputs, arm)
    header = dict(schema=SCHEMA, head=head, arm=arm, seed0=seed0, deals=deals,
                  policy=side.name, release=census.RELEASE, **_clock_scope(clock_mode))
    if resumable:
        header["record_source_sha256"] = sha256(Path(__file__).read_bytes()).hexdigest()
    existing = resumable and os.path.lexists(out)
    if existing:
        info = out.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"resume requires an unlinked regular tape: {out}")
    with out.open("r+" if existing else "x", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cursor = _resume_cursor(stream, header) if existing else seed0
        if not existing:
            print(_canonical(header), file=stream, flush=True)
        for seed in range(cursor, seed0 + deals):
            tape = _capture(census, side, bot_type, seed, seed0, clock_mode)
            for play in tape["plays"]:
                play.pop("seconds", None)
            _check_tape(tape, seed)
            print(_canonical(tape), file=stream, flush=True)


def compare(control, candidate, control_head, off_head, *, clock_mode, minimum=MIN_DEALS, expected_window=None):
    """Return a positive identity witness only for an exact, complete paired cohort."""
    left = json.loads(control.readline())
    right = json.loads(candidate.readline())
    if (left.get("arm"), right.get("arm"), left.get("head"), right.get("head")) != (
        "control", "off", control_head, off_head
    ) or control_head == off_head or not all(
        re.fullmatch("[0-9a-f]{40}", head) for head in (control_head, off_head)
    ):
        raise ValueError("comparison needs the named pre-change and post-change heads")
    scope = ("schema", "seed0", "deals", "policy", "release")
    if any(left[key] != right[key] for key in scope) or left["schema"] != SCHEMA or left["release"] != 55:
        raise ValueError("capture scopes disagree")
    if type(left["deals"]) is not int or left["deals"] < minimum:
        raise ValueError(f"identity requires at least {minimum} complete deals")
    if expected_window is not None and (left["seed0"], left["deals"]) != expected_window:
        raise ValueError("capture differs from the reserved seed interval")
    clocks = _clock_scope(clock_mode)
    if any(header.get(key) != value for header in (left, right) for key, value in clocks.items()):
        raise ValueError("capture clock mode or budget differs from the requested recipe")
    ordered_keys = []
    keys = set()
    deal_digests = {}
    searches = 0
    play_fallbacks = 0
    for seed in range(left["seed0"], left["seed0"] + left["deals"]):
        control_row, off_row = control.readline(), candidate.readline()
        if not control_row or not off_row:
            raise ValueError(f"missing capture row at seed {seed}")
        a, b = json.loads(control_row), json.loads(off_row)
        searches += _check_tape(a, seed)
        _check_tape(b, seed)
        if a["deal_key"] in keys:
            raise ValueError(f"duplicate deal key at seed {seed}")
        keys.add(a["deal_key"])
        ordered_keys.append(a["deal_key"])
        differences = a.keys() ^ b.keys()
        differences.update(key for key in a.keys() & b.keys() if a[key] != b[key])
        if differences:
            raise ValueError(f"seed {seed}: identity failed in {', '.join(sorted(differences))}")
        digest = _digest(a)
        if digest != _digest(b):
            raise ValueError(f"seed {seed}: canonical tape bytes differ")
        deal_digests[str(seed)] = digest
        play_fallbacks += sum(row["fallback"] for row in a["plays"])
    if control.readline() or candidate.readline():
        raise ValueError("capture contains rows outside the declared cohort")
    if clock_mode == "normal" and play_fallbacks:
        raise ValueError("normal clock requires zero play budget fallbacks")
    if clock_mode == "short" and not play_fallbacks:
        raise ValueError("short clock requires at least one matched play budget fallback")
    cohort = dict(control=left, off=right, deal_sha256=deal_digests)
    return {"verdict": "IDENTICAL", "deals": len(keys), "searched_plays": searches,
            "play_budget_fallbacks_per_arm": play_fallbacks, **clocks,
            "ordered_decks_sha256": _digest(ordered_keys), "policy": left["policy"],
            "deal_sha256": deal_digests, "cohort_sha256": _digest(cohort)}


def compare_clocks(paths, control_head, off_head, seed0, deals):
    """Read each tape once, binding both clock verdicts to the same reserved deals."""
    if seed0 < 0 or deals < MIN_DEALS:
        raise ValueError(f"cohort needs a nonnegative seed and at least {MIN_DEALS} deals")
    reports = {}
    for clock_mode in PLAY_BUDGET_SECONDS:
        with ExitStack() as files:
            control, off = [files.enter_context(path.open()) for path in paths[clock_mode]]
            reports[clock_mode] = compare(control, off, control_head, off_head, clock_mode=clock_mode,
                                          expected_window=(seed0, deals))
    for field in ("ordered_decks_sha256", "policy"):
        if reports["normal"][field] != reports["short"][field]:
            raise ValueError(f"clock cohorts disagree on {field}")
    return dict(verdict="IDENTICAL", seed0=seed0, deals=deals, clocks=reports)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_subparsers(dest="mode", required=True)
    capture = mode.add_parser("record")
    capture.add_argument("--source", type=Path, required=True)
    capture.add_argument("--head", required=True)
    capture.add_argument("--arm", choices=("control", "off"), required=True)
    capture.add_argument("--seed0", type=int, required=True)
    capture.add_argument("--clock-mode", choices=PLAY_BUDGET_SECONDS, required=True)
    capture.add_argument("--deals", type=int, default=MIN_DEALS)
    capture.add_argument("--inputs", action="append", required=True)
    capture.add_argument("--out", type=Path, required=True)
    capture.add_argument("--resumable", action="store_true")
    check = mode.add_parser("compare")
    check.add_argument("--control", type=Path, required=True)
    check.add_argument("--off", type=Path, required=True)
    check.add_argument("--clock-mode", choices=PLAY_BUDGET_SECONDS, required=True)
    check.add_argument("--control-head", required=True)
    check.add_argument("--off-head", required=True)
    cohort = mode.add_parser("compare-clocks")
    for clock in PLAY_BUDGET_SECONDS:
        for arm in ("control", "off"):
            cohort.add_argument(f"--{clock}-{arm}", required=True, type=Path)
    cohort.add_argument("--control-head", required=True)
    cohort.add_argument("--off-head", required=True)
    cohort.add_argument("--seed0", type=int, required=True)
    cohort.add_argument("--deals", type=int, default=MIN_DEALS)
    args = parser.parse_args()
    try:
        if args.mode == "record":
            if args.deals < 1 or args.seed0 < 0:
                parser.error("record requires a nonnegative seed and a positive size")
            record(args.out, args.source.resolve(), args.head, args.arm,
                   args.seed0, args.deals, args.inputs, args.clock_mode, resumable=args.resumable)
        elif args.mode == "compare-clocks":
            paths = {clock: (getattr(args, f"{clock}_control"), getattr(args, f"{clock}_off"))
                     for clock in PLAY_BUDGET_SECONDS}
            print(json.dumps(compare_clocks(paths, args.control_head, args.off_head, args.seed0, args.deals)))
        else:
            with args.control.open() as control, args.off.open() as off:
                print(json.dumps(compare(control, off, args.control_head, args.off_head,
                                         clock_mode=args.clock_mode)))
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"REFUSED: {exc}\n")


if __name__ == "__main__":
    main()
