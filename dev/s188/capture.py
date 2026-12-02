"""Capture a paired S188 deal through the R55rsc declaration and bury policy."""

import argparse
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import random
import subprocess
import sys
from time import perf_counter_ns
from unittest.mock import patch

SCHEMA = "s188-site-deal-v1"


def _activate_checkout(checkout, expected_head):
    """Load policy and engine code from one clean checkout in a fresh process."""
    def git(*args):
        return subprocess.check_output(["git", "-C", checkout, *args], text=True).strip()

    if Path(git("rev-parse", "--show-toplevel")).resolve() != checkout:
        raise ValueError("checkout must be a repository root")
    head = git("rev-parse", "HEAD")
    if head != expected_head or git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("checkout must be clean at the expected full commit SHA")
    if "shengji" in sys.modules or "dev" in sys.modules:
        raise ValueError("checkout must be selected before importing Shengji code")

    sys.path[:0] = [str(checkout / part) for part in ("server", "dev/s170", "dev/s167", ".")]
    os.environ["SHENGJI_FAST"] = "1"
    import shengji
    from shengji.ai import unified_numpy
    from shengji.engine import _fast, fast
    from shengji.train import pv_search_policy, unified_slots

    server = checkout / "server"
    for module in (shengji, _fast, unified_numpy, pv_search_policy, unified_slots):
        if not Path(module.__file__).resolve().is_relative_to(server):
            raise ValueError(f"{module.__name__} loaded outside the chosen checkout")
    if not fast.is_active():
        raise ValueError("S188 requires the compiled engine")


def _position_key(position, seat):
    """Identify scored leaves before their floating-point values enter any ballot."""
    if position.phase != "play" or len(position.history) != 1:
        raise ValueError("site value has no completed first trick")
    trick = position.history[0]
    return [
        int(seat), position.banker, position.trump_rank, position.trump_suit,
        position.trump_is_nt, position.declaration, position.hands, position.buried,
        position.turn, position.attacker_points, trick.leader, trick.winner, trick.points,
        [[play.seat, play.cards] for play in trick.plays],
    ]


def _pack_calls(calls, candidates):
    """Keep scorer invocation boundaries and argument order in the digest."""
    batches = []
    values = []
    for positions, seats, scores in calls:
        if len(positions) != len(seats) or scores.shape != (len(positions),) or not len(scores):
            raise ValueError("site scorer has incomplete or malformed leaf coverage")
        batch = scores.tolist()
        if not all(map(isfinite, batch)):
            raise ValueError("site scorer returned a non-finite leaf")
        batches.append([_position_key(pos, seat) for pos, seat in zip(positions, seats, strict=True)])
        values.extend(batch)
    data = json.dumps([candidates, batches], separators=(",", ":"), sort_keys=True, allow_nan=False)
    return sha256(data.encode()).hexdigest(), values


def _check_receipt(bot, site, seat, final, cards, admitted, calls):
    import site_evidence

    record = getattr(bot, f"last_{site}_record")
    if not admitted:
        if record is not None or calls:
            raise ValueError("unadmitted declare ran the site scorer")
        return None, 0

    receipt = site_evidence.project(site, record)
    site_evidence.validate(receipt, site, enabled=True)
    if record["leaf_first_trick_fallbacks"] != 0 or record.get("bury_belief_fallbacks", 0):
        raise ValueError(f"{site} used a fallback inside a completed decision")
    if site == "declare":
        if (record["seat"] != seat or record["final"] is not final
                or record["worlds"] != bot.value_declare_worlds):
            raise ValueError("declare receipt disagrees with the invocation")
        expected = record["played"].split() if record["played"] != "PASS" else []
        candidates = record["outcomes"]
    else:
        if record["model_worlds"] != bot.bury_config.model_worlds:
            raise ValueError("bury used the wrong world budget")
        candidates = record["candidates"]
        if len(candidates) != record["candidate_count"]:
            raise ValueError("bury receipt lost candidate identities")
        expected = candidates[record["picked_index"]]
    if cards != expected:
        raise ValueError(f"{site} receipt disagrees with the choice")
    return candidates, receipt["expected_rows"]


def capture_deal(side, *, seed0, index, source_head):
    """Play one mixed-schedule deal from first card through committing the bury."""
    import duel
    from shengji.eval import served_config
    from shengji.train import unified_slots
    from shengji.train.leaf_screen import _game_factory_for

    if index < 0:
        raise ValueError("deal index must be nonnegative")
    seed = seed0 + index
    _, rank, fixed = duel.round_plan(index)
    game = _game_factory_for(rank, fixed)(random.Random(seed))
    rnd = game.start_round()
    decisions = []
    calls = []
    score = unified_slots.site_values

    def capture_score(evaluator, positions, seats, site):
        values = score(evaluator, positions, seats, site)
        # The production scorer receives completed positions in fresh batches.
        # Preserve their order here and serialize after stopping the clock.
        calls.append((positions, seats, values))
        return values

    def decide(site, seat, final=False):
        bot = bots[seat]
        calls.clear()
        admitted = site == "bury" or bool(bot.declare_gate(rnd, seat, final=final)[1])
        start = perf_counter_ns()
        if site == "declare":
            choice = bot.decide_declare(rnd, seat, final=final)
        else:
            choice = bot.decide_bury(rnd, seat)
        elapsed = perf_counter_ns() - start
        cards = list(choice or [])
        candidates, expected_rows = _check_receipt(bot, site, seat, final, cards, admitted, calls)
        leaf_sha256, values = _pack_calls(calls, candidates)
        if len(values) != expected_rows:
            raise ValueError(f"{site} captured {len(values)} of {expected_rows} scored leaves")
        decisions.append(dict(site=site, seat=seat, final=final, admitted=admitted, choice=cards,
                              values=values, leaf_sha256=leaf_sha256, elapsed_ns=elapsed))
        return cards

    with served_config.process_env(side.env), patch.object(unified_slots, "site_values", capture_score):
        bots = [side.make(duel.seat_seed(seed, seat)) for seat in range(4)]
        while rnd.phase == "deal":
            seat, _, _ = rnd.deal_next()
            if cards := decide("declare", seat):
                rnd.declare(seat, cards)
        for seat in range(4):
            if cards := decide("declare", seat, final=True):
                rnd.declare(seat, cards)
        rnd.finalize_declare()
        rnd.bury(rnd.banker, decide("bury", rnd.banker))

    if rnd.phase != "play":
        raise ValueError("deal did not reach play after bury")
    outcome = dict(banker=rnd.banker, trump_suit=rnd.trump_suit, trump_rank=rnd.trump_rank,
                   kitty=list(rnd.buried))
    return dict(schema=SCHEMA, seed=seed, index=index, source_head=source_head,
                decisions=decisions, outcome=outcome)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--inputs", type=Path, action="append", required=True)
    parser.add_argument("--seed0", type=int, required=True)
    parser.add_argument("--index", type=int, required=True)
    parser.add_argument("--deals", type=int, default=1)
    args = parser.parse_args(argv)
    if args.index < 0 or args.deals < 1:
        parser.error("index must be nonnegative and deals must be positive")
    _activate_checkout(args.checkout.resolve(), args.head)

    import duel
    from dev.r55stack import stack_round

    _, env, _ = stack_round.side_envs(args.inputs, arm=stack_round.arms.REDUCED_STACK_ARM)
    side = duel.Side(env)
    for index in range(args.index, args.index + args.deals):
        row = capture_deal(side, seed0=args.seed0, index=index, source_head=args.head)
        print(json.dumps(row, separators=(",", ":"), allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
