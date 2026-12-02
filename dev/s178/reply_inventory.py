"""Measure the R55 greedy finisher's optional heuristic reply on a single legal root.

Run from the repo root with the compiled engine and the manifest's local packages:
``SHENGJI_FAST=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python -m dev.s178.reply_inventory``.
The fixed fixture is an unbudgeted component diagnostic.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import random
import subprocess
import time
from collections import Counter, deque
from pathlib import Path
from tempfile import NamedTemporaryFile
from unittest.mock import patch

from dev.s171 import census

FIXTURE_SEED = 8
DEAL_SCHEMA = "s178-reply-inventory-deal-v3"
DD_OUT_OF_SCOPE = "hand size exceeds census DD scope"
DD_LEGAL_INCOMPLETE = "legal listing is incomplete"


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


def _decision(side, root, bot, swap=None):
    from shengji.eval import served_config
    from shengji.train import pv_tree_search as search, unified_serving, unified_slots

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
    status, reason = _coverage(record)
    if status != "eligible" or tuple(record.get("played", ())) != tuple(cards):
        raise ValueError(f"traced search did not finish on RT4: {reason or status}")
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
    return _measure_root(side, root, lambda: side.make(seed))


def _measure_root(side, root, make_bot, control=None):
    if root.phase != "play" or root.trick is None or len(root.trick.plays) != 2:
        raise ValueError("measure_root requires a legal third-seat play root")
    if control is None:
        plain, plain_record, _, _ = _decision(side, root, make_bot())
    else:
        plain, plain_record = control
    served, base, served_seconds, seen = _decision(side, root, make_bot(), swap=False)
    played, alt, swap_seconds, swap = _decision(side, root, make_bot(), swap=True)
    stable = ("worlds", "admitted", "policy_log_odds_admitted")
    if (plain != served or plain_record["value_means"] != base["value_means"]
            or any(plain_record[key] != base[key] or base[key] != alt[key] for key in stable)
            or any(plain_record.get(key) != base.get(key) or base.get(key) != alt.get(key)
                   for key in ("belief_seed", "belief_fallback_any", "exact_follow_abandoned", "exact_follow_worlds"))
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
        return {"unavailable": DD_OUT_OF_SCOPE, "unavailable_kind": "hand_size"}
    legal = enumerate_legal(root, root.turn, cap=4000)
    if not legal.complete:
        return {"unavailable": DD_LEGAL_INCOMPLETE, "unavailable_kind": "legal_listing"}
    moves = {tuple(sorted(a)): list(a) for a in legal.actions}
    scores = census.dd_scores(root, root.turn, moves)
    if "error" in scores:
        return {"unavailable": scores["error"], "unavailable_kind": "solver"}
    nodes = scores.pop("nodes")
    best = max(scores.values())
    return {"best": best, "legal": len(moves), "nodes": nodes,
            "served_regret": best - scores[tuple(sorted(served))],
            "swap_regret": best - scores[tuple(sorted(played))]}


def _coverage(record):
    if (record.get("schema") != "pv-search-decision-v1"
            or record.get("work_complete") is not True):
        return "invalid", record.get("reason") or "missing completed search"
    if record.get("leaf_greedy_finish_exact_skipped") is True:
        return "skipped_exact", None
    if record.get("single_candidate_fast") is True:
        return "skipped_single_candidate", None
    unified = record.get("unified") or {}
    if (record.get("worlds") != 64 or record.get("leaf_greedy_finish_applied") is not True
            or record.get("leaf_greedy_deadline_fired")
            or record.get("leaf_greedy_uncached_leaves") != 0
            or unified.get("reply_left") != 0 or unified.get("value_left") != 0
            or record.get("belief_fallback_any", 0) != 0):
        return "invalid", "incomplete greedy finish or fallback"
    return "eligible", None


class _InventoryBot:
    def __init__(self, bot, rows, pending):
        self.bot, self.rows, self.pending = bot, rows, pending

    def __getattr__(self, name):
        return getattr(self.bot, name)

    def decide_play(self, rnd, seat):
        prior_plays = len(rnd.trick.plays)
        row = dict(ply=len(self.rows), trick=len(rnd.history) + 1, seat=seat,
                   prior_plays=prior_plays, status="outside_scope")
        self.rows.append(row)
        if prior_plays != 2:
            return self.bot.decide_play(rnd, seat)

        # Preserve the serving bot's RNG cursor and public observations at this decision.
        root, snapshot = copy.deepcopy(rnd), copy.deepcopy(self.bot)
        cards = self.bot.decide_play(rnd, seat)
        record = self.bot.last_decision_record or {}
        row["status"], reason = _coverage(record)
        if reason:
            row["reason"] = reason
        else:
            row["selection"] = dict(
                exact_skipped=record.get("leaf_greedy_finish_exact_skipped") is True,
                single_candidate_fast=record.get("single_candidate_fast") is True,
                admitted=len(record["admitted"]),
            )
        if row["status"] == "eligible":
            self.pending.append((row, root, snapshot, (tuple(cards), copy.deepcopy(record))))
        return cards


def _capture_source(env):
    git = ["git", "-C", str(Path(__file__).resolve().parents[2])]
    head = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    dirty = subprocess.check_output([*git, "status", "--porcelain"], text=True)
    if dirty:
        raise ValueError("reply inventory capture checkout has local changes")
    return dict(git_head=head, clean=True, unified_sha256=env["SHENGJI_PV_UNIFIED_SHA256"])


def play_deal(deal_seed, seed0, side):
    """Measure every eligible third-seat root on one complete served deal."""
    source = _capture_source(side.env)
    started = time.perf_counter()
    rows, pending = [], []

    class InventorySide:
        env = side.env

        def make(self, seed):
            return _InventoryBot(side.make(seed), rows, pending)

    deal = census.play_deal(deal_seed, seed0, InventorySide(), instrument=False)
    if len(rows) != sum(move[0] == "play" for move in deal["moves"]):
        raise ValueError("inventory does not cover every served play")
    # Run the alternatives after serving the whole deal. Only the snapshots
    # receive traced candidate generation or disabled diagnostic deadlines.
    for row, root, snapshot, control in pending:
        snapshot.serving_budget_seconds = None
        snapshot.leaf_greedy_deadline_ms = 0
        snapshot._leaf_greedy_deadline_at = None
        try:
            row["comparison"] = _measure_root(side, root, lambda: copy.deepcopy(snapshot), control)
        except ValueError as exc:
            row.update(status="invalid", reason=str(exc))
        else:
            row["status"] = "measured"
    return dict(deal, schema=DEAL_SCHEMA, source=source, capture_seconds=time.perf_counter() - started, roots=rows,
                coverage=dict(Counter(row["status"] for row in rows)))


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
    parser.add_argument("--deal-seed", type=int, help="capture one served deal, then compare its third-seat roots")
    parser.add_argument("--seed0", type=int, help="first seed of the mixed first/fixed banker schedule")
    parser.add_argument("--output", type=Path, help="publish one complete deal to a new JSON file")
    args = parser.parse_args()
    inputs = args.inputs or census.DEFAULT_INPUTS
    if args.deal_seed is not None:
        if args.seed0 is None or not 0 <= args.seed0 <= args.deal_seed:
            parser.error("--deal-seed requires a nonnegative --seed0 no greater than the deal seed")
        if args.output is not None and os.path.lexists(args.output):
            parser.error("deal output already exists")
        deal = play_deal(args.deal_seed, args.seed0, census.Side(census.served_env(inputs)))
        encoded = json.dumps(deal, allow_nan=False)
        if args.output is None:
            print(encoded)
        else:
            with NamedTemporaryFile(mode="w", dir=args.output.parent) as pending:
                pending.write(encoded + "\n")
                pending.flush()
                os.fsync(pending.fileno())
                os.link(pending.name, args.output)
        return
    if args.seed0 is not None or args.output is not None:
        parser.error("--seed0 and --output require --deal-seed")
    side = census.Side(census.served_env(inputs,
                                       overrides=("teacher-unbudgeted",)))
    rnd = fixture()
    report = measure_root(side, rnd, census.seat_seed(FIXTURE_SEED, rnd.turn))
    print(json.dumps({"fixture_seed": FIXTURE_SEED, **report}, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
