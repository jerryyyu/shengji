"""Check whether equivalent leads can share the R55 greedy finish in one world.

Run with the compiled engine, the historical room log and local R55 packages.
The control replays the logged draw. The candidate runs the same bot with a
smaller batch of greedy branches and expands the leaves back into ballot order
before the ordinary value accumulator and selection rules consume them.
"""
from __future__ import annotations

import argparse
from functools import partial
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

import numpy as np

from dev.s178 import lead_anchor as replay
from shengji.engine.round import Round


def _group_leads(clones, width):
    """Map each engine-validated lead to its first equivalent clone in the world."""
    unique, expanded = [], []
    for start in range(0, len(clones), width):
        by_play = {}
        for clone in clones[start:start + width]:
            trick = clone.trick
            if (type(clone) is not Round or clone.phase != "play"
                    or not clone._trusted_rollout or not clone._determinized_world
                    or trick is None or len(trick.plays) != 1):
                raise ValueError("branch reuse requires validated rollout lead clones")
            # Each slice comes from one root and one sampled deal. Ordered
            # committed cards determine the remaining hands and trick. Trusted
            # rollouts suppress throw notices. Their display-only message is
            # overwritten on the first reply.
            key = tuple(trick.plays[0].cards)
            if key not in by_play:
                by_play[key] = clone
                unique.append(clone)
            expanded.append(by_play[key])
    return unique, expanded


class ReplaySide:
    def __init__(self, side, reuse):
        self.side = side
        self.env = side.env
        self.reuse = reuse
        self.finish = None
        self.matrix = None

    def make(self, seed):
        bot = self.side.make(seed)
        budgets = (bot.serving_budget_seconds, bot.leaf_greedy_deadline_ms)
        if (not bot.leaf_greedy_finish or not bot.unified_fast
                or bot.config.tree is not None or budgets not in ((None, 0), (3, 2000))
                or bot.worlds != 64):
            raise ValueError("expected the R55 unified greedy finish")
        prefill, finish, score = bot._greedy_prefill, bot._greedy_finish, bot._score_leaves

        def finish_leads(width, world_count, clones, target, gate, stats, prefix=None, guard=None):
            if self.finish is not None:
                raise ValueError("expected one greedy finish")
            budget_gate, finish_guard = gate is not None, guard is not None
            if (budget_gate, finish_guard) != (budgets[0] is not None, bool(budgets[1])):
                raise ValueError("greedy finish deadline callbacks differ from the R55 recipe")
            if len(clones) != width * world_count:
                raise ValueError("unexpected greedy branch count")
            started = perf_counter()
            unique = clones
            if self.reuse:
                unique, expanded = _group_leads(clones, width)
            finish(unique, target, gate, stats, prefix, guard)
            if self.reuse:
                clones[:] = expanded
            self.finish = dict(requests=len(clones), branches=len(unique),
                               budget_gate=budget_gate, finish_guard=finish_guard,
                               seconds=perf_counter() - started)

        def prefill_leads(rnd, seat, actions, worlds, check_budget=None):
            if (rnd.trick is None or rnd.trick.plays or seat != rnd.turn
                    or any(len(hand) != 8 for hand in rnd.hands)
                    or len(actions) != 8 or len(worlds) != 64):
                raise ValueError("expected an eight-way ballot on an eight-card lead with 64 worlds")
            with patch.object(bot, "_greedy_finish", partial(finish_leads, len(actions), len(worlds))):
                return prefill(rnd, seat, actions, worlds, check_budget)

        def score_requests(rnd, seat, actions, worlds, check_budget=None, capture=None, leaf=None):
            if self.matrix is not None or capture is not None or leaf is not None:
                raise ValueError("expected one ordinary R55 root value pass")
            self.matrix = np.full((len(worlds), len(actions)), np.nan)
            return score(rnd, seat, actions, worlds, check_budget, self.matrix)

        bot._greedy_prefill = prefill_leads
        bot._score_leaves = score_requests
        return bot


def _decision(side, root, historical, *, reuse):
    wrapped = ReplaySide(side, reuse)
    result = replay._decision(wrapped, root, 0, False, historical)
    if wrapped.finish is None or wrapped.matrix is None or not np.isfinite(wrapped.matrix).all():
        raise ValueError("did not price every original request")
    record = result[2]
    if (record["leaf_greedy_uncached_leaves"] != 0
            or record.get("leaf_greedy_deadline_fired", False)
            or record["leaf_greedy_reply_plays"] != 3 * wrapped.finish["branches"]):
        raise ValueError("greedy reply coverage differs from the validated lead branches")
    return result, wrapped


def compare(side, root, historical=None, *, pairs=1):
    controls, candidates = [], []
    for pair in range(pairs):
        order = (False, True) if pair % 2 == 0 else (True, False)
        runs = {reuse: _decision(side, root, historical, reuse=reuse) for reuse in order}
        (played, commit, control, worlds, admission), before = runs[False]
        (candidate, committed, record, other_worlds, other_admission), after = runs[True]
        if (played, commit, worlds, admission) != (candidate, committed, other_worlds, other_admission):
            raise ValueError("branch reuse changed the move, sampled worlds, or admission inputs")
        replay._require_match(control, record, replay._DECISION_FIELDS)
        if (not np.array_equal(before.matrix, after.matrix)
                or control["value_means"] != record["value_means"]):
            raise ValueError("branch reuse changed a per-world price or its mean")
        if historical is not None and pair == 0:
            logged, _, logged_commit = historical
            replay._validate_replay(logged, control, logged_commit, commit)
        controls.append((before.finish, control["traced_seconds"]))
        candidates.append((after.finish, record["traced_seconds"]))
    return {
        "pairs": pairs,
        "requests": controls[0][0]["requests"],
        "branches": candidates[0][0]["branches"],
        "budget_gate": candidates[0][0]["budget_gate"],
        "finish_guard": candidates[0][0]["finish_guard"],
        "control_finish_ms": 1000 * median(finish["seconds"] for finish, _ in controls),
        "reuse_finish_ms": 1000 * median(finish["seconds"] for finish, _ in candidates),
        "control_decision_ms": 1000 * median(elapsed for _, elapsed in controls),
        "reuse_decision_ms": 1000 * median(elapsed for _, elapsed in candidates),
        "request": played,
        "commit": commit,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--round", type=int, required=True, dest="round_no")
    parser.add_argument("--ply", type=int, required=True)
    parser.add_argument("--inputs", type=Path, required=True, action="append")
    parser.add_argument("--pairs", type=int, choices=range(1, 11), default=1)
    args = parser.parse_args(argv)
    root, historical = replay._logged_root(str(args.log), args.round_no, args.ply, singleton=True)
    side = replay.census.Side(replay.census.served_env(args.inputs, overrides=("teacher-unbudgeted",)))
    print(json.dumps(compare(side, root, historical, pairs=args.pairs), allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
