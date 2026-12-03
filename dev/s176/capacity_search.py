"""Replay a recorded decision through R55 search with independent capacity draws."""
import argparse
import json
from collections import Counter
from operator import index
from pathlib import Path
from random import Random
from time import perf_counter
from unittest.mock import patch

from dev.s176.independent_worlds import CapacityWorlds
from shengji.ai.belief_numpy import encode_snapshot
from shengji.train.pv_search_policy import PVSearchPolicyError


def _bind_capacity_draw(bot, *, max_attempts):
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
        start = perf_counter()
        if check_budget is not None:
            check_budget()
        seed = bot.sampler.rng.getrandbits(63)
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


def _checked_first_draw(bot, recorded):
    """Match the first proposal seed and check its model output before scoring."""
    sample = bot._belief_worlds
    getrandbits = bot.sampler.rng.getrandbits
    marginals = bot.belief_model.marginals
    seen = {"seed": None, "snapshot_match": None}

    def seed_once(bits):
        fresh = getrandbits(bits)
        if bits == 63 and seen["seed"] is None:
            seen["seed"] = recorded["belief_seed"]
            return seen["seed"]
        return fresh

    def observe(inputs):
        probabilities = marginals(inputs)
        if seen["snapshot_match"] is None:
            seen["snapshot_match"] = encode_snapshot(probabilities) == recorded["belief_snapshot"]
        return probabilities

    def checked(*args, **kwargs):
        if seen["seed"] is not None:
            return sample(*args, **kwargs)
        with (patch.object(bot.sampler.rng, "getrandbits", seed_once),
              patch.object(bot.belief_model, "marginals", observe)):
            try:
                result = sample(*args, **kwargs)
            finally:
                if seen["snapshot_match"] is False:
                    raise PVSearchPolicyError("replayed belief differs from the saved decision snapshot",
                                              stage="snapshot_mismatch")
        if seen["seed"] is None or seen["snapshot_match"] is None:
            raise PVSearchPolicyError("first proposal produced no checkable seed and snapshot",
                                      stage="snapshot_missing")
        return result

    bot._belief_worlds = checked
    return seen


def _run(side, rnd, seat, recorded, *, max_attempts=None):
    from server.scripts.belief_debug import refusals_of
    from shengji.ai.refusal import RefusalLedger
    from shengji.eval import served_config

    if recorded["policy"] != side.name:
        raise ValueError("recorded release differs from replay policy")
    bot = side.make(0)
    ledger = RefusalLedger()
    ledger.key, ledger.refusals = tuple(rnd.deck), refusals_of(recorded)
    bot._refusals = ledger
    draws = [] if max_attempts is None else _bind_capacity_draw(bot, max_attempts=max_attempts)
    first = _checked_first_draw(bot, recorded)
    with served_config.process_env(side.env):
        played = bot.decide_play(rnd, seat)
    result = bot.last_decision_record
    if result is None:
        raise ValueError("search produced no decision record")
    if first["snapshot_match"] is False:
        raise ValueError("replayed belief differs from the saved decision snapshot")
    if result.get("work_complete") and first["snapshot_match"] is not True:
        raise ValueError("completed replay has no matched model snapshot")
    first.update(serving_budget_seconds=bot.serving_budget_seconds,
                 leaf_greedy_deadline_ms=bot.leaf_greedy_deadline_ms)
    return played, result, draws, first


def replay(side, rnd, seat, recorded, *, max_attempts):
    played, result, draws, _ = _run(side, rnd, seat, recorded, max_attempts=max_attempts)
    return played, result, draws


_DEADLINE_STAGES = ("exact_follow_abandoned", "exact_follow_points_abandoned", "exact_lead_abandon_reason",
                    "lead_confirm_abandon_reason", "adaptive_worlds_abandon_reason", "tiebreak_abandoned",
                    "doomed_throw_reselect_abandoned", "doomed_throw_swap_abandoned")
_FORCED_PLAYS = (("doomed_throw_reselect_fallback_forced", "doomed_throw_reselect_from", "doomed_throw_reselect_to"),
                 ("doomed_throw_swap_applied", "doomed_throw_swap_from", "doomed_throw_swap_to"))
_DEADLINE_FLAGS = ("leaf_greedy_deadline_fired", "leaf_greedy_deadline_fired_lead_confirm",
                   "leaf_greedy_deadline_fired_any", "adaptive_worlds_skipped_budget")


def _metrics(record):
    fields = ("played", "admitted", "value_means", "exact_follow_scores", "exact_follow_worlds",
              "exact_follow_completed_count", "exact_follow_skipped_count", "lead_confirm_status", "exact_lead_status", "error_stage", "reason", "belief_fallback",
              "belief_fallback_any", "worlds", "sample_attempts", "belief_seed", "belief_proposed", "belief_ms",
              "history_fill_worlds_all_draws", "history_unchecked_worlds_all_draws",
              "history_solver_worlds", "history_solver_worlds_all_draws", "history_valid_worlds", "history_proposal_worlds",
              "history_resampled_worlds", *(field for rule in _FORCED_PLAYS for field in rule))
    deadline_reasons = {name: record[name] for name in _DEADLINE_STAGES if record.get(name) is not None}
    completed = record.get("exact_follow_completed_count")
    available = (record.get("history_valid_worlds") if "history_solver_worlds" in record else record.get("worlds"))
    timed_partial = (type(completed) is int and type(available) is int and completed < available
                     and not record.get("exact_follow_abandoned"))
    deadline_hit = (timed_partial or bool(record.get("exact_follow_skipped_count"))
                    or "skipped_budget" in (record.get("exact_lead_status"), record.get("lead_confirm_status"))
                    or record.get("reason") == "budget"
                    or any(record.get(name) for name in _DEADLINE_FLAGS)
                    or any(reason in ("budget", "soft_budget", "hard_budget", "leaf_deadline")
                           for reason in deadline_reasons.values()))
    return dict({k: record[k] for k in fields if k in record},
                seconds=record.get("seconds", record.get("elapsed_seconds")),
                work_complete=record.get("work_complete") is True, deadline_hit=deadline_hit,
                deadline_reasons=deadline_reasons,
                **{name: record.get(name) for name in _DEADLINE_FLAGS})


def compare(side, rnd, seat, recorded, *, max_attempts):
    """Measure two seed-matched local replays under their configured serving clocks."""
    control_play, control, _, control_first = _run(side, rnd, seat, recorded)
    original, control_metrics = map(_metrics, (recorded, control))
    control_matches = control_play == recorded["played"] and control.get("admitted") == recorded.get("admitted")
    if all(m["work_complete"] and not m["deadline_hit"] for m in (original, control_metrics)) and not control_matches:
        raise ValueError("served control did not reproduce the recorded play and admission")
    if control["played"] != control_play:
        raise ValueError("served control returned a play different from its own record")
    capacity_play, capacity, draws, capacity_first = _run(side, rnd, seat, recorded, max_attempts=max_attempts)
    if capacity["played"] != capacity_play:
        raise ValueError("capacity returned a play different from its own record")
    capacity_metrics = _metrics(capacity)
    control_metrics.update(control_first)
    capacity_metrics.update(capacity_first)
    comparable = (all(stats["work_complete"] and not stats["deadline_hit"] and not stats["deadline_reasons"]
                      and not (stats.get("belief_fallback") or stats.get("belief_fallback_any"))
                      for stats in (original, control_metrics, capacity_metrics))
                  and capacity.get("admitted") == control.get("admitted"))
    return dict(recorded=original, control=control_metrics, capacity=capacity_metrics, draws=draws,
                control_matches_recorded=control_matches, comparable=comparable,
                changed=sorted(control_play) != sorted(capacity_play) if comparable else None)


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
    result = compare(census.Side(census.served_env(args.packages)), rnd, seat, prior,
                     max_attempts=args.max_attempts)
    print(json.dumps(dict(room=args.log.stem, round=args.number, ply=args.ply,
                          max_attempts=args.max_attempts, **result), allow_nan=False))



if __name__ == "__main__":
    main()
