"""Reprice two matched R55 lead errors on their actual deal and original ballot.

Run with the compiled engine, ``--logs`` pointing to the room JSONL files,
``--exact-results`` to the existing exact decomposition JSONL, and one or more
``--inputs`` for the local R55 packages. This compares RT4 rankings after the
served current-trick finish. Exact labels are from the prior minimax readout.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from math import isfinite
from pathlib import Path

from dev.s171 import census
from dev.s178 import lead_anchor as replay
from shengji import releases
from shengji.eval import served_config
from shengji.train.unified_slots import LeafFrame

CASES = (("2ZA8", 34, 52), ("R9WG", 2, 36))
_BALLOT_FIELDS = ("singleton_challenger_applied", "singleton_probe_worlds",
                  "singleton_probe_evaluations", "leaf_greedy_finish_applied",
                  "leaf_greedy_reply_plays", "leaf_greedy_reply_evaluations",
                  "leaf_greedy_uncached_leaves", "model_ids")


def _prior_exact(path):
    rows = {}
    with path.open() as receipt:
        for line in receipt:
            room, round_no, ply, exact = json.loads(line)
            key = room, round_no, ply
            if key in CASES:
                if key in rows:
                    raise ValueError(f"duplicate exact result for {key}")
                rows[key] = exact
    if rows.keys() != set(CASES):
        raise ValueError("missing a matched exact result")
    return rows


def _exact_optima(exact, listed, ballot, request):
    legal_best = {replay._action(a) for a in exact["best_actions"]}
    admitted_best = tuple(replay._action(a) for a in exact["best_admitted_actions"])
    levels = [exact[key] for key in ("served", "best_admitted", "best_legal")]
    if (any(type(x) not in (int, float) or not isfinite(x) for x in levels)
            or not levels[0] < levels[1] == levels[2]
            or exact["legal"] != len(listed) or replay._action(exact["picked"]) != request
            or not legal_best <= set(listed) or request in legal_best
            or not admitted_best or admitted_best != tuple(a for a in ballot if a in legal_best)):
        raise ValueError("exact baseline does not match the historical selection error")
    return set(admitted_best)


def _actual_values(side, root, ballot, ledger, sha):
    bot, rnd = side.make(0), deepcopy(root)
    if (bot.unified_sha256 != sha or not bot.leaf_greedy_finish or bot.config.tree is not None
            or bot.serving_budget_seconds is not None or bot.leaf_greedy_deadline_ms
            or bot._leaf_greedy_top_applies(ballot)):
        raise ValueError("expected R55's unbudgeted RT4 current-trick value pass")
    bot._refusals = deepcopy(ledger)
    bot.unified_frame = LeafFrame(bot, rnd, rnd.turn)
    try:
        with served_config.process_env(side.env):
            means, batches = bot._value_means(rnd, rnd.turn, [list(a) for a in ballot],
                                             [(rnd.hands, rnd.buried)])
    finally:
        bot.unified_frame = None
    finish = bot._leaf_greedy
    stats = bot._leaf_greedy_record()
    cache = finish["cache"]
    if (finish["deadline_cut"] or finish["uncached"]
            or set(cache) != {(a, 0) for a in ballot}
            or any(leaf.phase != "play" or len(leaf.history) != len(rnd.history) + 1
                   or leaf.trick.plays for leaf in cache.values())
            or stats["leaf_greedy_reply_plays"] != 3 * len(ballot)
            or len(means) != len(ballot) or not all(isfinite(v) for v in means) or not batches
            or bot.unified_value_served or bot.unified_reply_served
            or not bot.unified_reply_rows or bot.unified_trunk_forwards != 1
            or bot.unified_value_rows != len(ballot) + stats["leaf_greedy_reply_evaluations"]):
        raise ValueError("the actual deal did not complete one fully covered RT4 value pass")
    return means.tolist(), {
        "worlds": 1,
        "root_value_rows": len(ballot),
        "rt4_reply_policy_rows": bot.unified_reply_rows,
        "rt4_reply_value_rows": stats["leaf_greedy_reply_evaluations"],
        "reply_plays": stats["leaf_greedy_reply_plays"],
    }


def _ranking(ballot, values, optima, request):
    best = max(values)
    best_optimal = max(v for a, v in zip(ballot, values, strict=True) if a in optima)
    return {
        "top_actions": [a for a, v in zip(ballot, values, strict=True) if v == best],
        "best_exact_optimum_rank": 1 + sum(v > best_optimal for v in values),
        "best_exact_optimum_minus_played": best_optimal - values[ballot.index(request)],
    }


def measure_root(side, root, historical, exact):
    """Reproduce the historical control, then score its frozen ballot on the actual deal."""
    recorded, ledger, logged_commit = historical
    if (root.phase != "play" or root.trick is None or root.trick.plays
            or any(len(hand) != 8 for hand in root.hands)
            or len(recorded["admitted"]) != 8 or recorded["value_evaluations"] != 64 * 8
            or recorded.get("exact_lead_status") != "ineligible"
            or recorded.get("leaf_greedy_finish_applied") is not True
            or recorded.get("leaf_greedy_deadline_fired", False) is not False):
        raise ValueError("expected a completed eight-card R55 lead with greedy leaves")
    request, committed, control, _, admission = replay._decision(side, root, 0, False, historical)
    matched = replay._validate_replay(recorded, control, logged_commit, committed)
    replay._require_match(recorded, control, _BALLOT_FIELDS)
    if recorded["singleton_challenger_applied"]:
        replay._require_match(recorded, control, ("singleton_challenger_added",
                                                  "singleton_challenger_removed"))
    listed = admission[0]
    ballot = tuple(listed[i] for i in control["admitted_indices"])
    if (len(ballot) != len(set(ballot)) or ballot != tuple(map(replay._action, recorded["admitted"]))
            or request != listed[control["selected_index"]] or request != committed
            or request not in ballot):
        raise ValueError("historical lead must be the selected and committed ballot action")
    optima = _exact_optima(exact, listed, ballot, request)
    manifest = releases.load(census.RELEASE)
    sha = manifest["packages"][manifest["stages"]["lead"]["value"]]["sha256"]
    if control["unified"]["package"] != sha[:8]:
        raise ValueError("historical value pass did not use the release RT4 package")
    actual, coverage = _actual_values(side, root, ballot, ledger, sha)
    values = recorded["value_means"]
    return {
        "release": census.RELEASE,
        "unified_package": sha[:8],
        "historical_replay": matched,
        "historical_worlds": control["worlds"],
        "actual_world_coverage": coverage,
        "played": request,
        "exact_played": exact["served"],
        "exact_best_admitted": exact["best_admitted"],
        "historical_ranking": _ranking(ballot, values, optima, request),
        "actual_world_ranking": _ranking(ballot, actual, optima, request),
        "ballot": [dict(cards=a, historical_value=h, actual_world_value=v,
                        exact_level=exact["best_admitted"] if a in optima else
                        exact["served"] if a == request else None)
                   for a, h, v in zip(ballot, values, actual, strict=True)],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs", required=True, type=Path)
    parser.add_argument("--exact-results", required=True, type=Path)
    parser.add_argument("--inputs", required=True, type=Path, action="append")
    args = parser.parse_args(argv)
    exact = _prior_exact(args.exact_results)
    side = census.Side(census.served_env(args.inputs, overrides=("teacher-unbudgeted",)))
    reports = []
    for room, round_no, ply in CASES:
        root, historical = replay._logged_root(str(args.logs / f"{room}.jsonl"), round_no, ply,
                                              singleton=True)
        report = measure_root(side, root, historical, exact[room, round_no, ply])
        reports.append(dict(room=room, round=round_no, ply=ply, seat=root.turn, **report))
    print(json.dumps(reports, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
