"""Time the served R55rsc decisions through the committed bury of a deal."""

import argparse
import json
import os
from pathlib import Path
import random
import socket
from time import perf_counter_ns, time_ns

if __package__:
    from .capture import _activate_checkout, _check_receipt
else:
    from capture import _activate_checkout, _check_receipt

SCHEMA = "s188-site-timing-v1"


def time_deal(side, *, seed0, index, source_head, run_id):
    """Run the same mixed schedule as the identity capture without a scorer hook."""
    import duel
    from shengji.eval import served_config
    from shengji.train.leaf_screen import _game_factory_for

    if index < 0:
        raise ValueError("deal index must be nonnegative")
    start_ns = time_ns()
    load_start = list(os.getloadavg())
    seed = seed0 + index
    kind, rank, banker = duel.round_plan(index)
    game = _game_factory_for(rank, banker)(random.Random(seed))
    rnd = game.start_round()
    if (rnd.trump_rank, rnd.banker, rnd.first_round) != (rank, banker, kind == "first"):
        raise ValueError("round does not match the timing schedule")
    decisions = []

    def decide(site, seat, final=False):
        bot = bots[seat]
        if site == "declare":
            admitted = bool(bot.declare_gate(rnd, seat, final=final)[1])
            started = perf_counter_ns()
            choice = bot.decide_declare(rnd, seat, final=final)
            elapsed_ns = perf_counter_ns() - started
        else:
            admitted = True
            started = perf_counter_ns()
            choice = bot.decide_bury(rnd, seat)
            elapsed_ns = perf_counter_ns() - started

        cards = list(choice or [])
        _, scored_rows = _check_receipt(bot, site, seat, final, cards, admitted, ())
        if elapsed_ns <= 0:
            raise ValueError("decision duration must be positive")
        decisions.append(dict(site=site, seat=seat, final=final, admitted=admitted,
                              choice=cards, elapsed_ns=elapsed_ns, scored_rows=scored_rows))
        return cards

    with served_config.process_env(side.env):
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

    load_end = list(os.getloadavg())
    end_ns = time_ns()
    if rnd.phase != "play":
        raise ValueError("deal did not reach play after bury")
    outcome = dict(banker=rnd.banker, trump_suit=rnd.trump_suit, trump_rank=rnd.trump_rank,
                   kitty=list(rnd.buried))
    return dict(schema=SCHEMA, seed=seed, index=index, source_head=source_head, host=socket.gethostname(),
                run_id=run_id, start_ns=start_ns, end_ns=end_ns, load_start=load_start, load_end=load_end,
                decisions=decisions, outcome=outcome)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--inputs", type=Path, action="append", required=True)
    parser.add_argument("--seed0", type=int, required=True)
    parser.add_argument("--index", type=int, required=True)
    parser.add_argument("--deals", type=int, default=1)
    args = parser.parse_args(argv)
    if args.index < 0 or args.deals < 1:
        parser.error("index must be nonnegative and deals must be positive")
    if not args.run_id.strip():
        parser.error("--run-id must be nonempty")
    _activate_checkout(args.checkout.resolve(), args.head)

    import duel
    from dev.r55stack import stack_round

    _, env, _ = stack_round.side_envs(args.inputs, arm=stack_round.arms.REDUCED_STACK_ARM)
    side = duel.Side(env)
    for index in range(args.index, args.index + args.deals):
        row = time_deal(side, seed0=args.seed0, index=index, source_head=args.head, run_id=args.run_id)
        print(json.dumps(row, separators=(",", ":"), allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
