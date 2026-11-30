"""Exercise one fixed-banker declaration through the R55 recipes and their serving budgets."""
import argparse
import json
from pathlib import Path
import random
import time

import declare_duel as dev
import site_evidence
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.round import Round


def position():
    game = Round(dev.duel.RANKS[5], 1, random.Random(5))
    heuristic = HeuristicBot()
    while game.phase == "deal":
        seat, _, _ = game.deal_next()
        if game.declare_options(seat) and heuristic.decide_declare(game, seat) is None:
            return game, seat
    raise RuntimeError("fixture has no skipped fixed-banker chance")


def measure(arm, env):
    if not dev.fast.is_active():
        raise ValueError("the R55 timing fixture needs the compiled engine")
    rnd, seat = position()
    bot = dev.duel.Side(env).make(dev.duel.seat_seed(5, seat))
    with dev.served_config.process_env(env):
        _, admitted = bot.declare_gate(rnd, seat)
        start = time.perf_counter()
        chosen = bot.decide_declare(rnd, seat)
        seconds = time.perf_counter() - start
    if chosen is not None and chosen not in rnd.declare_options(seat):
        raise ValueError("illegal declaration")
    rec = bot.last_declare_record
    out = dict(admitted=admitted, seconds=seconds, seat=seat, cards_dealt=sum(map(len, rnd.hands)))
    if arm == "BD":
        if admitted or rec is not None:
            raise ValueError("control unexpectedly evaluated the skipped chance")
        return out
    if not admitted or rec["gate"] != "every":
        raise ValueError("every-chance gate did not reach the value stage")
    nested = rec.get("served_bury") or {}
    out.update(evaluated=rec["evaluated"], completed=rec["worlds_completed"],
               fallback=rec["fallback_reason"], error=rec.get("fallback_error"),
               leaf=rec["leaf_first_trick"], nested_counters={k: v for k, v in nested.items()
               if type(v) is int}, unified_rows=(rec.get("unified_value") or {}).get("rows"))
    if rec["evaluated"]:
        if out["completed"] != rec["worlds"] or rec["leaf_first_trick_fallbacks"] != 0:
            raise ValueError("incomplete baseline leaf evaluation")
        receipt = site_evidence.project("declare", rec)
        site_evidence.validate(receipt, "declare", True)
        if arm == "B":
            if (rec["leaf_first_trick"] != "policy" or not nested.get("bury_calls")
                    or nested.get("bury_belief_fallbacks") != 0
                    or nested.get("bury_belief_worlds") != nested["bury_calls"] * nested["model_worlds"]):
                raise ValueError("nested chooser did not complete its belief-based draws")
        out["validated_rows"] = receipt["expected_rows"]
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, action="append", type=Path)
    args = parser.parse_args()
    defender, mappings = dev.control_env(args.inputs)
    for arm in dev.ARMS:
        env = dev.candidate_env(arm, defender, mappings)
        print(json.dumps({"arm": arm, **measure(arm, env)}, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
