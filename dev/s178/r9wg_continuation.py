"""Price exact continuation after the R55 greedy replies in R9WG r2 ply36.

Run with the compiled engine, the R9WG room JSONL, the prior exact-decomposition
JSONL, and the local R55 package directories. The other commands in S178 supply
the matched historical replay and the actual-deal RT4 value pass.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import perf_counter

from dev.s178 import true_world_lead as prior
from shengji.ai.endgame import _clone_for_play, _state_key
from shengji.ai.endgame_compact import CompactWorldSession
from shengji.rl.value_afterstate import category_signed_level, signed_level_category

CASE = "R9WG", 2, 36
OPTIMAL = ("BJ",)
PLAYED = ("HK",)
RT4_TOP = (("H10", "HK"), ("H10",), ("H10", "HJ", "HK"))
MAX_EXACT_NODES = 1_000_000
MAX_EXACT_SECONDS = 5


class _CaptureLeaves:
    def __init__(self, side):
        self.side = side
        self.env = side.env
        self.leaves = None

    def make(self, seed):
        bot = self.side.make(seed)
        value_pass = bot._value_means

        def capture(rnd, seat, actions, worlds, check_budget=None):
            result = value_pass(rnd, seat, actions, worlds, check_budget)
            if len(worlds) == 1:
                if self.leaves is not None or worlds != [(rnd.hands, rnd.buried)]:
                    raise ValueError("expected one actual-deal value pass")
                self.leaves = {action: leaf for (action, _), leaf in bot._leaf_greedy["cache"].items()}
            return result

        bot._value_means = capture
        return bot


def _verified_branch(root, request, leaf):
    if (leaf.phase != "play" or leaf.trick is None or leaf.trick.plays
            or len(leaf.history) != len(root.history) + 1
            or len(leaf.history[-1].plays) != 4):
        raise ValueError("expected a leaf at the end of the root trick")
    lead_child = _clone_for_play(root)
    lead_child.play(root.turn, list(request))
    continuation = _clone_for_play(lead_child)
    trick = leaf.history[-1]
    for reply in trick.plays[1:]:
        continuation.play(reply.seat, list(reply.cards))
    if continuation.history[-1] != trick or _state_key(continuation) != _state_key(leaf):
        raise ValueError("the recorded greedy replies did not reproduce the scored leaf")
    return lead_child, continuation


def _price(root, rows, leaves):
    started = perf_counter()

    def deadline():
        if perf_counter() - started >= MAX_EXACT_SECONDS:
            raise TimeoutError("exact continuation exceeded the local deadline")

    session = CompactWorldSession(root, backend="compiled", max_hand_cards=8, level=True,
                                  max_nodes=MAX_EXACT_NODES, check_budget=deadline, alpha_beta=True)
    root_attacker = bool(root.is_attacker(root.turn))
    solved = {}

    def solve(position):
        key = _state_key(position)
        if key not in solved:
            points = session.solve_level(position)
            if session.backend != "compiled":
                raise ValueError("exact continuation missed the compiled solver")
            solved[key] = category_signed_level(signed_level_category(points, root_attacker))
        return solved[key]

    priced = []
    for row in rows:
        cards = row["cards"]
        lead, continuation = _verified_branch(root, cards, leaves[cards])
        # The prior exact read supplies the played move and the optimum.
        exact_lead = row["exact_level"]
        if exact_lead is None:
            exact_lead = solve(lead)
        exact_leaf = solve(continuation)
        trick = continuation.history[-1]
        priced.append({
            "cards": cards,
            "trick_plays": [(play.seat, play.cards) for play in trick.plays],
            "trick_winner": trick.winner,
            "attacker_points_at_leaf": continuation.attacker_points,
            "exact_forced_lead": exact_lead,
            "exact_greedy_leaf": exact_leaf,
            "greedy_finish_delta": exact_leaf - exact_lead,
            "rt4_greedy_leaf": row["actual_world_value"],
        })
    return priced, {"backend": session.backend, "positions": len(solved), "nodes": session.nodes,
                    "seconds": perf_counter() - started}


def measure(side, root, historical, exact):
    capture = _CaptureLeaves(side)
    report = prior.measure_root(capture, root, historical, exact)
    rows = {row["cards"]: row for row in report["ballot"]}
    if (report["played"] != PLAYED or rows[PLAYED]["exact_level"] != -1.5
            or rows[OPTIMAL]["exact_level"] != 0.5
            or tuple(report["actual_world_ranking"]["top_actions"]) != RT4_TOP
            or capture.leaves is None or capture.leaves.keys() != rows.keys()):
        raise ValueError("expected the matched R9WG actual-deal ranking and leaves")
    priced, solve = _price(root, [rows[cards] for cards in (OPTIMAL, PLAYED, *RT4_TOP)], capture.leaves)
    room, round_no, ply = CASE
    return {"room": room, "round": round_no, "ply": ply, "seat": root.turn,
            "release": report["release"], "unified_package": report["unified_package"],
            "historical_replay": report["historical_replay"],
            "actual_world_coverage": report["actual_world_coverage"],
            "priced_leaves": priced, "exact_solve": solve}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--exact-results", required=True, type=Path)
    parser.add_argument("--inputs", required=True, type=Path, action="append")
    args = parser.parse_args(argv)
    _, round_no, ply = CASE
    exact = prior._prior_exact(args.exact_results)[CASE]
    root, historical = prior.replay._logged_root(str(args.log), round_no, ply, singleton=True)
    side = prior.census.Side(prior.census.served_env(args.inputs, overrides=("teacher-unbudgeted",)))
    print(json.dumps(measure(side, root, historical, exact), indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
