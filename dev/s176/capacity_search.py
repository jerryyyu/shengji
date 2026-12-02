"""Replay a recorded decision through R55 search with independent capacity draws."""
import argparse
import json
from collections import Counter
from operator import index
from pathlib import Path
from random import Random
from time import perf_counter

from dev.s176.independent_worlds import CapacityWorlds
from shengji.train.pv_search_policy import PVSearchPolicyError


def _bind_capacity_draw(bot, *, max_attempts, first_seed=None):
    """Bind the published snapshot law to the private bot for this replay."""
    if bot.oracle_worlds or bot.oracle_mix_k or bot.oracle_pin_q:
        raise ValueError("capacity replay requires public belief inputs")
    if not (bot.world_history_legal and bot.belief_worlds and bot.refusal_constraints):
        raise ValueError("capacity search requires history and learned belief worlds")
    max_attempts = index(max_attempts)
    if max_attempts < 0:
        raise ValueError("negative attempt limit")
    draws = []

    def sample(rnd, seat, mem, refusals, check_budget):
        if check_budget is not None:
            check_budget()
        start = perf_counter()
        seed = bot.sampler.rng.getrandbits(63)
        if first_seed is not None and not draws:
            seed = first_seed
        sampler = CapacityWorlds(rnd, seat, refusals, declarations=bot.belief_declarations,
                                 model=bot.belief_model, check_budget=check_budget)
        rejected, by_age = Counter(), Counter()

        def on_reject(reason, age=None):
            rejected[reason] += 1
            if age is not None:
                by_age[str(age)] += 1

        batch = sampler.draw(Random(seed), worlds=bot.worlds, max_attempts=max_attempts,
                             check_budget=check_budget, on_reject=on_reject)
        draws.append(dict(requested=batch.requested, accepted=batch.independent_draws,
                          attempts=batch.attempts, shortfall=batch.shortfall, seed=seed, rejections=dict(rejected)))
        if batch.shortfall:
            raise PVSearchPolicyError(f"capacity draw supplied {batch.independent_draws}/{batch.requested}"
                                      f" worlds in {batch.attempts} attempts", stage="capacity_shortfall")
        stats = dict(history_valid_worlds=batch.independent_draws, history_proposal_worlds=batch.independent_draws,
                     history_resampled_worlds=0, history_solver_worlds=0, history_fill_worlds=0,
                     history_unchecked_worlds=0, belief_fallback=0, belief_proposed=batch.attempts,
                     refusal_observations=len(refusals), history_rejections_by_age=dict(by_age),
                     history_follow_events=len(sampler.position._follows),
                     history_throw_events=len(sampler.position._throws),
                     history_draw_constraints=len(sampler.position.constraints),
                     history_draw_forbidden=sum(sum(row.values()) for row in sampler.position.constraints.values()),
                     **rejected,
                     belief_ms=round((perf_counter() - start) * 1000, 3))
        if bot.belief_log:
            stats.update(bot._belief_log_seed(seed, refusals), belief_proposal="capacity-product-v1",
                         belief_snapshot=sampler.position.snapshot)
            if bot.belief_declarations:
                stats["belief_declarations"] = 1
        return batch.worlds, batch.attempts, stats

    bot._belief_worlds = sample
    bot.policy_name += "-capacity-product-v1"
    return draws


def replay(side, rnd, seat, recorded, *, max_attempts):
    from server.scripts.belief_debug import refusals_of
    from shengji.ai.refusal import RefusalLedger
    from shengji.eval import served_config

    if recorded["policy"] != side.name:
        raise ValueError("recorded release differs from replay policy")
    bot = side.make(0)
    ledger = RefusalLedger()
    ledger.key, ledger.refusals = tuple(rnd.deck), refusals_of(recorded)
    bot._refusals = ledger
    draws = _bind_capacity_draw(bot, max_attempts=max_attempts, first_seed=recorded["belief_seed"])
    with served_config.process_env(side.env):
        played = bot.decide_play(rnd, seat)
    result = bot.last_decision_record
    if result.get("work_complete") and draws and result.get("belief_snapshot") != recorded["belief_snapshot"]:
        raise ValueError("replayed belief differs from the saved decision snapshot")
    return played, result, draws


def main():
    from dev.s171 import census
    from server.scripts.belief_debug import room_log_decision

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--round", required=True, type=int, dest="number")
    parser.add_argument("--ply", required=True, type=int)
    parser.add_argument("--packages", required=True, type=Path, nargs="+")
    parser.add_argument("--max-attempts", required=True, type=int)
    args = parser.parse_args()
    rnd, seat, prior = room_log_decision(args.log, args.number, args.ply)
    _, result, draws = replay(census.Side(census.served_env(args.packages)), rnd, seat, prior,
                                   max_attempts=args.max_attempts)
    keys = ("played", "admitted", "value_means", "exact_follow_scores", "exact_follow_worlds",
            "exact_follow_completed_count", "exact_follow_abandoned", "work_complete", "error_stage")

    def metrics(row):
        return {k: row[k] for k in keys if k in row}

    print(json.dumps(dict(round=args.number, ply=args.ply, draws=draws,
                          recorded=metrics(prior), capacity=metrics(result)), allow_nan=False))


if __name__ == "__main__":
    main()
