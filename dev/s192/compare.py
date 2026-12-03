"""Compare native GELU and served R55 at the same live decisions.

Run from a Python environment with NumPy and a source checkout with its compiled
extensions built in place. Use --fixture for one rehearsal or --deals for the
parity gate. A gate run requires a quiet host, an approved fresh seed window,
and an output tape. The same checkout and weights serve both arms. Resume
an interrupted tape with --resume and the original arguments.

This compares admitted declarations and searched plays in addition to every
bury. The tape retains all invocations, including passes and completed forced
plays. Reported times include only the served decision methods. A one-call
observer inside an admitted declaration keeps its local RNG for comparison.
"""

import argparse
import fcntl
from collections import defaultdict
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import random
import re
import socket
from statistics import median, quantiles
import subprocess
import sys
from time import perf_counter_ns
from types import ModuleType
from unittest.mock import patch

SCHEMA = "s192-gelu-gate-v1"
MIN_DECISIONS = 201
FIXTURE_PLAYS = 8
ARMS = ("base", "native")
RECORDS = {"declare": "last_declare_record", "bury": "last_bury_record",
           "play": "last_decision_record"}
# Preserve configuration budgets, fault flags, world counts and completed work.
CLOCKS = {"seconds", "belief_ms", "belief_prep_ms", "elapsed_seconds", "model_seconds",
          "rollout_seconds", "bury_belief_ms", "exact_lead_seconds", "exact_follow_seconds",
          "exact_follow_points_seconds"}
THREAD_LIMITS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
                 "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _without_clocks(value):
    if isinstance(value, dict):
        return {key: _without_clocks(child) for key, child in value.items() if key not in CLOCKS}
    if isinstance(value, (list, tuple)):
        return [_without_clocks(child) for child in value]
    return value


def _record(bot, stage, cards, admitted):
    rec = getattr(bot, RECORDS[stage])
    if stage == "declare" and not admitted:
        if rec is not None:
            raise ValueError("unadmitted declaration published a record")
        return None, False
    if (rec is None or rec.get("fallback_reason") or rec.get("work_complete") is False
            or rec.get("leaf_greedy_deadline_fired") or rec.get("belief_fallback_any")
            or rec.get("belief_fallback")
            or rec.get("bury_belief_fallbacks") or rec.get("leaf_first_trick_fallbacks")
            or rec["schema"].endswith("-fallback-v1")):
        detail = {key: (rec or {}).get(key) for key in
                  ("schema", "reason", "fallback_reason", "fallback_error", "belief_fallback_any",
                   "belief_fallback", "bury_belief_fallbacks", "leaf_first_trick_fallbacks", "leaf_greedy_deadline_fired")}
        raise ValueError(f"incomplete {stage} decision {detail}")
    data = _without_clocks(rec)
    if "policy" in data and data.pop("policy") != bot.policy_name:
        raise ValueError("decision record policy differs from the registered bot")
    if stage == "declare":
        if (rec["evaluated"] is not True or rec["worlds_completed"] != rec["worlds"]
                or rec["worlds"] != bot.value_declare_worlds):
            raise ValueError("declaration did not finish its world budget")
        move = [] if rec["played"] == "PASS" else rec["played"].split()
        if list(cards or ()) != move:
            raise ValueError("declaration record disagrees with the move")
        return data, True
    if stage == "bury":
        if (rec["model_worlds"] != bot.bury_config.model_worlds
                or list(cards) != rec["candidates"][rec["picked_index"]]):
            raise ValueError("bury did not finish its world budget or disagrees with the move")
        return data, True
    if "played" in rec and sorted(cards) != sorted(rec["played"]):
        raise ValueError("play record disagrees with the move")
    searched = rec.get("legal_count", 0) > 1 and rec.get("worlds", 0) > 0
    if searched and (rec.get("work_complete") is not True or not rec.get("policy_log_odds_admitted")):
        raise ValueError("searched play has no completed policy ballot")
    return data, searched


def _activate_source(source, head):
    helper = source / "dev/s188/capture.py"
    expected = subprocess.check_output(["git", "-C", str(source), "show", f"{head}:dev/s188/capture.py"])
    if helper.read_bytes() != expected:
        raise ValueError("checkout helper differs from the pinned source")
    capture = ModuleType("_s188_capture")
    exec(compile(expected, str(helper), "exec"), capture.__dict__)
    capture._activate_checkout(source, head)

    from dev.s171 import census
    if Path(census.__file__).resolve() != source / "dev/s171/census.py":
        raise ValueError("census helper loaded outside the chosen checkout")


def _sides(inputs):
    from dev.s171 import census
    from shengji.ai import unified_numpy
    from shengji.eval import served_config

    if unified_numpy._gelu_float32 is None:
        raise ValueError("compiled GELU kernel is required")
    base = census.Side(census.served_env(inputs))
    native = census.Side(census.served_env(inputs, overrides=("ugelu",)))
    if (native.name != base.name + "-ugelu"
            or served_config.env_diff(base.env, native.env) !=
            ["SHENGJI_BOT", "SHENGJI_PV_UNIFIED_NATIVE_GELU"]):
        raise ValueError("R55 arms differ outside the native GELU override")
    for arm, side in zip(ARMS, (base, native), strict=True):
        bot = side.make(0)
        active = bot.unified_prior_model._activation is unified_numpy._first_lead_gelu
        if active is not (arm == "native"):
            raise ValueError(f"incorrect activation bound to {arm}")
    return dict(zip(ARMS, (base, native), strict=True))


def _start_deal(seed, index):
    from dev.s171 import census
    from shengji.train.data import deal_key
    from shengji.train.leaf_screen import _game_factory_for

    kind, rank, banker = census.round_plan(index)
    game = _game_factory_for(rank, banker)(random.Random(seed))
    rnd = game.start_round()
    if (rnd.trump_rank, rnd.banker, rnd.first_round) != (rank, banker, kind == "first"):
        raise ValueError("round does not match the mixed schedule")
    deck = deal_key(rnd.deck)
    return game, rnd, kind, rank, deck


def _drive_deal(rnd, decide, observe_commit, observe_play, play_limit=None):
    from shengji.engine.round import actual_play_after

    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        if cards := decide("declare", seat, final=False):
            rnd.declare(seat, cards)
    for seat in range(4):
        if cards := decide("declare", seat, final=True):
            rnd.declare(seat, cards)
    rnd.finalize_declare()
    buried = decide("bury", rnd.banker)
    rnd.bury(rnd.banker, buried)
    observe_commit(list(rnd.buried))
    plays = 0
    while rnd.phase == "play" and (play_limit is None or plays < play_limit):
        seat = rnd.turn
        previous = rnd.last_trick
        rnd.play(seat, list(decide("play", seat)))
        observe_commit(list(actual_play_after(rnd, seat, previous)))
        observe_play()
        plays += 1


def _deal(sides, seed, index, *, play_limit=None):
    from dev.s171 import census
    from shengji.ai.env import observe_committed_play
    from shengji.eval.served_config import process_env
    from shengji.train import value_declare

    game, rnd, kind, rank, deck = _start_deal(seed, index)
    bots = {arm: [side.make(census.seat_seed(seed, seat)) for seat in range(4)]
            for arm, side in sides.items()}
    calls = []
    decision_rng = value_declare.decision_rng

    def decide(stage, seat, **kwargs):
        order = ARMS if (index + len(calls)) % 2 == 0 else ARMS[::-1]
        clocks, results, cards = {}, {}, {}
        for arm in order:
            bot = bots[arm][seat]
            local_rngs = []

            def trace_rng(*args):
                rng = decision_rng(*args)
                local_rngs.append(rng)
                return rng

            with process_env(sides[arm].env), patch.object(value_declare, "decision_rng", trace_rng):
                admitted = stage != "declare" or bool(bot.declare_gate(rnd, seat, **kwargs)[1])
                method = getattr(bot, f"decide_{stage}")
                started = perf_counter_ns()
                action = method(rnd, seat, **kwargs)
                clocks[arm] = perf_counter_ns() - started
            try:
                record, covered = _record(bot, stage, action, admitted)
            except ValueError as exc:
                raise ValueError(f"seed {seed}, call {len(calls)}, {arm}: {exc}") from exc
            cards[arm] = action
            if stage == "declare" and len(local_rngs) != int(admitted):
                raise ValueError(f"seed {seed}, call {len(calls)}, {arm}: missing or extra declaration RNG")
            rngs = (bot.sampler.rng, bot._bury_rng(), *local_rngs)
            streams = [rng.getstate() for rng in dict.fromkeys(rngs)]
            results[arm] = _json([action, record, streams, covered])
        if results["base"] != results["native"]:
            def differing(left, right):
                if isinstance(left, dict) and isinstance(right, dict):
                    return [key for key in sorted(left.keys() | right.keys())
                            if key not in left or key not in right or _json(left[key]) != _json(right[key])]
                return []
            base, native = (json.loads(results[arm]) for arm in ARMS)
            differences = [key for key, left, right in zip(
                ("request", "record", "RNG", "coverage"), base, native, strict=True)
                if _json(left) != _json(right)]
            raise ValueError(f"seed {seed}, call {len(calls)}, {stage} {seat}: {differences}, "
                             f"record fields {differing(base[1], native[1])}")
        call = dict(stage=stage, seat=seat, covered=covered, request=cards["base"],
                    order=list(order), ns=clocks, decision_sha256=sha256(results["base"].encode()).hexdigest())
        if stage == "declare":
            call["final"] = kwargs["final"]
        calls.append(call)
        return cards["base"]

    def observe_play():
        for arm, side in sides.items():
            with process_env(side.env):
                observe_committed_play(rnd, bots[arm])

    _drive_deal(rnd, decide, lambda cards: calls[-1].update(committed=cards), observe_play, play_limit)
    row = dict(seed=seed, deck=deck, kind=kind, rank=rank, banker=rnd.banker, calls=calls)
    if play_limit is None:
        result = game.finish_round()
        row.update(winner=result.winner_team, level_change=result.level_change)
    return row


def _summarize(rows, *, fixture):
    timings = {stage: defaultdict(list) for stage in RECORDS}
    deals = set()
    for row in rows:
        if row["deck"] in deals:
            raise ValueError(f"duplicate deck at seed {row['seed']}")
        deals.add(row["deck"])
        for call in row["calls"]:
            if call["covered"]:
                for arm in ARMS:
                    timings[call["stage"]][arm].append(call["ns"][arm])
    count = {stage: len(values["base"]) for stage, values in timings.items()}
    if not fixture and min(count.values()) < MIN_DECISIONS:
        raise ValueError(f"fewer than {MIN_DECISIONS} covered decisions in a stage: {count}")
    if fixture and min(count.values()) == 0:
        raise ValueError(f"fixture missed a stage: {count}")

    def timing(values):
        p90 = quantiles(values, n=10, method="inclusive")[-1] if len(values) > 1 else values[0]
        p99 = quantiles(values, n=100, method="inclusive")[-1] if len(values) > 1 else values[0]
        return dict(p50_ms=median(values) / 1e6, p90_ms=p90 / 1e6, p99_ms=p99 / 1e6)

    report = dict(identity="fixture" if fixture else "bitwise", deals=len(deals), covered=count)
    if not fixture:
        report["timing"] = {stage: {arm: timing(values) for arm, values in arms.items()}
                            for stage, arms in timings.items()}
    return report


def _checked_load(value, ceiling):
    if type(value) not in (float, int) or not 0 <= value <= ceiling or not isfinite(value):
        raise ValueError(f"invalid load5 sample {value!r} for ceiling {ceiling}")
    return value


def _check_saved_deal(row, seed, index):
    game, rnd, kind, rank, deck = _start_deal(seed, index)
    if (row["seed"], row["kind"], row["rank"], row["deck"]) != (seed, kind, rank, deck):
        raise ValueError("saved deal differs from the seeded round schedule")
    calls = row["calls"]
    cursor = 0

    def decide(stage, seat, **kwargs):
        nonlocal cursor
        if cursor >= len(calls):
            raise ValueError("incomplete saved deal")
        call = calls[cursor]
        order = ARMS if (index + cursor) % 2 == 0 else ARMS[::-1]
        if (call["stage"] != stage or type(call["seat"]) is not int or call["seat"] != seat
                or (stage == "declare" and call["final"] is not kwargs["final"])
                or call["order"] != list(order) or type(call["covered"]) is not bool
                or not re.fullmatch("[0-9a-f]{64}", call.get("decision_sha256") or "")
                or any(type(call["ns"][arm]) is not int or call["ns"][arm] <= 0 for arm in ARMS)):
            raise ValueError(f"invalid saved call {cursor} at row {index}")
        cursor += 1
        return call["request"]

    def observe_commit(cards):
        if calls[cursor - 1]["committed"] != cards:
            raise ValueError("saved committed cards disagree with replay")

    _drive_deal(rnd, decide, observe_commit, lambda: None)
    result = game.finish_round()
    if (cursor != len(calls) or (row["banker"], row["winner"], row["level_change"]) !=
            (rnd.banker, result.winner_team, result.level_change)):
        raise ValueError("saved terminal disagrees with replay")


def _resume(stream, header):
    line = stream.readline()
    if not line.endswith("\n") or json.loads(line) != header:
        raise ValueError("resume requires the same host, source, binaries and arguments")
    rows = []
    seen = set()
    for index, line in enumerate(stream):
        if not line.endswith("\n") or index >= header["deals"]:
            raise ValueError("resume requires a complete prefix of deal rows")
        row = json.loads(line)
        if not isinstance(row["load5"], list) or len(row["load5"]) != 2 or row["deck"] in seen:
            raise ValueError(f"invalid completed row at index {index}")
        for load in row["load5"]:
            _checked_load(load, header["max_load5"])
        _check_saved_deal(row, header["seed0"] + index, index)
        seen.add(row["deck"])
        rows.append(row)
    stream.seek(0, os.SEEK_END)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--inputs", type=Path, action="append", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fixture", action="store_true")
    mode.add_argument("--deals", type=int)
    parser.add_argument("--seed0", type=int)
    parser.add_argument("--warmup", type=int)
    parser.add_argument("--max-load5", type=float)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    if not args.fixture and (args.deals < MIN_DECISIONS or args.seed0 is None or args.warmup is None
                             or not 0 <= args.warmup < args.seed0
                             or args.max_load5 is None or not 0 < args.max_load5 < float("inf")
                             or args.out is None):
        parser.error("the gate requires 201+ deals, --seed0, earlier --warmup, --max-load5 and --out")

    # Set math pool limits before importing either policy, NumPy or Cython.
    os.environ.update(dict.fromkeys(THREAD_LIMITS, "1"))
    source = args.source.resolve()
    _activate_source(source, args.head)
    sides = _sides(args.inputs)
    if args.fixture:
        print(_json(_summarize([_deal(sides, 8, 0, play_limit=FIXTURE_PLAYS)], fixture=True)))
        return

    def check_load():
        return _checked_load(os.getloadavg()[1], args.max_load5)

    from shengji.ai import _cwv_math, _endgame_fast
    from shengji.engine import _fast
    from shengji.train import _pv_fast, _reply_fast

    native = {}
    for module in (_cwv_math, _endgame_fast, _fast, _pv_fast, _reply_fast):
        path = Path(module.__file__).resolve()
        if not path.is_relative_to(source / "server"):
            raise ValueError(f"{module.__name__} loaded outside the chosen checkout")
        native[module.__name__] = sha256(path.read_bytes()).hexdigest()
    harness = sha256(Path(__file__).read_bytes()).hexdigest()
    header = dict(schema=SCHEMA, head=args.head, host=socket.gethostname(), harness=harness,
                  python=sys.version, native=native, seed0=args.seed0, warmup=args.warmup,
                  deals=args.deals, max_load5=args.max_load5,
                  policies={arm: side.name for arm, side in sides.items()})
    check_load()
    with args.out.open("r+" if args.resume else "x+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.resume:
            rows = _resume(stream, header)
        else:
            rows = []
            print(_json(header), file=stream, flush=True)
        if len(rows) < args.deals:
            _deal(sides, args.warmup, 0, play_limit=FIXTURE_PLAYS)
        for index in range(len(rows), args.deals):
            before = check_load()
            row = _deal(sides, args.seed0 + index, index)
            row["load5"] = [before, check_load()]
            print(_json(row), file=stream, flush=True)
            rows.append(row)
    print(_json(_summarize(rows, fixture=False)))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"REFUSED: {exc}")
