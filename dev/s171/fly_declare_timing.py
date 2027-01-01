"""Time the actual room deal and first play on an isolated Fly image."""
import argparse
import asyncio
import copy
import json
import os
from pathlib import Path
import random
import resource
import sys
import time
from unittest.mock import patch

import declare_duel as dev
from fly_declare_admission import APP
from shengji import releases
from shengji.ai import belief_numpy
from shengji.api import server as srv
from shengji.engine.round import HAND_SIZE
from shengji.engine.game import Game
from shengji.eval import served_config
import ultra_declare_timing as ultra

DECLARE_CLOSE_EXCESS_LIMIT = 1.0
BD_ONLY_WORLDS = 16


class SeatBots:
    """Select the paired policy per seat and copy only the active policy."""

    def __init__(self, bots, side_of, calls, declarations, details, seat=0, *,
                 receipt_for=dev.duel._receipt, comparison=None, admitted_started=None, trace=None,
                 comparison_view=None):
        self.bots = bots
        self.side_of = side_of
        self.calls = calls
        self.declarations = declarations
        self.details = details
        self.seat = seat
        self.receipt_for = receipt_for
        self.comparison = comparison
        self.comparison_view = comparison_view
        self.admitted_started = admitted_started
        self.trace = trace

    def __deepcopy__(self, memo):
        copied = list(self.bots)
        copied[self.seat] = copy.deepcopy(copied[self.seat], memo)
        return SeatBots(copied, self.side_of, self.calls, self.declarations, self.details, self.seat,
                        receipt_for=self.receipt_for, comparison=self.comparison,
                        admitted_started=self.admitted_started, trace=self.trace,
                        comparison_view=self.comparison_view)

    def __getattr__(self, key):
        return getattr(self.bots[self.seat], key)

    def declare_gate(self, rnd, seat, final=False):
        self.seat = seat
        gate = self.bots[seat].declare_gate(rnd, seat, final)
        if self.admitted_started is not None and gate[1]:
            self.admitted_started[len(self.calls)] = time.perf_counter()
        return gate

    def decide_declare(self, rnd, seat, final=False):
        bot = self.bots[seat]
        if self.trace is not None:
            cards = bot.decide_declare(rnd, seat, final)
            self.trace.evaluated(seat, bot.last_declare_record, final=final,
                                 hand_cards=len(rnd.hands[seat]), round_snapshot=rnd, choice=cards)
            return cards
        observer = dev.duel.declare_observer(bot, bot.decide_declare, self.side_of,
                                            self.calls, self.declarations, details=self.details,
                                            receipt_for=self.receipt_for, comparison=self.comparison,
                                            comparison_view=self.comparison_view)
        return observer(rnd, seat, final)


class TimingRoom(srv.Room):
    def log_event(self, kind, **fields):
        if self.continuation is not None and kind in ("bury", "play", "round_end"):
            self.continuation(kind, fields, self.bot)
        if self.trace is not None:
            if kind == "model_search" and fields.get("phase") == "declare":
                self.trace.event(fields["seat"], fields["event"], fields["elapsed_seconds"])
            elif kind == "declare_decision":
                seat = fields["seat"]
                self.trace.committed(seat, fields["record"], hand_cards=len(self.round.hands[seat]))
            elif kind == "declare":
                self.visible_declares.append(dict(seat=fields["seat"], cards=sorted(fields["cards"])))
        if kind == "declare_decision":
            self.committed_declares.append((fields["seat"], fields["record"]))
            if self.bot.admitted_started is not None:
                call = len(self.bot.calls) - 1
                self.admitted_wall.append(time.perf_counter() - self.bot.admitted_started.pop(call))
        elif kind == "trump":
            self.declared_at = time.perf_counter()
        elif kind == "play" and self.first_play is None:
            self.first_play = time.perf_counter()


async def timed_mirror(seed, mirror, defender, candidate, scratch, *, seed0=dev.SEED0,
                       receipt_for=dev.duel._receipt, compare_choices=False, trace_admissions=False,
                       continuation=None, comparison_view=None):
    kind, rank, fixed = dev.duel.round_plan(seed - seed0)
    game = Game(random.Random(seed), start_level=rank)
    game.banker = fixed
    rnd = game.start_round()
    if rnd.trump_rank != rank or rnd.banker != fixed or rnd.first_round != (fixed is None):
        raise ValueError("room started a different round from the paired plan")
    side_of = ["ex" if seat % 2 == mirror else "def" for seat in range(4)]
    bots = [(candidate if side == "ex" else defender).make(dev.duel.seat_seed(seed, seat))
            for seat, side in enumerate(side_of)]
    calls, declarations, details = [], [], []
    if compare_choices and trace_admissions:
        raise ValueError("choose sequential choice traces or asynchronous admission traces")
    comparison = [] if compare_choices else None
    trace = None
    if trace_admissions:
        from declare_admission_trace import DeclareAdmissionTrace

        trace = DeclareAdmissionTrace(receipt_for)
    bot = SeatBots(bots, side_of, calls, declarations, details, receipt_for=receipt_for,
                   comparison=comparison, admitted_started={} if compare_choices else None, trace=trace,
                   comparison_view=comparison_view)
    room = TimingRoom(code="S171FLY", game=game, bot=bot,
                      seats=[srv.Seat(str(i), is_bot=True) for i in range(4)],
                      log_dir=scratch)
    room.index_round()
    room.committed_declares = []
    room.admitted_wall = []
    room.trace = trace
    room.continuation = continuation
    room.visible_declares = []
    room.declared_at = room.first_play = None

    frames = []
    broadcast = srv.broadcast
    paced_step = srv._paced_bot_step

    async def observe_broadcast(active_room):
        await broadcast(active_room)
        if rnd.phase in ("deal", "declare"):
            dealt = sum(map(len, rnd.hands))
            if dealt > len(frames):
                if dealt != len(frames) + 1:
                    raise ValueError("the room skipped a card frame")
                frames.append(time.perf_counter())

    async def observe_paced_step(active_room, seat, **kwargs):
        if continuation is None and active_room.first_play is not None:
            return None
        if continuation is not None:
            kwargs["minimum_turn_seconds"] = 0.0
        active_room.bot.seat = seat
        return await paced_step(active_room, seat, **kwargs)

    with (patch.object(srv, "broadcast", observe_broadcast),
          patch.object(srv, "_paced_bot_step", observe_paced_step)):
        await srv.run_deal(room)
        if room.bot_task is None:
            raise ValueError("the deal did not start the first bot turn")
        await room.bot_task
    if len(frames) != 4 * HAND_SIZE or room.declared_at is None or room.first_play is None:
        raise ValueError("the room did not publish all cards, close declarations and commit one legal play")
    if continuation is None and (rnd.phase != "play" or len(rnd.trick.plays) != 1):
        raise ValueError("timing room did not stop after its first committed play")
    if continuation is not None and (rnd.phase != "round_end" or game.result is None):
        raise ValueError("strength room did not score a completed round")
    expected = [(row["seat"], row["receipt"]) for row in declarations]
    actual = [(seat, dev.duel._json_safe(receipt_for("declare", record)))
              for seat, record in room.committed_declares]
    if trace is None and actual != expected:
        raise ValueError("declaration receipts differ from committed room decisions")
    row = dict(mirror=mirror, ex_team=mirror, round_kind=kind, trump_rank=rank,
                planned_banker=fixed, banker=rnd.banker, declare_calls=calls,
                declares=declarations, declare_details=details,
                declare_worlds={"def": bots[1 - mirror].value_declare_worlds,
                                "ex": bots[mirror].value_declare_worlds},
                names={"def": defender.name, "ex": candidate.name},
                card_gaps=[after - before for before, after in zip(frames, frames[1:])],
                first_card_to_declare_close=room.declared_at - frames[0],
                first_card_to_play=room.first_play - frames[0])
    if comparison is not None:
        if bot.admitted_started or len(room.admitted_wall) != len(declarations):
            raise ValueError("admission and committed room timing differ")
        row["declare_comparison"] = comparison
        row["deal_key"] = dev.duel.deal_key(rnd.deck)
        row["admitted_wall"] = room.admitted_wall
    if trace is not None:
        declared = [dict(seat=entry["seat"], cards=sorted(entry["cards"]))
                    for entry in rnd.declarations]
        if room.visible_declares != declared:
            raise ValueError("public declare events differ from the committed round")
        row["declare_admissions"] = trace.finish(frames[0])
        row["committed_declare_count"] = len(room.committed_declares)
        row["visible_declares"] = declared
        row["declared_contract"] = dict(banker=rnd.banker, trump_suit=rnd.trump_suit,
                                        trump_is_nt=rnd.trump_is_nt)
        row["deal_key"] = dev.duel.deal_key(rnd.deck)
    return row


async def collect(defender_env, candidate_envs, scratch, held):
    arms = ("BD",) if set(candidate_envs) == {"BD"} else dev.DEV_ARMS
    if set(candidate_envs) != set(arms):
        raise ValueError(f"expected declaration timing arms {arms}")
    defender = dev.duel.Side(defender_env)
    candidates = {arm: dev.duel.Side(env) for arm, env in candidate_envs.items()}
    slots = {arm: {} for arm in arms}
    # Pair the same seed and mirror across arms and alternate arm order by seed.
    for index in range(ultra.DEALS):
        seed = dev.SEED0 + index
        for arm in arms:
            slots[arm][seed] = []
        order = arms[::1 if index % 2 == 0 else -1]
        for mirror in (0, 1):
            for arm in order:
                if held.exists():
                    raise ValueError("HOLD before next timed room")
                slots[arm][seed].append(await asyncio.wait_for(
                    timed_mirror(seed, mirror, defender, candidates[arm], scratch), timeout=45))
        print(f"completed {index + 1}/{ultra.DEALS} paired deals", file=sys.stderr, flush=True)
    return slots


def declare_counts(slots):
    counts = {arm: {side: dict(admitted=0, abandoned=0, fallback=0)
                    for side in dev.readout.SIDES} for arm in slots}
    for arm, seeds in slots.items():
        for rows in seeds.values():
            for row in rows:
                for declaration in row["declares"]:
                    counter = counts[arm][declaration["side"]]
                    counter["admitted"] += 1
                    counter["abandoned"] += declaration["evaluated"] is not True
                    counter["fallback"] += declaration["fallback_reason"] is not None
    return counts


def summarize(slots, *, sized_names=None, bd_only=False):
    if bd_only and sized_names is None:
        raise ValueError("BD-only timing requires the 16-world policy names")
    if sized_names is None:
        report = ultra.summarize(slots)
    else:
        import declare_budget

        report = ultra.timing_report(slots, sized_names, expected_worlds=declare_budget.EXPECTED_WORLDS,
                                     bd_only=bd_only)
        if bd_only:
            report["candidate_arms"] = ["BD"]
        for arm, all_sides in report["timing"].items():
            for side in dev.readout.SIDES:
                if all_sides[side]["admitted"] is None:
                    raise ValueError(f"{arm}: no {side} declarations admitted")
        report["declare_worlds"] = dict(declare_budget.EXPECTED_WORLDS)
        report["declare_p99_limit"] = dev.BAR_DECLARE_P99
    report["declares"] = declare_counts(slots)
    gap_count = 4 * HAND_SIZE - 1
    nominal_deal_seconds = gap_count * srv.DEAL_DELAY
    max_gap_limit = srv.DEAL_DELAY + dev.BAR_DECLARE_P99
    close_by_arm = {}
    room_timing = {}
    for arm in slots:
        rows = [row for seed in sorted(slots[arm]) for row in slots[arm][seed]]
        first_play, declare_close, gaps, max_gaps, declaration_totals = [], [], [], [], []
        for row in rows:
            play = row.get("first_card_to_play")
            close = row.get("first_card_to_declare_close")
            card_gaps = row.get("card_gaps")
            if (not isinstance(card_gaps, list) or len(card_gaps) != gap_count
                    or any(not dev.readout._timing(gap) for gap in card_gaps)
                    or not dev.readout._timing(close) or not dev.readout._timing(play)
                    or not sum(card_gaps) <= close <= play):
                raise ValueError("incomplete or inconsistent room cadence record")
            first_play.append(play)
            declare_close.append(close)
            gaps.extend(card_gaps)
            max_gaps.append(max(card_gaps))
            declaration_totals.append(sum(call["seconds"] for call in row["declare_details"]))
        close_by_arm[arm] = declare_close
        max_gap_summary = dev.readout.latency(max_gaps)
        room_timing[arm] = {
            "first_card_to_declare_close": dev.readout.latency(declare_close),
            "declare_close_excess_over_nominal": dev.readout.latency(
                [close - nominal_deal_seconds for close in declare_close]),
            "first_card_to_play": dev.readout.latency(first_play),
            "card_gaps": dev.readout.latency(gaps),
            "max_card_gap_per_round": max_gap_summary,
            "max_card_gap_p99_within_limit": max_gap_summary["p99"] <= max_gap_limit,
            "declare_per_round_all_seats": dev.readout.latency(declaration_totals),
        }
    report["room_timing"] = room_timing
    report["max_card_gap_p99_limit"] = max_gap_limit
    if not bd_only:
        delta = [a - bd for a, bd in zip(close_by_arm["A"], close_by_arm["BD"], strict=True)]
        report["declare_close_a_minus_bd"] = dev.readout.latency(delta)
        report["declare_close_p99_limit"] = DECLARE_CLOSE_EXCESS_LIMIT
        report["declare_close_p99_within_limit"] = (
            report["declare_close_a_minus_bd"]["p99"] <= DECLARE_CLOSE_EXCESS_LIMIT)
    # Every timed candidate must clear the admitted-call latency limit.
    admitted_p99_pass = {
        arm: (report["timing"][arm]["ex"]["admitted"] or {}).get("p99", float("inf")) <= dev.BAR_DECLARE_P99
        for arm in slots
    }
    report["declare_p99_within_limit"] = all(admitted_p99_pass.values())
    if sized_names is not None:
        report["declare_p99_within_limit_by_arm"] = admitted_p99_pass
    return report


def build_arms(inputs, *, candidate_worlds=dev.readout.DECLARE_WORLDS, bd_only=False):
    if bd_only and candidate_worlds != BD_ONLY_WORLDS:
        raise ValueError(f"BD-only timing requires {BD_ONLY_WORLDS} declaration worlds")
    manifest = releases.load(55)
    env = releases.local_env(manifest, releases.package_paths(manifest, inputs))
    if served_config.registry_name(env) != manifest["bot_name"]:
        raise ValueError("registry does not reconstruct served R55")
    candidates = {}
    for arm in (("BD",) if bd_only else dev.DEV_ARMS):
        candidate = served_config.apply_overrides(env, dev.ARMS[arm])
        candidate["SHENGJI_BOT"] = served_config.registry_name(candidate)
        if dev.names(env, candidate) != dev.expected_names()[arm]:
            raise ValueError(f"{arm} recipe differs from the reviewed timing arm")
        candidates[arm] = candidate
    if candidate_worlds != dev.readout.DECLARE_WORLDS:
        import declare_budget

        if candidate_worlds != declare_budget.CANDIDATE_WORLDS:
            raise ValueError("unsupported declaration budget")
        candidates = {
            arm: declare_budget.reduced_candidate_env(arm, candidate) for arm, candidate in candidates.items()
        }
    return env, candidates


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--candidate-worlds", type=int, choices=(16, 64), default=dev.readout.DECLARE_WORLDS)
    parser.add_argument("--bd-only", action="store_true")
    args = parser.parse_args(argv)
    if args.bd_only and args.candidate_worlds != BD_ONLY_WORLDS:
        parser.error(f"--bd-only requires --candidate-worlds {BD_ONLY_WORLDS}")
    if (sys.platform != "linux" or os.environ.get("FLY_APP_NAME") != APP
            or not os.environ.get("FLY_MACHINE_ID") or not dev.fast.is_active()
            or belief_numpy._native_erf is None):
        parser.error("isolated Fly guest with compiled engine and native GELU is required")
    if srv.DEAL_DELAY != 0.2:
        parser.error("expected the served 0.2 second card cadence")
    # Data files travel in the timing packet; Python policy code loads from the image.
    releases.RELEASES_DIR = dev.ROOT / "server/releases"
    dev.check_seed_window(dev.SEED0)
    env, candidates = build_arms(args.inputs, candidate_worlds=args.candidate_worlds, bd_only=args.bd_only)
    sized_names = None
    if args.candidate_worlds != dev.readout.DECLARE_WORLDS:
        sized_names = {arm: dev.names(env, candidate) for arm, candidate in candidates.items()}
    slots = asyncio.run(collect(env, candidates, args.scratch, args.scratch / "launcher.HOLD"))
    try:
        result = summarize(slots, sized_names=sized_names, bd_only=args.bd_only)
    except ValueError as exc:
        print(json.dumps(dict(valid=False, reason=str(exc), declares=declare_counts(slots))), flush=True)
        return 4
    result.update(valid=True, machine=os.environ["FLY_MACHINE_ID"],
                  rss_peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    print(json.dumps(result, allow_nan=False), flush=True)
    passes = (
        result["declare_p99_within_limit"]
        and (args.bd_only or result["declare_close_p99_within_limit"])
        and all(arm["max_card_gap_p99_within_limit"] for arm in result["room_timing"].values())
    )
    return 0 if passes else 3


if __name__ == "__main__":
    raise SystemExit(main())
