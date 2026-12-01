"""Measure the R55 greedy finisher's optional heuristic reply on a single legal root.

Run from the repo root with the compiled engine and the manifest's local packages:
``SHENGJI_FAST=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python -m dev.s178.reply_inventory``.
The fixed fixture is an unbudgeted component diagnostic.
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import time
from collections import deque
from unittest.mock import patch

from dev.s171 import census

FIXTURE_SEED = 8


def _reply_state(clone):
    return (
        clone.turn, clone.attacker_points, tuple(clone.buried),
        tuple(tuple(hand) for hand in clone.hands),
        tuple((p.seat, tuple(p.cards)) for p in clone.trick.plays),
    )


class ReplyTrace:
    """Wrap the consumer after RT4 wires its legal, child and value callbacks."""

    def __init__(self, swap):
        self.swap = swap
        self.states = None
        self.rows = []
        self.rank_five_seconds = 0.0

    def wrap(self, served_ply):
        from shengji.train import pv_tree_search as search

        top_replies = search._top_replies

        def ply(bot, active, gate, cache, stats, keep, version, legal_fn, values_fn,
                rows_fn=None, guard=None, child_fn=search.child_position, children_fn=None):
            if self.states is not None or keep != 4 or any(len(c.trick.plays) != 3 for c in active):
                raise ValueError("reply inventory requires one last-seat greedy ply at width four")
            self.states = [_reply_state(clone) for clone in active]
            by_clone = {id(clone): i for i, clone in enumerate(active)}
            listed, ranked = deque(), deque()

            def listing(clone, seat, cache_):
                legal, scoring = legal_fn(clone, seat, cache_)
                if len(legal) > 1:
                    listed.append((clone, legal))
                return legal, scoring

            def rank(scoring, row, keep_):
                order = tuple(top_replies(scoring, row, keep_))
                ranked.append((scoring, row, order))
                return order

            def children(clone, seat, candidates):
                parent, legal = listed.popleft()
                scoring, row, order = ranked.popleft()
                if parent is not clone or candidates[:len(order)] != [list(legal[i]) for i in order]:
                    raise ValueError("served candidate order diverged from the traced order")
                extra = len(candidates) == len(order) + 1
                if extra:
                    if len(order) != keep or tuple(sorted(candidates[-1])) in {
                        tuple(sorted(a)) for a in candidates[:-1]
                    }:
                        raise ValueError("the heuristic addition is not a unique fifth reply")
                    if self.swap:
                        started = time.perf_counter()
                        wider = tuple(top_replies(scoring, row, keep + 1))
                        self.rank_five_seconds += time.perf_counter() - started
                        if len(wider) != keep + 1 or wider[:keep] != order:
                            raise ValueError("rank five does not preserve the served top four")
                        candidates[-1] = list(legal[wider[-1]])
                elif len(candidates) != len(order):
                    raise ValueError("unexpected served reply width")
                self.rows.append(dict(index=by_clone[id(clone)], extra=extra, legal_count=len(legal),
                                      candidates=[tuple(action) for action in candidates]))
                if children_fn is not None:
                    return children_fn(clone, seat, candidates)
                leaves = []
                for action in candidates:
                    child = child_fn(clone, seat, action)
                    search.finish_current_trick(child)
                    leaves.append(child)
                return leaves

            def values(leaves, seat, gate_):
                scores, batches = values_fn(leaves, seat, gate_)
                offset = 0
                for trace in self.rows:
                    width = len(trace["candidates"])
                    trace["values"] = scores[offset:offset + width].tolist()
                    offset += width
                if offset != len(scores):
                    raise ValueError("served reply values do not match the traced candidates")
                return scores, batches

            with patch.object(search, "_top_replies", rank):
                served_ply(bot, active, gate, cache, stats, keep, version, listing, values,
                           rows_fn, guard, child_fn, children)
            if listed or ranked:
                raise ValueError("some non-forced reply listings were not evaluated")
            for trace in self.rows:
                clone = active[trace["index"]]
                trace["played"] = tuple(clone.last_trick.plays[-1].cards)
                best = max(range(len(trace["values"])), key=trace["values"].__getitem__)
                if trace["played"] != trace["candidates"][best]:
                    raise ValueError("served reply differs from the traced first maximum")

        return ply


def _decision(side, root, seed, swap=None):
    from shengji.eval import served_config
    from shengji.train import pv_tree_search as search, unified_serving, unified_slots

    bot = side.make(seed)
    rnd = copy.deepcopy(root)
    trace = None if swap is None else ReplyTrace(swap)
    covered_ply = search.greedy_reply_ply
    if trace is not None:
        served_ply = getattr(covered_ply, unified_serving._WRAPPED, None)
        if served_ply is None:
            raise ValueError("R55's unified reply dispatch is missing")
        covered_ply = unified_slots.readout_reply_ply(trace.wrap(served_ply))
    with served_config.process_env(side.env), patch.object(search, "greedy_reply_ply", covered_ply):
        started = time.perf_counter()
        cards = bot.decide_play(rnd, rnd.turn)
        seconds = time.perf_counter() - started
    record = bot.last_decision_record or {}
    unified = record.get("unified", {})
    if (record.get("work_complete") is not True or not record.get("leaf_greedy_finish_applied")
            or unified.get("reply_left") != 0 or unified.get("value_left") != 0):
        raise ValueError(f"R55 did not finish on RT4: {record.get('reason') or unified}")
    if trace is not None:
        if (trace.states is None
                or record["worlds"] * len(record["admitted"]) != len(trace.states)
                or record["leaf_greedy_reply_plays"] != len(trace.states)
                or unified["reply_rows"] != len(trace.rows)
                or record["leaf_greedy_reply_evaluations"] != sum(len(r["candidates"]) for r in trace.rows)):
            raise ValueError("traced reply counts disagree with the served record")
    return tuple(cards), record, seconds, trace


def measure_root(side, root, seed):
    """Compare the live fifth slot to RT4 rank five, keeping every clone's width."""
    if root.phase != "play" or root.trick is None or len(root.trick.plays) != 2:
        raise ValueError("measure_root requires a legal third-seat play root")
    plain, plain_record, _, _ = _decision(side, root, seed)
    served, base, served_seconds, seen = _decision(side, root, seed, swap=False)
    played, alt, swap_seconds, swap = _decision(side, root, seed, swap=True)
    stable = ("worlds", "admitted", "policy_log_odds_admitted")
    if (plain != served or plain_record["value_means"] != base["value_means"]
            or any(plain_record[key] != base[key] or base[key] != alt[key] for key in stable)
            or seen.states != swap.states or len(seen.rows) != len(swap.rows)):
        raise ValueError("the reply comparison did not preserve the uninstrumented control or paired inputs")
    gaps, chosen, changed, replaces = [], 0, 0, 0
    for old, new in zip(seen.rows, swap.rows):
        extra = old["extra"]
        if (old["index"] != new["index"] or extra != new["extra"]
                or old["legal_count"] != new["legal_count"]
                or len(old["candidates"]) != len(new["candidates"])
                or old["candidates"][:4] != new["candidates"][:4]):
            raise ValueError("the replacement altered shared replies")
        changed += old["played"] != new["played"]
        if extra:
            replaces += old["candidates"][-1] != new["candidates"][-1]
            chosen += old["played"] == old["candidates"][-1]
            gaps.append(max(new["values"]) - max(old["values"]))

    dd = _dd_regret(root, served, played)
    return {
        "release": census.RELEASE, "unified_package": base["unified"]["package"],
        "seat": root.turn, "hand_sizes": [len(h) for h in root.hands],
        "root_legal": base["legal_count"], "worlds": base["worlds"], "admitted": base["admitted"],
        "replies": {
            "total": len(seen.states), "nonforced": len(seen.rows),
            "rank_five_available": sum(r["legal_count"] > 4 for r in seen.rows),
            "unique_heuristic_additions": len(gaps), "distinct_replacements": replaces,
            "heuristic_additions_chosen": chosen, "replies_changed": changed,
            "evaluated_per_arm": base["leaf_greedy_reply_evaluations"],
            "mean_rt4_level_delta_on_additions": sum(gaps) / len(gaps) if gaps else None,
        },
        "root": {"served": served, "swap": played, "changed": served != played,
                 "served_rt4_means": base["value_means"], "swap_rt4_means": alt["value_means"],
                 "dd": dd},
        "seconds": {"served_traced": served_seconds, "swap_traced": swap_seconds,
                    "extra_traced": swap_seconds - served_seconds,
                    "rank_five_inside_swap": swap.rank_five_seconds},
    }


def _dd_regret(root, served, played):
    from shengji.harvest.legal import enumerate_legal

    if max(map(len, root.hands)) > census.DD_MAX_CARDS:
        return {"unavailable": "hand size exceeds census DD scope"}
    legal = enumerate_legal(root, root.turn, cap=4000)
    if not legal.complete:
        return {"unavailable": "legal listing is incomplete"}
    moves = {tuple(sorted(a)): list(a) for a in legal.actions}
    scores = census.dd_scores(root, root.turn, moves)
    if "error" in scores:
        return {"unavailable": scores["error"]}
    nodes = scores.pop("nodes")
    best = max(scores.values())
    return {"best": best, "legal": len(moves), "nodes": nodes,
            "served_regret": best - scores[tuple(sorted(served))],
            "swap_regret": best - scores[tuple(sorted(played))]}


def fixture():
    """Play a legal round with the heuristic to an eight-card third-seat turn."""
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine.game import Game

    rnd = Game(random.Random(FIXTURE_SEED)).start_round()
    bot = HeuristicBot()

    def declare(seat, final):
        cards = bot.decide_declare(rnd, seat, final=final)
        if cards:
            rnd.declare(seat, cards)

    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        declare(seat, False)
    for seat in range(4):
        declare(seat, True)
    rnd.finalize_declare()
    rnd.bury(rnd.banker, bot.decide_bury(rnd, rnd.banker))
    while max(map(len, rnd.hands)) > census.DD_MAX_CARDS or rnd.trick.plays:
        rnd.play(rnd.turn, bot.decide_play(rnd, rnd.turn))
    for _ in range(2):
        rnd.play(rnd.turn, bot.decide_play(rnd, rnd.turn))
    return rnd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=str, action="append", default=None)
    args = parser.parse_args()
    side = census.Side(census.served_env(args.inputs or census.DEFAULT_INPUTS,
                                       overrides=("teacher-unbudgeted",)))
    rnd = fixture()
    report = measure_root(side, rnd, census.seat_seed(FIXTURE_SEED, rnd.turn))
    print(json.dumps({"fixture_seed": FIXTURE_SEED, **report}, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
