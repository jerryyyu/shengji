"""Capture and compare complete compiled R55 rounds on two exact checkouts.

Run on an idle host with both native builds ready. The base runs served R55.
The head runs its lgfr registry option. One warmed worker per checkout runs
serially, alternating which arm plays each pair first. Only the complete bot
call is timed. Every request and engine commit stays in the tape.

Run `python -m dev.s178.branch_gate capture --help` for arguments, then
`python -m dev.s178.branch_gate read --help` to check the saved tape.
A resumed capture reuses complete matching pairs on the same host. A partial
line requires disposition before capture can continue.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
from statistics import median, quantiles
import subprocess
import sys
from time import perf_counter_ns
from unittest.mock import patch

SCHEMA = "s178-branch-gate-v1"
MIN_DEALS = 150
MIN_PLAYS = 1000
CARDS_PER_SEAT = 25
DEAL_CALLS = 4 * CARDS_PER_SEAT
PREPLAY_CALLS = DEAL_CALLS + 4 + 1
ARMS = ("base", "head")
PLAY_KINDS = ("lead", "follow")
REPO = Path(__file__).resolve().parents[2]


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class _TimedBot:
    def __init__(self, bot, calls):
        self.bot, self.calls = bot, calls

    def __getattr__(self, name):
        return getattr(self.bot, name)

    def _call(self, kind, method, receipt, rnd, seat, *args, **kwargs):
        hand = len(rnd.hands[seat]) if kind in PLAY_KINDS else None
        action = getattr(self.bot, method)
        started = perf_counter_ns()
        cards = action(rnd, seat, *args, **kwargs)
        elapsed = perf_counter_ns() - started
        rec = getattr(self.bot, receipt, None)
        if rec is None and kind not in ("declare", "final-declare"):
            raise ValueError(f"missing served {kind} decision record")
        rec = rec or {}
        fallback = rec.get("fallback_reason") or rec.get("belief_fallback_any")
        if rec.get("work_complete") is False:
            fallback = rec.get("reason") or "incomplete search"
        self.calls.append(dict(
            kind=kind, seat=seat, request=None if cards is None else list(cards),
            hand=hand, ns=elapsed, fallback=bool(fallback),
            greedy_cut=bool(rec.get("leaf_greedy_deadline_fired")),
        ))
        return cards

    def decide_declare(self, rnd, seat, final=False):
        kind = "final-declare" if final else "declare"
        return self._call(kind, "decide_declare", "last_declare_record", rnd, seat, final=final)

    def decide_bury(self, rnd, seat):
        return self._call("bury", "decide_bury", "last_bury_record", rnd, seat)

    def decide_play(self, rnd, seat):
        kind = "follow" if rnd.trick.plays else "lead"
        return self._call(kind, "decide_play", "last_decision_record", rnd, seat)


def _capture_deal(census, side, seed, seed0):
    from shengji.ai import env
    from shengji.train.data import deal_key

    calls, deck = [], None
    notify = env.observe_committed_play

    class TimedSide:
        def __init__(self):
            self.env = side.env

        def make(self, seed):
            return _TimedBot(side.make(seed), calls)

    def observe(rnd, bots):
        nonlocal deck
        notify(rnd, bots)
        if deck is None:
            deck = deal_key(rnd.deck)
        trick = rnd.trick if rnd.trick is not None and rnd.trick.plays else rnd.last_trick
        committed = trick.plays[-1]
        if calls[-1]["seat"] != committed.seat or "committed" in calls[-1]:
            raise ValueError("logged move and engine commit are out of order")
        calls[-1]["committed"] = list(committed.cards)

    with patch.object(env, "observe_committed_play", observe):
        tape = census.play_deal(seed, seed0, TimedSide(), instrument=False)
    del tape["moves"]
    return dict(tape, deal_key=deck, calls=calls)


def _worker(args):
    # Load only the shared tape helper before selecting this worker's source.
    sys.path.insert(0, str(REPO))
    from dev.s177.off_identity import _source

    _source(args.source.resolve(), args.head)
    from dev.s171 import census
    from shengji.engine import fast
    from shengji.train import policy_value_search

    source = args.source.resolve()
    if (Path(census.__file__).resolve() != source / "dev/s171/census.py"
            or Path(policy_value_search.__file__).resolve() !=
            source / "server/shengji/train/policy_value_search.py"
            or not fast.is_active()
            or Path(fast._fast.__file__).resolve().parent != source / "server/shengji/engine"):
        raise ValueError("worker needs census, policy and compiled engine from its selected checkout")
    opt_in = args.arm == "head"
    env = census.served_env(args.inputs, overrides=("lgfr",) if opt_in else ())
    side = census.Side(env)
    bot = side.make(0)
    if (getattr(bot, "leaf_greedy_branch_reuse", False) is not opt_in
            or bot.policy_name.endswith("-lgfr") is not opt_in
            or bot.serving_budget_seconds != 3 or bot.leaf_greedy_deadline_ms != 2000):
        raise ValueError("worker did not build the requested R55 arm and deadlines")
    print(_json(dict(head=args.head, policy=side.name, release=census.RELEASE, compiled=True)), flush=True)
    for line in sys.stdin:
        seed = int(line)
        print(_json(_capture_deal(census, side, seed, args.seed0)), flush=True)


def _request(worker, seed):
    print(seed, file=worker.stdin, flush=True)
    return json.loads(worker.stdout.readline())


def _arm_order(index):
    return ARMS if index % 2 == 0 else ARMS[::-1]


def capture(args):
    if args.deals < MIN_DEALS or not 0 <= args.warmup < args.seed0:
        raise ValueError("capture requires at least 150 deals and an earlier warm-up seed")
    if args.base_head == args.head:
        raise ValueError("base and head must be distinct source commits")
    workers = {}
    with args.out.open("r+" if args.resume else "x+") as stream, ExitStack() as stack:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            headers = {}
            for arm, source, head in (("base", args.base_source, args.base_head),
                                      ("head", args.source, args.head)):
                cmd = [sys.executable, "-BI", str(Path(__file__).resolve()), "worker", "--arm", arm,
                       "--source", str(source), "--head", head, "--seed0", str(args.seed0)]
                for path in args.inputs:
                    cmd.extend(("--inputs", str(path)))
                worker_env = dict(os.environ, SHENGJI_FAST="1", OPENBLAS_NUM_THREADS="1",
                                  OMP_NUM_THREADS="1", VECLIB_MAXIMUM_THREADS="1",
                                  MKL_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1")
                worker = stack.enter_context(subprocess.Popen(
                    cmd, env=worker_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
                workers[arm] = worker
                headers[arm] = json.loads(worker.stdout.readline())
            header = dict(schema=SCHEMA, seed0=args.seed0, deals=args.deals,
                          warmup=args.warmup, host=os.uname().nodename, arms=headers)
            _check_header(header, args.base_head, args.head)
            if args.resume:
                keys = _existing_pairs(stream, header)
            else:
                keys = set()
                print(_json(header), file=stream, flush=True)
            start = len(keys)
            if start < args.deals:
                for arm in ARMS:
                    _request(workers[arm], args.warmup)
            for index in range(start, args.deals):
                seed = args.seed0 + index
                order = _arm_order(index)
                pair = {arm: _request(workers[arm], seed) for arm in order}
                row = dict(order=list(order), arms=pair)
                print(_json(row), file=stream, flush=True)
                key, _, _ = _pair(row, seed, order)
                _add_key(keys, key, seed)
        finally:
            for worker in workers.values():
                worker.stdin.close()
        if any(worker.wait() for worker in workers.values()):
            raise ValueError("capture worker did not terminate successfully")


def _check_header(header, base, head):
    if (header.get("schema") != SCHEMA or type(header.get("deals")) is not int
            or header["deals"] < MIN_DEALS or type(header.get("seed0")) is not int
            or type(header.get("warmup")) is not int or not 0 <= header["warmup"] < header["seed0"]
            or not isinstance(header.get("host"), str) or not header["host"]):
        raise ValueError("invalid scope or fewer than 150 distinct deals")
    if base == head or not all(re.fullmatch(r"[a-f0-9]{40}", sha) for sha in (base, head)):
        raise ValueError("comparison needs distinct full base and head hashes")
    for arm, sha in zip(ARMS, (base, head), strict=True):
        row = header["arms"][arm]
        if row["head"] != sha or row["release"] != 55 or row["compiled"] is not True:
            raise ValueError(f"{arm} capture differs from the pinned compiled R55 source")
    policies = header["arms"]
    if policies["head"]["policy"] != policies["base"]["policy"] + "-lgfr":
        raise ValueError("expected the R55 control and lgfr policy identities")


def _existing_pairs(stream, header):
    line = stream.readline()
    if not line.endswith("\n") or json.loads(line) != header:
        raise ValueError("resume requires the exact saved tape header")
    keys = {key for key, _, _ in _pairs(stream, header)}
    stream.seek(0, os.SEEK_END)
    return keys


def _identity(tape, seed):
    if (tape["seed"] != seed or tape.get("schema") != "s171-census-deal-v1"
            or not re.fullmatch(r"deck:[a-f0-9]{64}", tape.get("deal_key") or "")
            or type(tape.get("winner_team")) is not int or tape["winner_team"] not in (0, 1)
            or type(tape.get("level_change")) is not int or tape["level_change"] < 0):
        raise ValueError(f"seed {seed}: incomplete deal or round outcome")
    calls = tape["calls"]
    phases = [(row["kind"], row["seat"]) for row in calls[:PREPLAY_CALLS]]
    expected = [("declare", i % 4) for i in range(DEAL_CALLS)] + [
        ("final-declare", i) for i in range(4)] + [("bury", tape["banker"])]
    if phases != expected:
        raise ValueError(f"seed {seed}: invalid declaration and bury sequence")
    consumed = Counter()
    for index, row in enumerate(calls):
        if (type(row["ns"]) is not int or row["ns"] < 0 or row["fallback"] is not False
                or type(row["greedy_cut"]) is not bool):
            raise ValueError(f"seed {seed}: invalid clock or fault in call {index}")
        if index < PREPLAY_CALLS:
            continue
        seat, cards = row["seat"], row["committed"]
        kind = "lead" if (index - PREPLAY_CALLS) % 4 == 0 else "follow"
        if (row["kind"] != kind or type(seat) is not int or not 0 <= seat < 4
                or row["hand"] != CARDS_PER_SEAT - consumed[seat] or not cards
                or Counter(cards) - Counter(row["request"])):
            raise ValueError(f"seed {seed}: invalid play or commit at call {index}")
        consumed[seat] += len(cards)
    if consumed != {seat: CARDS_PER_SEAT for seat in range(4)}:
        raise ValueError(f"seed {seed}: incomplete play tape")
    return {**tape, "calls": [{k: v for k, v in call.items() if k not in ("ns", "greedy_cut")}
                             for call in calls]}


def _pair(row, seed, order):
    if row["order"] != list(order):
        raise ValueError(f"seed {seed}: arm order did not alternate")
    control, candidate = (row["arms"][arm] for arm in ARMS)
    if _json(_identity(control, seed)) != _json(_identity(candidate, seed)):
        raise ValueError(f"seed {seed}: requested moves, committed cards or round outcomes differ")
    return control["deal_key"], control["calls"], candidate["calls"]


def _add_key(keys, key, seed):
    if key in keys:
        raise ValueError(f"seed {seed}: duplicate deal key")
    keys.add(key)


def _pairs(stream, header):
    keys = set()
    for index, line in enumerate(stream):
        seed = header["seed0"] + index
        if index >= header["deals"]:
            raise ValueError("tape contains extra deal rows")
        if not line.endswith("\n"):
            raise ValueError(f"partial tape row at seed {seed}")
        key, control, candidate = _pair(json.loads(line), seed, _arm_order(index))
        _add_key(keys, key, seed)
        yield key, control, candidate


def _timing(values):
    p90 = values[0] if len(values) == 1 else quantiles(values, n=10, method="inclusive")[-1]
    return dict(n=len(values), median_ms=median(values) / 1e6, p90_ms=p90 / 1e6)


def read(stream, base, head):
    header = json.loads(stream.readline())
    _check_header(header, base, head)
    times = {arm: defaultdict(list) for arm in ARMS}
    cuts = dict.fromkeys(ARMS, 0)
    deals = 0
    for _, control, candidate in _pairs(stream, header):
        deals += 1
        for arm, calls in zip(ARMS, (control, candidate), strict=True):
            for call in calls:
                kind = call["kind"]
                times[arm][kind].append(call["ns"])
                if kind == "lead" and call["hand"] == 8:
                    times[arm]["eight-card-lead"].append(call["ns"])
                cuts[arm] += int(call["greedy_cut"])
    if deals != header["deals"]:
        raise ValueError(f"missing tape row for seed {header['seed0'] + deals}")
    plays = sum(len(times["base"][kind]) for kind in PLAY_KINDS)
    if plays < MIN_PLAYS:
        raise ValueError("timing requires at least 1000 play decisions per arm")
    return dict(identity="IDENTICAL", deals=deals, play_decisions_per_arm=plays,
                greedy_deadline_cuts=cuts,
                timing={arm: {kind: _timing(values) for kind, values in stages.items() if values}
                        for arm, stages in times.items()})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    record = modes.add_parser("capture")
    worker = modes.add_parser("worker")
    for command in (record, worker):
        command.add_argument("--source", type=Path, required=True)
        command.add_argument("--head", required=True)
        command.add_argument("--seed0", type=int, required=True)
        command.add_argument("--inputs", type=Path, action="append", required=True)
    worker.add_argument("--arm", choices=ARMS, required=True)
    record.add_argument("--base-source", type=Path, required=True)
    record.add_argument("--base-head", required=True)
    record.add_argument("--deals", type=int, default=MIN_DEALS)
    record.add_argument("--warmup", type=int, required=True)
    record.add_argument("--out", type=Path, required=True)
    record.add_argument("--resume", action="store_true",
                        help="append to an exact tape with complete paired rows")
    summary = modes.add_parser("read")
    summary.add_argument("--tape", type=Path, required=True)
    summary.add_argument("--base-head", required=True)
    summary.add_argument("--head", required=True)
    args = parser.parse_args(argv)
    try:
        if args.mode == "worker":
            _worker(args)
        elif args.mode == "capture":
            capture(args)
        else:
            with args.tape.open() as stream:
                print(_json(read(stream, args.base_head, args.head)))
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"REFUSED: {exc}\n")


if __name__ == "__main__":
    main()
